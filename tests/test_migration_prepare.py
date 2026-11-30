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

    def test_restore_evidence_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = vol.Backups(Path(tmp), self.fail, lambda: True, "a"*64, "b"*64)
            with patch.object(b, "verify", return_value=True):
                with self.assertRaises(vol.Error):
                    b.verify_restored()

    def test_full_journal_and_failure_boundary(self):
        from contextlib import nullcontext, ExitStack
        from unittest.mock import Mock
        for fail_at in (None, "stop", "backup", "restore"):
            with self.subTest(failure=fail_at), tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
                root = Path(tmp) / "backups" / "m3-adoption"
                config = Path(tmp) / "config"
                config.mkdir(mode=0o700)
                state = {"stopped": False, "fenced": False}
                plan = {"operation": "prepare-stopped-backups-only", "deployment_authorized": False,
                        "steps": list(prep.STEPS), "adoption_preview_sha256": "a"*64,
                        "transaction_directory": str(root), "approved_stopped_external_ids": [],
                        "namespace_mapping_sha256": "b"*64, "configuration": {"legacy": {}, "staged": {}},
                        "guards": {}}
                plan["plan_sha256"] = prep.tx.digest_record(plan)
                def command(*args):
                    if args[0] == "stop":
                        self.assertTrue(state["fenced"])
                        self.assertEqual(args[1:], prep.tx.OLD)
                        self.assertNotIn(prep.tx.KEEP, args)
                        if fail_at == "stop":
                            raise prep.Error("injected stop failure")
                        state["stopped"] = True
                    else:
                        self.assertEqual(args, ("daemon-reload",))
                def query(*args):
                    unit, prop = args[1], args[3]
                    if prop == "DropInPaths":
                        return str(prep.guard.guard_path(config, unit))
                    if prop == "SourcePath":
                        suffix = unit.removesuffix(".service")
                        if suffix in ("ai-contained-m1-inference", "ai-contained-m1-webui",
                                      "ai-contained-m2-webui", "ai-contained-m2-execution"):
                            return str(config / "containers/systemd" / (suffix + ".container"))
                        return str(config / "systemd/user" / unit)
                    self.fail("unexpected query")
                b = Mock()
                b.verify.return_value = True
                b.verify_restored.return_value = True
                if fail_at == "backup":
                    b.create.side_effect = prep.Error("injected backup failure")
                if fail_at == "restore":
                    b.restore_disposable.side_effect = prep.Error("injected restore failure")
                def capture(config, adoption, destination):
                    destination.mkdir(mode=0o700)
                    return {}
                with ExitStack() as stack:
                    for module, name, kw in (
                        (prep.quiet, "check", {"side_effect": lambda *a, **k:
                            {"legacy_baseline_matches": not state["stopped"],
                             "quiescent": state["stopped"], "quiescence_blockers": ["active"]}}),
                        (vol, "namespace_digest", {"return_value": "b"*64}),
                        (prep.cfg, "capture", {"side_effect": capture}),
                        (prep.cfg, "verify", {"return_value": {}}),
                        (prep.cfg, "snapshot", {"return_value": ({}, {})}),
                        (prep.guard, "install", {"return_value": None}),
                        (prep.guard, "verify_loaded", {"return_value": True}),
                        (prep.guard, "block_all", {"side_effect": lambda *a: state.update(fenced=True)}),
                        (prep.guard, "verify", {"side_effect": lambda *a: None if state["fenced"] else "legacy"})):
                        stack.enter_context(patch.object(module, name, **kw))
                    args = (config, {"plan_sha256": "a"*64}, plan, prep.approval_phrase(plan),
                            lambda: plan, query, command, self.fail)
                    if fail_at:
                        with self.assertRaises(prep.Error):
                            prep.execute(*args, lock=nullcontext, backup_factory=lambda *a: b)
                    else:
                        prep.execute(*args, lock=nullcontext, backup_factory=lambda *a: b)
                    journal = prep.tx.Journal(root, plan["plan_sha256"]).read()
                    expected = {"stop": "stop_legacy", "backup": "backup_writable",
                                "restore": "verify_disposable_restore", None: None}
                    self.assertEqual(journal["pending"], expected[fail_at])
                    if fail_at is None:
                        self.assertEqual(journal["completed"], list(prep.STEPS))
                        b.verify_restored.assert_called_once()
                    if fail_at == "stop":
                        b.create.assert_not_called()
                    if fail_at in ("stop", "backup"):
                        b.restore_disposable.assert_not_called()
