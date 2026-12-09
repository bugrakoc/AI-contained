# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import artifacts, provision as p
from lifecycle.host import HostError


class ProvisionTests(unittest.TestCase):
    def test_selection(self):
        self.assertEqual(p.select(), p.COMPONENTS)
        self.assertEqual(p.select(without_execution=True), ("inference", "webui"))
        self.assertEqual(p.select("execution"), ("execution",))
        with self.assertRaises(HostError):
            p.select("execution", True)

    def test_preview_only_selected_pins(self):
        host = Mock()
        exists = Mock(return_value=False)
        show = Mock()
        result = p.provision(host, p.select(without_execution=True), apply=False,
                             ask=Mock(side_effect=AssertionError), show=show,
                             exists=exists, lock=Mock(side_effect=AssertionError))
        self.assertEqual([x["reference"] for x in result["bases"]],
                         list(artifacts.base_references("inference")+artifacts.base_references("webui")))
        host.podman.assert_not_called()

    def test_declined_pull_no_mutation(self):
        host = Mock()
        with self.assertRaisesRegex(HostError, "not authorized"):
            p.provision(host, ("execution",), apply=True, ask=lambda _: False,
                        show=Mock(), exists=lambda _: False,
                        lock=Mock(side_effect=AssertionError))
        host.podman.assert_not_called()

    def test_changed_base_plan_refused(self):
        host = Mock()
        with patch.object(p, "inspect_base_plan", side_effect=[
            {"bases": [{"local": None}]}, {"bases": []}]):
            with self.assertRaisesRegex(HostError, "changed"):
                p.provision(host, ("execution",), apply=True, ask=lambda _: True,
                            show=Mock(), lock=nullcontext)
        host.podman.assert_not_called()

    def test_execution_acquisition_has_only_bundle_mount(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)/"bundle"
            files = {k:b"fixture" for k in ("apt.lock","requirements.lock","acquire.sh")}
            execute = Mock()
            with patch.object(p.execution, "verify_bundle", return_value={"archives":{}}):
                p.acquire_execution(bundle, {"base":{"id":"a"*64}}, files, execute)
            args = execute.call_args.args
            for flag in ("--pull=never","--network=pasta","--env-host=false",
                         "--image-volume=ignore","--security-opt=no-new-privileges"):
                self.assertIn(flag,args)
            self.assertEqual(args.count("--volume"),1)
            self.assertIn(str(bundle)+":/bundle:rw,Z",args)

    def test_build_refuses_changed_inputs_before_execute(self):
        execute = Mock()
        with patch.object(p.execution,"prepare",return_value=({}, {}, {})):
            with self.assertRaisesRegex(HostError,"changed"):
                p.build_execution(Path("/unused"),Path("/unused"),{},
                                  ({"x":1},{},{}),Mock(),Mock(),execute)
        execute.assert_not_called()

    def test_reuse_requires_exact_receipt(self):
        host = Mock()
        plan = {"component":"webui","candidate":"local"}
        with patch.object(p.artifacts,"read",return_value={"plan":{"different":True}}):
            with self.assertRaisesRegex(HostError,"does not match"):
                p.existing(host,plan,lambda _:{"id":"a"*64},lambda _:True)

    def test_failed_acquisition_retains_only_new_stage(self):
        host = Mock()
        plan = {"component":"inference","candidate":"local"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root/"unknown"
            old.mkdir()
            with patch.object(p,"inspect_base_plan",return_value={"bases":[]}), \
                 patch.object(p,"prepare",return_value=(plan,None,{})), \
                 patch.object(p,"existing",return_value=None), \
                 patch.object(p,"containers",return_value=set()), \
                 patch.object(p.core,"acquire_bundle",side_effect=HostError("failed")):
                with self.assertRaisesRegex(HostError,"failed"):
                    p.provision(host,("inference",),apply=True,ask=lambda _:True,
                                show=Mock(),lock=nullcontext,staging=lambda:root)
            self.assertTrue(old.is_dir())
            self.assertEqual(len(list(root.glob("stage-*"))),1)


if __name__ == "__main__":
    unittest.main()
