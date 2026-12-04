# SPDX-License-Identifier: GPL-3.0-only
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import cache_ownership as own, cache_inventory as inventory
from lifecycle import package_operations as ops
from test_package_operations import plan, lock, WHEEL, NAME


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "ai-contained" / "packages-v1"
        self.legacy = Path(tmp.name) / "historical"
        self.plan = plan()

    def acquire(self, runner):
        ops.acquire(self.root, lambda: self.plan, lambda p: p, Mock(),
                    interactive=True, runner=runner, lock=lock)

    def test_intent_precedes_stage_creation(self):
        ops.private_root(self.root, create=True)
        original = Path.mkdir
        seen = []
        def mkdir(path, *args, **kwargs):
            if path.name.startswith("stage-"):
                rows, _ = own.records(self.root)
                seen.append(rows[0]["phase"])
                self.assertFalse(path.exists())
            return original(path, *args, **kwargs)
        with patch.object(Path, "mkdir", mkdir):
            operation = own.Operation(self.root, "python-acquire", self.plan)
        self.assertEqual(seen, ["intent"])
        self.assertEqual(operation.record["phase"], "staged")

    def test_runner_bound_to_record_before_invocation(self):
        def runner(*args):
            rows, blockers = own.records(self.root)
            row = rows[0]
            self.assertEqual(row["phase"], "running")
            self.assertIn(own.LABEL + "=" + row["id"], args)
            self.assertEqual(args[args.index("--name") + 1], row["container"])
            self.assertTrue(blockers)
            cidfile = Path(args[args.index("--cidfile") + 1])
            self.assertEqual(cidfile.parent, self.root / own.DIRECTORY)
            cidfile.write_text("a" * 64)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.acquire(runner)
        report = inventory.inventory(self.root, self.legacy)
        self.assertEqual(report["operations"][0]["container_id"], "a" * 64)
        self.assertEqual(report["operations"][0]["phase"], "running")
        self.assertFalse(report["operations"][0]["cleanup_eligible"])
        self.assertTrue(report["blockers"])

    def test_success_keeps_original_receipt_layout(self):
        def runner(*args):
            bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
            (bundle / "wheels" / NAME).write_bytes(WHEEL)
        self.acquire(runner)
        report = inventory.inventory(self.root, self.legacy)
        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["operations"][0]["phase"], "published")
        self.assertEqual(report["slots"][0]["retention"], "protected-v1")
        slot = self.root / self.plan["plan_sha256"]
        self.assertEqual({p.name for p in slot.iterdir()}, {"bundle", "acquisition.json"})

    def test_stage_replacement_refused(self):
        ops.private_root(self.root, create=True)
        operation = own.Operation(self.root, "python-acquire", self.plan)
        operation.stage.rename(operation.stage.with_name("unrelated"))
        operation.stage.mkdir(mode=0o700)
        runner = Mock()
        with self.assertRaises(own.Error):
            operation.run(runner, "run", "--name", operation.record["container"])
        runner.assert_not_called()
        rows, blockers = own.records(self.root)
        self.assertEqual(rows, [])
        self.assertTrue(blockers)

    def test_linked_stage_refused(self):
        ops.private_root(self.root, create=True)
        operation = own.Operation(self.root, "python-acquire", self.plan)
        operation.stage.rmdir()
        operation.stage.symlink_to("/etc")
        rows, blockers = own.records(self.root)
        self.assertEqual(rows, [])
        self.assertTrue(blockers)
        self.assertTrue(operation.stage.is_symlink())

    def test_sealed_path_traversal_refused(self):
        ops.private_root(self.root, create=True)
        operation = own.Operation(self.root, "python-acquire", self.plan)
        record = dict(operation.record)
        record.pop("record_sha256")
        record["stage"] = "../outside"
        operation.path.write_text(json.dumps(own.seal(record)))
        rows, blockers = own.records(self.root)
        self.assertEqual(rows, [])
        self.assertTrue(blockers)

    def test_partial_record_and_unrelated_resources_retained(self):
        ops.private_root(self.root, create=True)
        directory = own.journal(self.root, create=True)
        (directory / ".pending-example").write_text("{")
        unrelated = self.root / "stage-12345678"
        unrelated.mkdir(mode=0o700)
        before = sorted(str(p) for p in self.root.rglob("*"))
        report = inventory.inventory(self.root, self.legacy)
        self.assertTrue(report["blockers"])
        self.assertFalse(report["cleanup_authorized"])
        self.assertEqual(before, sorted(str(p) for p in self.root.rglob("*")))

    def test_rename_interruption_is_not_cleanup_authority(self):
        def runner(*args):
            bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
            (bundle / "wheels" / NAME).write_bytes(WHEEL)
        with patch.object(own.Operation, "published", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.acquire(runner)
        report = inventory.inventory(self.root, self.legacy)
        self.assertEqual(report["operations"][0]["observation"], "publication-pending")
        self.assertEqual(report["slots"][0]["bundle_integrity"], "verified")
        self.assertFalse(report["operations"][0]["cleanup_eligible"])


if __name__ == "__main__":
    unittest.main()
