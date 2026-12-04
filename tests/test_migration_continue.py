# SPDX-License-Identifier: GPL-3.0-only
import tempfile
from pathlib import Path
import unittest
from lifecycle import migration_continue as m, migration_commands as cmd


class ContinuationTests(unittest.TestCase):
    def observation(self):
        states = {u: {"load": "loaded", "active": "inactive"} for u in m.tx.OLD}
        states.update({u: {"load": "not-found", "active": "inactive"} for u in m.tx.NEW})
        states[m.tx.KEEP] = {"load": "loaded", "active": "active"}
        states[m.UNIT]["active"] = "failed"
        return {"unit_states": states, "known_containers_present": [], "queued_units": [],
                "named_volume_consumer_counts": {"v": 0}, "retained_network_active": True,
                "quiescence_blockers": ["Deployment units not all inactive"]}

    def test_exact_shutdown_only(self):
        self.assertTrue(m.stopped_except_reviewed_failure(self.observation()))
        for key, value in (("known_containers_present", ["old"]), ("queued_units", ["old"]),
                           ("named_volume_consumer_counts", {"v": 1}),
                           ("retained_network_active", False), ("quiescence_blockers", ["other"])):
            obs = self.observation()
            obs[key] = value
            with self.assertRaises(m.Error):
                m.stopped_except_reviewed_failure(obs)

    def test_wrong_exit_or_pid_refused(self):
        self.assertEqual(m.failure_state(lambda *a: m.EXPECTED[a[3]]), m.EXPECTED)
        for key, value in (("ExecMainStatus", "137"), ("MainPID", "10"), ("Result", "timeout")):
            with self.assertRaises(m.Error):
                m.failure_state(lambda *a: value if a[3] == key else m.EXPECTED[a[3]])

    def test_pending_reconciliation_requires_postcondition(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = m.tx.Journal(Path(tmp), "a"*64)
            j.initialize()
            for step in m.prep.STEPS[:2]:
                j.advance(step, lambda: None, lambda: True)
            with self.assertRaises(m.Error):
                j.advance("stop_legacy", lambda: None, lambda: False)
            state = j.read()
            with self.assertRaises(m.Error):
                j.reconcile_pending("stop_legacy", state, lambda: False)
            self.assertEqual(j.read(), state)
            j.reconcile_pending("stop_legacy", state, lambda: True)
            self.assertEqual(j.read()["completed"], list(m.prep.STEPS[:3]))
            with self.assertRaises(m.Error):
                j.reconcile_pending("stop_legacy", state, lambda: True)

    def test_wrong_approval_no_lock(self):
        plan = {"operation": "reconcile-stop-and-finish-backups", "activation_authorized": False}
        plan["plan_sha256"] = m.tx.digest_record(plan)
        with self.assertRaises(m.Error):
            m.execute(None, None, plan, "CONTINUE", self.fail, self.fail,
                      self.fail, self.fail, lock=self.fail)

    def test_only_exact_reset_allowed(self):
        calls = []
        c = cmd.Commands(Path("/tmp"), self.fail, run=lambda *a: calls.append(a))
        c.systemd("reset-failed", m.UNIT)
        for args in (("reset-failed",), ("reset-failed", "other.service")):
            with self.assertRaises(m.Error):
                c.systemd(*args)
        self.assertEqual(len(calls), 1)
