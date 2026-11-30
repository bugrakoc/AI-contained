# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import os
import tempfile
import unittest
from lifecycle import migration_config as m


class MigrationConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "config"
        self.config.mkdir(mode=0o700)
        self.bundle = self.root / "bundle"
        legacy = {}
        for i, rel in enumerate(sorted(m.OLD)):
            p = self.config / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            data = ("fixture " + rel).encode()
            p.write_bytes(data)
            p.chmod(0o700 if rel.endswith(".sh") else 0o644)
            legacy[str(i)] = {"path": rel, "sha256": m.preview.digest(data)}
        files = {}
        for rel in m.NEW:
            data = "new " + rel
            files[rel] = {"content": data, "sha256": m.preview.digest(data.encode()),
                          "mode": "0700" if rel.endswith(".sh") else "0600"}
        self.plan = {"legacy": legacy, "legacy_extra_unit_hashes": {},
                     "files": files, "blockers": []}
        self.plan["plan_sha256"] = m.migration_transaction.digest_record(self.plan)

    def test_capture_and_verify_without_live_changes(self):
        before = m.snapshot(self.config, self.plan)
        receipt = m.capture(self.config, self.plan, self.bundle)
        self.assertEqual(receipt, m.verify(self.bundle, receipt))
        self.assertEqual(before, m.snapshot(self.config, self.plan))
        self.assertEqual(len(receipt["legacy"]), 9)
        self.assertEqual(len(receipt["staged"]), 6)
        with self.assertRaises(FileExistsError):
            m.capture(self.config, self.plan, self.bundle)

    def test_legacy_drift_refused_before_capture(self):
        (self.config / sorted(m.OLD)[0]).write_text("changed")
        with self.assertRaises(m.Error):
            m.capture(self.config, self.plan, self.bundle)
        self.assertFalse(self.bundle.exists())

    def test_new_collision_refused(self):
        p = self.config / sorted(m.NEW)[0]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.symlink_to("/nonexistent")
        with self.assertRaises(m.Error):
            m.capture(self.config, self.plan, self.bundle)

    def test_tampered_bundle_refused(self):
        receipt = m.capture(self.config, self.plan, self.bundle)
        (self.bundle / "legacy" / sorted(m.OLD)[0]).write_text("changed")
        with self.assertRaises(m.Error):
            m.verify(self.bundle, receipt)

    def test_unexpected_bundle_entry_refused(self):
        receipt = m.capture(self.config, self.plan, self.bundle)
        (self.bundle / "foreign").touch()
        with self.assertRaises(m.Error):
            m.verify(self.bundle, receipt)

    def test_linked_legacy_file_refused(self):
        p = self.config / sorted(m.OLD)[0]
        os.link(p, self.root / "link")
        with self.assertRaises(m.Error):
            m.capture(self.config, self.plan, self.bundle)

    def test_plan_tamper_refused(self):
        self.plan["files"][sorted(m.NEW)[0]]["content"] = "tampered"
        with self.assertRaises(m.Error):
            m.snapshot(self.config, self.plan)
