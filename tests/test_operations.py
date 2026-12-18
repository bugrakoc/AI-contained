# SPDX-License-Identifier: GPL-3.0-only
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import operations as o, config as c
from lifecycle.host import HostError


class IntegratedTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.host=Mock()
        self.host.manifest=Path(tmp.name)/"installation.json"
        self.host.manifest.touch()
        self.value=c.fresh("local","cpu",dict(inference="a"*64,webui="b"*64,execution="c"*64),"d"*32)
        self.host.read.return_value=self.value
        self.observed=patch.object(o.data,"observed",return_value={"state":"running"}).start()
        self.addCleanup(patch.stopall)
        self.custom=patch.object(o,"retained_customization",return_value=None).start()
        self.preview={"reused_images":{}}
        self.selected={"execution":"e"*64}
        self.trace=[]
        def provide(host,components,*,apply,ask,show,**kwargs):
            if not apply:
                return self.preview
            self.trace.append("provision")
            for word in ("PULL","ACQUIRE","BUILD"):
                self.assertTrue(ask(word))
            return {"images":dict(self.selected)}
        self.provide=patch.object(o.provision,"provision",side_effect=provide).start()
        self.plan=patch.object(o.images,"image_plan",return_value={"fixture":True}).start()
        def deploy(host,plan,ask,**kwargs):
            self.trace.append("deploy")
            self.assertTrue(ask("UPDATE"))
            return {"outcome":"passed"}
        self.deploy=patch.object(o.images,"apply_image",side_effect=deploy).start()
        @contextmanager
        def lock():
            self.trace.append("lock")
            yield
            self.trace.append("unlock")
        self.lock=lock
        self.ask=Mock(return_value=True)

    def run_op(self,apply=True):
        return o.run(self.host,"update",component="execution",apply=apply,
                     ask=self.ask,show=Mock(),lock=self.lock)

    def test_single_lock_and_approval(self):
        self.assertEqual(self.run_op()["outcome"],"passed")
        self.ask.assert_called_once_with("UPDATE")
        self.assertEqual(self.trace,["lock","provision","deploy","unlock"])

    def test_decline_never_provisions_or_deploys(self):
        self.ask.return_value=False
        with self.assertRaises(HostError):
            self.run_op()
        self.plan.assert_not_called()
        self.deploy.assert_not_called()
        self.assertNotIn("provision",self.trace)

    def test_dry_run_no_lock_or_approval(self):
        self.run_op(False)
        self.assertEqual(self.trace,[])
        self.ask.assert_not_called()
        self.deploy.assert_not_called()

    def test_provision_failure_never_deploys(self):
        old=self.provide.side_effect
        def fail(*args,**kwargs):
            if kwargs["apply"]:
                raise HostError("acquisition failed")
            return old(*args,**kwargs)
        self.provide.side_effect=fail
        with self.assertRaisesRegex(HostError,"acquisition failed"):
            self.run_op()
        self.plan.assert_not_called()
        self.deploy.assert_not_called()

    def test_noop_update_has_no_approval(self):
        self.preview={"reused_images":{"execution":self.value["images"]["execution"]}}
        self.assertEqual(self.run_op()["outcome"],"up-to-date")
        self.ask.assert_not_called()
        self.deploy.assert_not_called()

    def test_unverified_provisioning_residue_blocks_deployment(self):
        old=self.provide.side_effect
        def residue(*args,**kwargs):
            result=old(*args,**kwargs)
            if kwargs["apply"]:
                result["new_container_residue"]=["unknown"]
            return result
        self.provide.side_effect=residue
        with self.assertRaisesRegex(HostError,"residue"):
            self.run_op()
        self.deploy.assert_not_called()

    def test_preserved_customization_uses_exact_versions_and_hashes(self):
        req=o.customize.request(["humanize"])
        rows=[{"name":"humanize","version":"4.17.0","sha256":"a"*64}]
        prior={"request":req,"lock":rows,"base":{"image_id":"e"*64}}
        self.custom.return_value=prior
        with patch.object(o.customize,"customize",return_value={"image_id":"f"*64}) as custom:
            self.run_op()
        self.assertEqual(custom.call_args.args[2],["humanize==4.17.0"])
        self.assertEqual(custom.call_args.kwargs["expected_locks"],{"python":rows})
        self.ask.assert_called_once_with("UPDATE")

    def test_customized_update_is_noop_when_reviewed_parent_current(self):
        req=o.customize.request(["humanize"])
        rows=[{"name":"humanize","version":"4.17.0","sha256":"a"*64}]
        self.custom.return_value={"request":req,"lock":rows,"base":{"image_id":"e"*64}}
        self.preview={"reused_images":{"execution":"e"*64}}
        self.assertEqual(self.run_op()["outcome"],"up-to-date")
        self.ask.assert_not_called()
        self.deploy.assert_not_called()

    def test_apt_transitive_additions_share_one_customize_approval(self):
        rows = [{"name":"jq","version":"1.7.1-1","sha256":"a"*64},
                {"name":"libjq1","version":"1.7.1-1","sha256":"b"*64}]
        show = Mock()
        def customize(host, image, specs, *, ask, show, **kwargs):
            show({"operation":"acquire-apt","lock":rows})
            self.assertTrue(ask("ACQUIRE-APT"))
            self.assertTrue(ask("BUILD"))
            return {"image_id":"f"*64}
        with patch.object(o.customize,"customize",side_effect=customize):
            result = o.run(self.host,"customize",component="execution",apt=["jq"],
                           ask=self.ask,show=show,lock=self.lock)
        self.assertEqual(result["outcome"],"passed")
        self.ask.assert_called_once_with("CUSTOMIZE")
        self.assertIn("necessary signed APT additions",
                      show.call_args_list[0].args[0]["apt_dependency_scope"])

    def test_decline_apt_customization_never_resolves_or_provisions(self):
        self.ask.return_value = False
        with patch.object(o.customize,"customize") as custom, self.assertRaises(HostError):
            o.run(self.host,"customize",component="execution",apt=["jq"],
                  ask=self.ask,show=Mock(),lock=self.lock)
        self.ask.assert_called_once_with("CUSTOMIZE")
        custom.assert_not_called()
        self.assertNotIn("provision",self.trace)
        self.deploy.assert_not_called()

    def test_apt_acquisition_without_requested_scope_refused(self):
        def customize(host, image, specs, *, ask, show, **kwargs):
            show({"operation":"acquire-apt","lock":[{"name":"jq"}]})
            ask("ACQUIRE-APT")
        with patch.object(o.customize,"customize",side_effect=customize), \
             self.assertRaisesRegex(HostError,"Missing resolved APT scope"):
            o.run(self.host,"customize",component="execution",python=["humanize"],
                  ask=self.ask,show=Mock(),lock=self.lock)
        self.deploy.assert_not_called()

    def test_apt_update_refuses_changed_exact_resolution(self):
        req=o.package_request(["jq"],[])
        rows=[{"name":"jq","version":"1.7.1-1","sha256":"a"*64},
              {"name":"libjq1","version":"1.7.1-1","sha256":"b"*64}]
        self.custom.return_value={"request":req,"lock":{"apt":rows},
                                  "base":{"image_id":"e"*64}}
        def customize(host, image, specs, *, ask, show, **kwargs):
            changed = [dict(row) for row in rows]
            changed[1]["sha256"] = "c"*64
            show({"operation":"acquire-apt","lock":changed})
            ask("ACQUIRE-APT")
        with patch.object(o.customize,"customize",side_effect=customize), \
             self.assertRaisesRegex(HostError,"APT resolution differs"):
            self.run_op()
        self.ask.assert_called_once_with("UPDATE")
        self.deploy.assert_not_called()

    def test_core_install_plans_only_core_components(self):
        self.host.manifest.unlink()
        self.host.check_install_environment.return_value={"passed":True}
        result=o.run(self.host,"install",mode="cpu",without_execution=True,apply=False,
                     ask=self.ask,show=Mock(),lock=self.lock)
        self.assertEqual(result["components"],["inference","webui"])
        self.assertNotIn("execution",result["reviewed_sources"])
        self.ask.assert_not_called()
        self.host.create_volume.assert_not_called()

    def test_install_preflight_refuses_before_provisioning(self):
        self.host.manifest.unlink()
        self.host.check_install_environment.side_effect=HostError("port occupied")
        with self.assertRaisesRegex(HostError,"port occupied"):
            o.run(self.host,"install",mode="cpu",apply=True,
                  ask=self.ask,show=Mock(),lock=self.lock)
        self.provide.assert_not_called()
        self.ask.assert_not_called()
