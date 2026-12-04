# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lifecycle import migration_host_coordinator as c, migration_host_policy as p
from lifecycle import migration_registry as r, migration_mapping as m


class StopReconciliationTests(unittest.TestCase):
    def host(self,root):
        h=object.__new__(c.Host)
        h.root=root
        h.config=root
        h.query=None
        h.plan=r.plan("a"*32,None,m.adoption.VOLUMES,{k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
        c.tx.Journal(root,h.plan["plan_sha256"]).initialize()
        return h

    def test_exact_reconciliation_is_recorded_before_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            h=self.host(Path(tmp))
            h.reviewed_exit_143=lambda:True
            h.stopped=lambda:True
            class Manager:
                def stop_both(_,check):
                    raise c.Error("shutdown failure")
                def reset_reviewed_legacy_execution(_,check):
                    self.assertTrue(check())
                    logs=list(h.root.glob("legacy-exit143-*.json"))
                    self.assertEqual(len(logs),1)
                    self.assertEqual(r.read(logs[0])["transaction"],r.reference(h.plan))
            h.manager=Manager()
            with patch.object(c.migration_continue,"failure_state",return_value=c.migration_continue.EXPECTED):
                self.assertTrue(h.stop_both())

    def test_unknown_stop_failure_is_not_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            h=self.host(Path(tmp))
            h.stopped=lambda:False
            def reject():
                raise c.Error("foreign consumer remains")
            h.reviewed_exit_143=reject
            class Manager:
                def stop_both(_,check):
                    raise c.Error("shutdown failure")
                def reset_reviewed_legacy_execution(_,check):
                    self.fail("unexpected reset")
            h.manager=Manager()
            with self.assertRaises(c.Error):
                h.stop_both()
            self.assertFalse(list(h.root.glob("legacy-exit143-*.json")))

    def test_manager_reset_is_fenced_and_specific(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            manager=p.Manager(Path(tmp),None,None,run=lambda args,*rest:calls.append(args))
            with patch.object(p.guard,"verify",return_value="legacy"):
                with self.assertRaises(p.Error):
                    manager.reset_reviewed_legacy_execution(lambda:True)
            with patch.object(p.guard,"verify",return_value=None), \
                 patch.object(c.migration_continue,"failure_state",return_value=c.migration_continue.EXPECTED):
                manager.reset_reviewed_legacy_execution(lambda:True)
            self.assertEqual(calls,[("systemctl","--user","reset-failed",c.migration_continue.UNIT)])
