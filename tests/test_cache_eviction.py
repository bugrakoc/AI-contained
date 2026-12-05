# SPDX-License-Identifier: GPL-3.0-only
"""Unbuilt archive retirement never overwrites historical receipts."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from lifecycle import cache_cleanup as clean, cache_inventory as inv, cache_eviction as ev
from lifecycle import cache_ownership as own, cache_reuse, cache_retention as ret
from lifecycle import package_operations as ops, package_apt_operations as apt, package_cli
import test_package_operations as py_fixture
import test_package_apt_operations as apt_fixture


class EvictionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"ai-contained"/"packages-v1"
        self.legacy=Path(tmp.name)/"legacy"
        self.show=Mock()

    def podman(self,*args):
        if args[0]=="ps":
            return ""
        raise AssertionError(args)

    def exists(self,*args):
        return False

    def managed(self,backend=ops,no_cache=False,variant=None):
        if backend is ops:
            plan=py_fixture.plan()
        else:
            plan=apt.acquisition_plan(apt_fixture.value(),py_fixture.evidence(),py_fixture.observed())
        body=dict({k:v for k,v in plan.items() if k!="plan_sha256"},archive_lifecycle=ret.MANAGED)
        if no_cache:
            body["archive_reuse"]=False
        if variant is not None:
            body["transaction"]=dict(body["transaction"],reference=variant)
        return ops.seal(body)

    def acquire(self,plan,backend=ops,reuse=True):
        rel,data=(Path("wheels")/py_fixture.NAME,py_fixture.WHEEL) if backend is ops else (Path("debs")/apt_fixture.NAME,apt_fixture.DATA)
        def runner(*args):
            bundle=Path(args[args.index("--volume")+1].split(":/bundle:")[0])
            (bundle/rel).write_bytes(data)
        backend.acquire(self.root,lambda:plan,lambda p:p,self.show,
                        interactive=True,runner=runner,lock=py_fixture.lock,reuse=reuse)
        return ops.slot_path(self.root,plan)

    def fail_build(self,plan,backend=ops):
        scope={"archive_policy":ret.policy(),"archive_deletion_authorized":True,
               "retire_unbuilt_on_failure":plan.get("archive_reuse") is False}
        def cleanup(operation):
            clean.finish_new(self.root,operation,self.podman,self.exists,self.show)
        with self.assertRaises(own.RunnerFailed):
            backend.build(self.root,lambda:plan,lambda p:p,self.show,
                          Mock(return_value=json.dumps({"User":"1001:0"})),lambda _:False,
                          interactive=True,runner=Mock(side_effect=own.RunnerFailed("test failure")),
                          lock=py_fixture.lock,reuse=True,cleanup=cleanup,cleanup_scope=scope)

    def preview(self,discard=()):
        return clean.plan(self.root,self.podman,self.exists,discard=discard)

    def run_clean(self,discard=(),ask=lambda p:p):
        return clean.run(self.root,self.podman,self.exists,Mock(),ask,self.show,
                         interactive=True,lock=py_fixture.lock,discard=discard)

    def test_expired_unbuilt_retirement_and_fresh_generation(self):
        plan=self.managed()
        slot=self.acquire(plan)
        receipt=(slot/"acquisition.json").read_bytes()
        os.utime(slot/"acquisition.json",(time.time()-8*86400,)*2)
        self.assertEqual(self.preview()["actions"][0]["intent"]["reason"],"expired")
        self.assertEqual(self.run_clean(),0)
        self.assertFalse((slot/"bundle").exists())
        self.assertEqual((slot/"acquisition.json").read_bytes(),receipt)
        self.assertEqual(inv.acquisition(slot)["bundle_integrity"],"retired-verified-receipt")
        next_plan=ev.current_plan(self.root,plan)
        self.assertNotEqual(next_plan,plan)
        self.assertEqual(ev.current_plan(self.root,plan),next_plan)
        next_slot=self.acquire(next_plan)
        self.assertNotEqual(slot,next_slot)
        self.assertTrue((next_slot/"bundle").is_dir())
        self.assertEqual(inv.inventory(self.root,self.legacy)["blockers"],[])

    def test_retired_apt_receipt_survives_device_identity_change(self):
        plan=self.managed(apt)
        slot=self.acquire(plan,apt)
        self.run_clean([slot.name])
        original={p.name:p.read_bytes() for p in slot.iterdir()}
        original_identity=own.identity
        def remounted(path):
            device,inode=original_identity(path)
            return [device+1000,inode]
        with patch.object(own,"identity",side_effect=remounted):
            self.assertEqual(inv.acquisition(slot)["bundle_integrity"],"retired-verified-receipt")
            self.assertNotEqual(ev.current_plan(self.root,plan),plan)
            self.assertEqual(self.preview()["actions"],[])
        self.assertEqual({p.name:p.read_bytes() for p in slot.iterdir()},original)

    def test_failed_bundle_count_preserves_latest_and_receipts(self):
        first=self.managed(variant="first")
        second=self.managed(variant="second")
        slot1=self.acquire(first)
        self.fail_build(first)
        slot2=self.acquire(second)
        self.fail_build(second)
        preview=self.preview()
        self.assertEqual(len(preview["actions"]),1)
        self.assertEqual(preview["actions"][0]["intent"]["slot"],slot1.name)
        self.assertEqual(preview["actions"][0]["intent"]["reason"],"failed-cache-limit")
        self.assertEqual(self.run_clean(),0)
        self.assertFalse((slot1/"bundle").exists())
        self.assertTrue((slot2/"bundle").exists())
        self.assertTrue(cache_reuse.verified(self.root,second,ops)["cache_hit"])

    def test_no_cache_failed_build_retires_automatically(self):
        plan=self.managed(no_cache=True)
        slot=self.acquire(plan)
        self.fail_build(plan)
        self.assertFalse((slot/"bundle").exists())
        self.assertEqual(inv.acquisition(slot)["bundle_integrity"],"retired-verified-receipt")
        self.assertTrue(self.show.call_args.args[0]["cleanup_complete"])
        self.assertEqual(ev.current_plan(self.root,plan)["archive_reuse"],False)

    def test_no_cache_pending_explicit_discard_apt(self):
        plan=self.managed(apt,no_cache=True)
        slot=self.acquire(plan,apt)
        with self.assertRaises(ops.Error):
            self.acquire(plan,apt)
        self.assertEqual(self.preview()["actions"],[])
        self.assertEqual(self.preview([slot.name])["actions"][0]["intent"]["reason"],"explicit-discard")
        with self.assertRaises(ops.Error):
            self.run_clean([slot.name],ask=lambda _:"wrong")
        self.assertTrue((slot/"bundle").exists())
        self.assertEqual(self.run_clean([slot.name]),0)
        self.assertEqual(inv.acquisition(slot)["bundle_integrity"],"retired-verified-receipt")
        self.acquire(ev.current_plan(self.root,plan),apt)

    def test_legacy_and_unresolved_build_cannot_be_discarded(self):
        old=self.acquire(py_fixture.plan(),reuse=False)
        with self.assertRaises(ops.Error):
            self.preview([old.name])
        plan=self.managed()
        slot=self.acquire(plan)
        op=own.Operation(self.root,"python-build",ops.build_plan(self.root,plan))
        op.advance("running")
        with self.assertRaises(ops.Error):
            self.preview([slot.name])
        self.assertTrue((slot/"bundle").exists())

    def test_retired_evidence_tamper_prevents_generation(self):
        plan=self.managed()
        slot=self.acquire(plan)
        self.run_clean([slot.name])
        (slot/ev.DONE).write_text("{}")
        with self.assertRaises(ops.Error):
            ev.current_plan(self.root,plan)

    def test_no_cache_conflict_refused_before_observation(self):
        unexpected=Mock(side_effect=AssertionError("must not query"))
        with self.assertRaises(ops.Error):
            package_cli.run("build",Path("/absent"),Path("/absent"),host_check=unexpected,
                            query=unexpected,podman=unexpected,exists=unexpected,interactive=True,
                            ask=unexpected,show=unexpected,no_cache=True,keep_cache=True)
        unexpected.assert_not_called()


if __name__=="__main__":
    unittest.main()
