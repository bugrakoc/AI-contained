# SPDX-License-Identifier: GPL-3.0-only
"""Managed archive disposal retains durable evidence, not bytes."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from lifecycle import cache_cleanup as clean, cache_inventory as inv, cache_retention as ret
from lifecycle import cache_ownership as own, package_operations as ops
from lifecycle import package_apt_operations as apt, package_cli
import test_package_operations as py_fixture
import test_package_apt_operations as apt_fixture


class RetentionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "ai-contained" / "packages-v1"
        self.legacy = Path(tmp.name) / "legacy"
        self.show = Mock()

    def podman(self, *args):
        if args[0] == "ps":
            return ""
        raise AssertionError(args)

    def build(self, backend=ops, pol=None, managed=True, automatic=True):
        if backend is ops:
            plan = py_fixture.plan()
            rel = Path("wheels") / py_fixture.NAME
            data = py_fixture.WHEEL
        else:
            plan = apt.acquisition_plan(apt_fixture.value(), py_fixture.evidence(),
                                        py_fixture.observed())
            rel = Path("debs") / apt_fixture.NAME
            data = apt_fixture.DATA
        if managed:
            plan = ops.seal(dict({k:v for k,v in plan.items() if k != "plan_sha256"},
                                 archive_lifecycle=ret.MANAGED))
        def acquire_runner(*args):
            bundle = Path(args[args.index("--volume")+1].split(":/bundle:")[0])
            (bundle / rel).write_bytes(data)
        backend.acquire(self.root, lambda:plan, lambda p:p, self.show,
                        interactive=True, runner=acquire_runner, lock=py_fixture.lock)
        slot = ops.slot_path(self.root, plan)
        build = backend.build_plan(self.root, plan)
        base = plan["review"]["base"]["image_id"]
        state = {}
        image = "c" * 64
        def query(*args):
            if args[-2] == "{{json .Config}}":
                cfg = {"User":"1001:0"}
                if args[-1] != base:
                    cfg["Labels"] = {"io.ai-contained.component":"execution",
                                     "io.ai-contained.package-plan":build["plan_sha256"],
                                     own.LABEL:state["label"]}
                return json.dumps(cfg)
            return image + " linux amd64 []"
        def runner(*args):
            state["label"] = args[args.index("--label")+1].split("=",1)[1]
            Path(args[args.index("--iidfile")+1]).write_text(image)
        scope = {"archive_policy":pol or ret.policy(), "archive_deletion_authorized":True}
        def cleanup(operation):
            if automatic:
                clean.finish_new(self.root, operation, self.podman, lambda *a:False, self.show)
        backend.build(self.root, lambda:plan, lambda p:p, self.show,
                      query, lambda _:False, interactive=True, runner=runner,
                      lock=py_fixture.lock, cleanup=cleanup, cleanup_scope=scope)
        return slot

    def actions(self):
        return clean.plan(self.root, self.podman, lambda *a:False)["actions"]

    def clean(self, ask=lambda p:p):
        return clean.run(self.root, self.podman, lambda *a:False, Mock(),
                         ask, self.show, interactive=True, lock=py_fixture.lock)

    def test_python_success_disposes_bundle_and_keeps_receipts(self):
        slot = self.build()
        self.assertFalse((slot / "bundle").exists())
        self.assertEqual({p.name for p in slot.iterdir()},
                         {"acquisition.json","build.json",ret.INTENT,ret.DONE})
        item = inv.acquisition(slot)
        self.assertEqual(item["bundle_integrity"],"disposed-verified-receipt")
        self.assertEqual(item["archive_bytes"],0)
        self.assertEqual(item["build_record"],"verified")
        self.assertEqual(inv.inventory(self.root,self.legacy)["blockers"],[])
        self.assertEqual(self.actions(),[])
        self.assertEqual([a["action"] for a in self.show.call_args.args[0]["completed"]],
                         ["remove-stage","remove-archive-bundle"])

    def test_apt_success_disposes_bundle(self):
        slot = self.build(apt)
        self.assertFalse((slot/"bundle").exists())
        self.assertEqual(inv.acquisition(slot)["kind"],"apt")
        self.assertEqual(inv.inventory(self.root,self.legacy)["blockers"],[])

    def test_completed_disposal_and_candidate_survive_device_identity_change(self):
        from lifecycle import candidate_qualification as qualify
        slot = self.build()
        original = {p.name:p.read_bytes() for p in slot.iterdir()}
        original_identity = own.identity
        def remounted(path):
            device, inode = original_identity(path)
            return [device + 1000, inode]
        build = inv.record(slot / "build.json")
        owner_id = inv.record(slot / ret.INTENT)["build_operation_id"]
        image = build["output_image_id"]
        tag = build["plan"]["candidate"]
        plan = build["plan"]["plan_sha256"]
        config = {"User":"1001:0"}
        def query(*args):
            self.assertIn(args[-1], (image, tag))
            if args[-2] == "{{json .Config}}":
                return json.dumps(dict(config, Labels={
                    "io.ai-contained.component":"execution",
                    "io.ai-contained.package-plan":plan, own.LABEL:owner_id}))
            return image + " linux amd64 []"
        with patch.object(own, "identity", side_effect=remounted), \
             patch.object(qualify.candidate_review, "reviewed_base", return_value=("base",config)):
            self.assertEqual(inv.acquisition(slot)["bundle_integrity"],"disposed-verified-receipt")
            self.assertEqual(qualify.plan(slot.name,self.root,query)["candidate"]["image_id"],image)
            report = inv.inventory(self.root,self.legacy,receipt_only=True)
            self.assertEqual(report["blockers"],[])
            self.assertEqual(report["slots"][0]["build_record"],"verified")
            # Strict cleanup still does not adopt the old filesystem identity.
            self.assertTrue(own.records(self.root)[1])
            self.assertEqual(self.actions(),[])
        self.assertEqual({p.name:p.read_bytes() for p in slot.iterdir()},original)

    def test_remounted_kept_archive_is_readable_but_not_deletable(self):
        slot = self.build(pol=ret.policy(True,1))
        os.utime(slot/"acquisition.json",(time.time()-2*86400,)*2)
        original_identity = own.identity
        def remounted(path):
            device, inode = original_identity(path)
            return [device + 1000, inode]
        with patch.object(own,"identity",side_effect=remounted):
            self.assertEqual(inv.acquisition(slot)["bundle_integrity"],"verified")
            self.assertEqual(self.actions(),[])
            self.assertTrue((slot/"bundle").exists())
            self.assertFalse((slot/ret.INTENT).exists())

    def test_keep_cache_expiry_explicit_clean_and_receipts_unchanged(self):
        slot = self.build(pol=ret.policy(True,1))
        self.assertTrue((slot/"bundle").exists())
        self.assertEqual(self.actions(),[])
        before = {n:(slot/n).read_bytes() for n in ("acquisition.json","build.json")}
        os.utime(slot/"acquisition.json",(time.time()-2*86400,)*2)
        self.assertEqual([a["action"] for a in self.actions()],["remove-archive-bundle"])
        with self.assertRaises(ops.Error):
            self.clean(ask=lambda _:"wrong")
        self.assertTrue((slot/"bundle").exists())
        self.assertEqual(self.clean(),0)
        self.assertEqual({n:(slot/n).read_bytes() for n in before},before)
        self.assertEqual(inv.acquisition(slot)["archive_bytes"],0)

    def test_keep_cache_size_limit(self):
        slot = self.build(pol=ret.policy(True,7,1))
        self.assertFalse((slot/"bundle").exists())

    def test_legacy_slot_remains_protected(self):
        slot = self.build(managed=False)
        self.assertTrue((slot/"bundle").exists())
        self.assertEqual(inv.acquisition(slot)["retention"],"protected-v1")
        self.assertEqual(self.actions(),[])

    def test_disposal_receipt_tamper_and_bundle_reappearance_block(self):
        slot = self.build()
        marker = slot/ret.DONE
        original = marker.read_bytes()
        marker.write_text("{}")
        self.assertTrue(inv.inventory(self.root,self.legacy)["blockers"])
        marker.write_bytes(original)
        (slot/"bundle").mkdir()
        self.assertTrue(inv.inventory(self.root,self.legacy)["blockers"])

    def test_interrupted_disposal_never_reconciles(self):
        slot = self.build(pol=ret.policy(True,1))
        os.utime(slot/"acquisition.json",(time.time()-2*86400,)*2)
        with patch.object(ret.shutil,"rmtree",side_effect=OSError("failure")):
            with self.assertRaises(OSError):
                self.clean()
        self.assertTrue((slot/ret.INTENT).exists())
        self.assertFalse((slot/ret.DONE).exists())
        self.assertTrue((slot/"bundle").exists())
        self.assertTrue(inv.inventory(self.root,self.legacy)["blockers"])
        self.assertEqual(self.actions(),[])

    def test_approval_drift_blocks_archive_removal(self):
        slot = self.build(pol=ret.policy(True,1))
        os.utime(slot/"acquisition.json",(time.time()-2*86400,)*2)
        def changed(phrase):
            (slot/"bundle"/"wheels"/py_fixture.NAME).write_bytes(b"wrong")
            return phrase
        with self.assertRaises(ops.Error):
            self.clean(ask=changed)
        self.assertFalse((slot/ret.INTENT).exists())

    def test_invalid_policy_and_cli_conflicts(self):
        for args in ((True,0,None),(True,366,None),(True,1,0),(True,1,2**31+1)):
            with self.assertRaises(ops.Error):
                ret.policy(*args)
        unexpected = Mock(side_effect=AssertionError("no host observations"))
        for operation, options in (("acquire",{"keep_cache":True}),
                                   ("build",{"cache_max_age":1})):
            with self.assertRaises(ops.Error):
                package_cli.run(operation,Path("/absent"),Path("/absent"),
                                host_check=unexpected,query=unexpected,podman=unexpected,
                                exists=unexpected,interactive=True,ask=unexpected,
                                show=unexpected,**options)
        unexpected.assert_not_called()


if __name__ == "__main__":
    unittest.main()
