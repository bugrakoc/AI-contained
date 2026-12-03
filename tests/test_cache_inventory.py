# SPDX-License-Identifier: GPL-3.0-only
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from lifecycle import cache_inventory as inventory, package_operations as ops
from lifecycle import package_apt_operations as apt
from test_package_operations import locked, evidence, observed, lock, WHEEL, NAME
from test_package_apt_operations import value, DATA, NAME as DEB


class InventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name)
        self.root = self.parent / "ai-contained" / "packages-v1"
        self.legacy = self.parent / "ai-contained-execution-m3"

    def acquire(self, backend, data, archive, filename):
        plan = backend.acquisition_plan(data, evidence(), observed())
        def runner(*args):
            bundle = Path(args[args.index("--volume")+1].split(":/bundle:")[0])
            folder = "debs" if backend is apt else "wheels"
            (bundle / folder / filename).write_bytes(archive)
        backend.acquire(self.root, lambda: plan, lambda p:p, Mock(),
                        interactive=True, runner=runner, lock=lock)
        return plan, self.root / plan["plan_sha256"]

    def test_absent_is_readonly(self):
        result = inventory.inventory(self.root, self.legacy)
        self.assertEqual(result["slots"], [])
        self.assertFalse(result["cleanup_authorized"])
        self.assertFalse(self.root.parent.exists())

    def test_both_backends_and_protected_receipts(self):
        self.legacy.mkdir(mode=0o700)
        for backend,data,archive,filename in ((ops,locked(),WHEEL,NAME),(apt,value(),DATA,DEB)):
            plan,slot = self.acquire(backend,data,archive,filename)
            expected = backend.build_plan(self.root,plan)
            receipt = {"schema":1,"kind":"local-package-build-record","plan":expected,
                       "output_image_id":"a"*64,"runtime_validated":False,
                       "independent_attestation":False,"activation_authorized":False}
            ops.old.write_json(slot/"build.json",receipt)
        before = {p.relative_to(self.parent):p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        report = inventory.inventory(self.root,self.legacy)
        self.assertEqual(report["legacy_build_evidence"],"protected")
        self.assertEqual(report["verified_archive_bytes"],len(WHEEL)+len(DATA))
        self.assertEqual({x["kind"] for x in report["slots"]},{"python","apt"})
        self.assertTrue(all(x["build_record"]=="verified" and not x["cleanup_eligible"] for x in report["slots"]))
        self.assertEqual(before,{p.relative_to(self.parent):p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_tampering_and_linked_slots(self):
        _,slot=self.acquire(ops,locked(),WHEEL,NAME)
        (slot/"bundle/wheels"/NAME).write_bytes(b"tampered")
        (self.root/("b"*64)).symlink_to(self.legacy)
        report=inventory.inventory(self.root,self.legacy)
        self.assertEqual(report["verified_archive_bytes"],0)
        self.assertEqual(len(report["blockers"]),2)
        self.assertTrue(all(x["bundle_integrity"]=="unverified" for x in report["slots"]))

    def test_unknown_stages_are_not_traversed(self):
        ops.private_root(self.root,create=True)
        (self.root/"apt-resolve-i_susbn_").symlink_to("/etc")
        (self.root/"unknown-private").symlink_to("/etc")
        report=inventory.inventory(self.root,self.legacy)
        self.assertEqual(report["unknown_entries"],1)
        self.assertEqual(report["unverified_stages"],[{"id":"apt-resolve-i_susbn_","cleanup_eligible":False}])
        self.assertFalse(report["cleanup_authorized"])
        self.assertTrue(report["blockers"])

    def test_receipt_mismatch_rejected(self):
        plan,slot=self.acquire(ops,locked(),WHEEL,NAME)
        rec=json.loads((slot/"acquisition.json").read_text())
        rec["plan"]["activation_authorized"]=True
        (slot/"acquisition.json").write_text(json.dumps(rec))
        self.assertEqual(inventory.inventory(self.root,self.legacy)["slots"][0]["bundle_integrity"],"unverified")

    def test_duplicate_record_fields(self):
        _,slot=self.acquire(apt,value(),DATA,DEB)
        path=slot/"acquisition.json"
        path.write_text(path.read_text().replace('"schema": 1','"schema": 1, "schema": 1',1))
        self.assertEqual(inventory.inventory(self.root,self.legacy)["slots"][0]["bundle_integrity"],"unverified")


    def test_completed_resolution_is_protected_not_abandoned(self):
        plan=apt.resolution_plan(value()["request"],evidence(),observed())
        def runner(*args):
            bundle=Path(args[args.index("--volume")+1].split(":/bundle:")[0])
            (bundle/"review.json").write_text(json.dumps(value()))
        show=Mock()
        apt.resolve(self.root,lambda:plan,lambda p:p,show,interactive=True,runner=runner,lock=lock)
        result=inventory.inventory(self.root,self.legacy)
        self.assertEqual(result["unverified_stages"],[])
        self.assertEqual(result["blockers"],[])
        self.assertEqual(result["resolution_records"][0]["record_integrity"],"verified")
        self.assertFalse(result["resolution_records"][0]["cleanup_eligible"])
        path=Path(show.call_args.args[0]["review_file"])
        path.write_text("{}")
        result=inventory.inventory(self.root,self.legacy)
        self.assertEqual(len(result["unverified_stages"]),1)
        self.assertEqual(result["resolution_records"],[])
