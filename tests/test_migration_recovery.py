# SPDX-License-Identifier: GPL-3.0-only
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import nullcontext
from lifecycle import migration_commands as cmd, migration_recovery as rec


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name)
        (self.config / "systemd/user").mkdir(parents=True)
        (self.config / "ai-contained").mkdir()
        self.plan = {"guards": rec.guard.storage.guard_preview(self.config)}

    def test_complete_partial_without_authorizing(self):
        root = rec.guard.selector_path(self.config)
        root.mkdir(mode=0o700)
        (root / "legacy").mkdir(mode=0o700)
        unit = rec.tx.OLD[0]
        path = rec.guard.guard_path(self.config, unit)
        path.parent.mkdir(mode=0o700)
        rec.guard.publish(path, rec.guard.guard_bytes(self.config, "legacy"))
        self.assertEqual(rec.partial_guards(self.config, self.plan)["guard_units_present"], [unit])
        rec.complete_guards(self.config, self.plan)
        self.assertIsNone(rec.guard.verify(self.config))

    def test_unknown_partial_entries_refused(self):
        root = rec.guard.selector_path(self.config)
        root.mkdir(mode=0o700)
        (root / "foreign").touch()
        with self.assertRaises(rec.Error):
            rec.complete_guards(self.config, self.plan)
        self.assertTrue((root / "foreign").exists())

    def test_new_authorization_refused(self):
        rec.guard.install(self.config, self.plan["guards"])
        rec.guard.block_all(self.config)
        rec.guard.permit(self.config, "new", lambda: True)
        with self.assertRaises(rec.Error):
            rec.partial_guards(self.config, self.plan)

    def test_wrong_recovery_phrase_no_lock(self):
        plan = {"operation": "recover-legacy-before-activation"}
        plan["plan_sha256"] = rec.tx.digest_record(plan)
        with self.assertRaises(rec.Error):
            rec.recover(self.config, self.config, plan, "RECOVER", self.fail, self.fail,
                        self.fail, self.fail, lock=self.fail)

    def test_scope_commands(self):
        calls = []
        c = cmd.Commands(self.config, self.fail, run=lambda *a: calls.append(a) or "")
        c.systemd("stop", *rec.tx.OLD)
        c.systemd("start", "ai-contained-m2.target")
        self.assertEqual(len(calls), 2)
        for args in (("start", "ai-contained.target"), ("stop", rec.tx.KEEP),
                     ("enable", "anything.service")):
            with self.assertRaises(cmd.Error):
                c.systemd(*args)
        for args in (("rm", "-f", "davincibox"), ("volume", "rm", "x"),
                     ("run", "image"), ("volume", "create", "x")):
            with self.assertRaises(cmd.Error):
                c.podman(*args)
        self.assertEqual(len(calls), 2)

    def test_worker_and_volume_names_scoped(self):
        calls = []
        c = cmd.Commands(self.config, self.fail, run=lambda *a: calls.append(a) or "")
        token = "a"*64
        label = rec.vol.LABEL + "=" + token
        c.podman("volume", "create", "--label", label,
                 "ai-contained-m3-restore-" + token[:24] + "-ui")
        args = ("unshare", "python3", "-B", "-c", rec.vol.WORKER, str(rec.vol.ROOT),
                "verify", "/store/source", str(self.config / "archives/ui.tar"), "{}")
        c.podman(*args)
        with self.assertRaises(cmd.Error):
            c.podman(*args[:-2], "/elsewhere/ui.tar", "{}")
        with self.assertRaises(cmd.Error):
            c.podman("volume", "create", "--label", label, "ai-contained-m2-ui")
        self.assertEqual(len(calls), 2)
