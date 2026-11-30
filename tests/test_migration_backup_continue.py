# SPDX-License-Identifier: GPL-3.0-only
import tempfile
from pathlib import Path
import unittest
from lifecycle import migration_backup_continue as m


class BackupContinuationTests(unittest.TestCase):
    def test_wrong_approval_does_not_lock(self):
        p = {"operation": "reconcile-partial-backup", "activation_authorized": False}
        p["plan_sha256"] = m.tx.digest_record(p)
        with self.assertRaises(m.Error):
            m.execute(None, None, p, "FINISH-BACKUP", self.fail, self.fail,
                      self.fail, self.fail, lock=self.fail)

    def test_backup_pending_reconcile_does_not_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = m.tx.Journal(Path(tmp), "a"*64)
            j.initialize()
            for step in m.prep.STEPS[:4]:
                j.advance(step, lambda: None, lambda: True)
            with self.assertRaises(m.Error):
                j.advance("backup_writable", lambda: None, lambda: False)
            state = j.read()
            with self.assertRaises(m.Error):
                j.reconcile_pending("backup_writable", state, lambda: False)
            self.assertEqual(j.read(), state)
            j.reconcile_pending("backup_writable", state, lambda: True)
            self.assertEqual(j.read()["completed"], list(m.prep.STEPS[:5]))

    def test_resume_rejects_partial_or_unexpected_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            query = lambda *a: "0 1000 1"
            b = m.vol.Backups(Path(tmp), query, lambda: True,
                              m.vol.namespace_digest(query), "b"*64)
            b.archives.mkdir(mode=0o700)
            (b.archives / "ui.tar").touch()
            with self.assertRaises(m.Error):
                b.resume({"cache": {}, "ollama-state": {}}, {"ui": {}, "workspace": {}})
            self.assertTrue((b.archives / "ui.tar").exists())
