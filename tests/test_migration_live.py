# SPDX-License-Identifier: GPL-3.0-only
import contextlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lifecycle import migration_live as m


class LiveActivationTests(unittest.TestCase):
    def fixture(self, root):
        journal = m.tx.Journal(root, "a"*64)
        journal.initialize()
        for step in m.tx.STEPS[:8]:
            journal.advance(step, lambda: None, lambda: True)
        reviewed = {"operation": "review-controlled-activation", "activation_authorized": False,
                    "apply_allowed": False, "blockers": [], "implementation_blockers": [],
                    "reserve": {"all_reserve_inventories_verified": True},
                    "preparation_sha256": "a"*64, "journal": journal.read()}
        reviewed["plan_sha256"] = m.tx.digest_record(reviewed)
        return journal, reviewed

    def test_refuse_unimplemented_or_unapproved_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, reviewed = self.fixture(Path(tmp))
            reviewed["implementation_blockers"] = ["rollback"]
            reviewed["plan_sha256"] = m.tx.digest_record(reviewed)
            with self.assertRaises(m.Error):
                m.execute(None, None, reviewed, "ACTIVATE " + reviewed["plan_sha256"],
                          self.fail, self.fail, self.fail, self.fail, self.fail, lock=self.fail)

    def run_case(self, root, fail):
        journal, reviewed = self.fixture(root)
        state = [None]
        events = []
        def role(_):
            return state[0]
        def permit(_, name, stopped):
            self.assertTrue((root / m.INTENT).exists())
            self.assertEqual(journal.read()["pending"], "unfence_new")
            self.assertTrue(stopped())
            state[0] = name
            events.append("permit")
        def fence(_):
            state[0] = None
            events.append("fence")
        def command(*args):
            events.append(args)
            if args[0] == "start":
                self.assertEqual(journal.read()["pending"], "start_new")
                if fail == "start":
                    raise m.Error("synthetic start failure")
            else:
                self.assertIsNone(state[0])
                self.assertEqual(args, ("stop", *m.tx.NEW))
        def observe():
            return {"unit_states": {u: {"active": "active" if state[0] else "inactive"} for u in m.tx.NEW},
                    "quiescent": state[0] is None, "queued_units": [], "known_containers_present": [],
                    "named_volume_consumer_counts": {"ui": 0}}
        def validate():
            self.assertEqual(journal.read()["pending"], "validate_new")
            return {"passed": fail != "validate"}
        def execute():
            return m.execute(None, root, reviewed, "ACTIVATE " + reviewed["plan_sha256"],
                             lambda: reviewed, lambda: state[0] is None, command, observe, validate,
                             lock=contextlib.nullcontext, role=role, permit=permit, fence=fence)
        if fail:
            with self.assertRaises(m.Error):
                execute()
            self.assertIsNone(state[0])
            self.assertTrue((root / m.CONTAINMENT_COMPLETE).exists())
            self.assertFalse((root / m.COMPLETE).exists())
            self.assertEqual(journal.read()["pending"], "start_new" if fail == "start" else "validate_new")
            self.assertEqual(events[-2:], ["fence", ("stop", *m.tx.NEW)])
        else:
            result = execute()
            self.assertTrue(result["operator_acceptance_required"])
            self.assertEqual(journal.read()["completed"], list(m.tx.STEPS))
            self.assertEqual(state[0], "new")
            self.assertFalse((root / m.CONTAINMENT_INTENT).exists())

    def test_activation_success_journal_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_case(Path(tmp), None)

    def test_start_failure_fences_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_case(Path(tmp), "start")

    def test_validation_failure_fences_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_case(Path(tmp), "validate")

    def test_reserve_refuses_wrong_rehearsal_intent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / m.reserve.DIRECTORY).mkdir(mode=0o700)
            with patch.object(m.reserve.rec, "read_json", return_value={"plan_sha256": "b"*64}):
                with self.assertRaises(m.Error):
                    m.reserve.read_reserve(root, {})
