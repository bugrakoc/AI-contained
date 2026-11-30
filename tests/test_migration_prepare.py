# SPDX-License-Identifier: GPL-3.0-only
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lifecycle import migration_prepare as prep, migration_volume_backup as vol


class PreparationTests(unittest.TestCase):
    def test_wrong_approval_never_locks_or_mutates(self):
        plan = {"operation": "prepare-stopped-backups-only", "deployment_authorized": False,
                "steps": list(prep.STEPS), "adoption_preview_sha256": "a"*64}
        plan["plan_sha256"] = prep.tx.digest_record(plan)
        with self.assertRaises(prep.Error):
            prep.execute(None, {"plan_sha256": "a"*64}, plan, "PREPARE", self.fail,
                         self.fail, self.fail, self.fail, lock=self.fail)

    def test_rechecked_plan_drift_stops_before_writes(self):
        from contextlib import nullcontext
        plan = {"operation": "prepare-stopped-backups-only", "deployment_authorized": False,
                "steps": list(prep.STEPS), "adoption_preview_sha256": "a"*64}
        plan["plan_sha256"] = prep.tx.digest_record(plan)
        with self.assertRaises(prep.Error):
            prep.execute(None, {"plan_sha256": "a"*64}, plan, prep.approval_phrase(plan),
                         lambda: {}, self.fail, self.fail, self.fail, lock=nullcontext)

    def test_namespace_digest_stable_and_sensitive(self):
        def query(*args):
            return "0 1000 1\n1 100000 65536"
        def changed(*args):
            return "0 1000 1\n1 200000 65536"
        self.assertEqual(vol.namespace_digest(query), vol.namespace_digest(query))
        self.assertNotEqual(vol.namespace_digest(query), vol.namespace_digest(changed))

    def test_source_consumer_refused(self):
        def query(*args):
            if args[0] == "info":
                return "/store"
            if args[0] == "volume":
                return json.dumps({"Name": "v", "Driver": "local", "Options": {},
                                   "Mountpoint": "/store/v/_data"})
            if args[0] == "unshare":
                return json.dumps({"namespace_root": True, "nested_mount": False})
            return "consumer"
        with self.assertRaises(vol.Error):
            vol.path_for(query, "v")

    def test_backup_refuses_failed_quiescence(self):
        with tempfile.TemporaryDirectory() as tmp:
            backup = vol.Backups(Path(tmp), self.fail, lambda: False, "a"*64, "b"*64)
            with self.assertRaises(vol.Error):
                backup.create()
            self.assertFalse(backup.archives.exists())

    def test_backup_mapping_drift_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            backup = vol.Backups(Path(tmp), lambda *a: "0 1000 1", lambda: True,
                                 "a"*64, "b"*64)
            with self.assertRaises(vol.Error):
                backup.create()
            self.assertFalse(backup.archives.exists())

    def test_partial_backup_cannot_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            query = lambda *a: "0 1000 1"
            backup = vol.Backups(Path(tmp), query, lambda: True, vol.namespace_digest(query), "b"*64)
            backup.receipts["ui"] = {}
            with self.assertRaises(vol.Error):
                backup.restore_disposable()

    def test_shared_filesystem_capacity_combined(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev = root.stat().st_dev
            fs = os.statvfs(root)
            available = fs.f_bavail * fs.f_frsize
            paths = {"ui": (root, {"device": dev, "available_bytes": available})}
            with patch.object(vol, "measure", return_value=available//2+1):
                with self.assertRaises(vol.Error):
                    vol.capacity(self.fail, root, paths)
