# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
from lifecycle import migration_transaction as m


class MigrationTransactionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.j = m.Journal(self.root, "a"*64)
        self.j.initialize()

    def test_intent_before_action_and_completion(self):
        step = m.STEPS[0]
        self.j.advance(step, lambda: self.assertEqual(self.j.read()["pending"], step), lambda: True)
        self.assertEqual(self.j.read()["completed"], [step])
        self.assertIsNone(self.j.read()["pending"])

    def test_failure_blocks_replay(self):
        def fail():
            raise RuntimeError("injected")
        with self.assertRaises(RuntimeError):
            self.j.advance(m.STEPS[0], fail, lambda: True)
        self.assertEqual(m.recovery_class(self.j.read()), "manual-reconciliation-required")
        with self.assertRaises(m.core_build.BuildError):
            self.j.advance(m.STEPS[0], self.fail, self.fail)

    def test_failed_postcondition(self):
        with self.assertRaises(m.core_build.BuildError):
            self.j.advance(m.STEPS[0], lambda: None, lambda: False)
        self.assertEqual(self.j.read()["pending"], m.STEPS[0])

    def test_out_of_order_and_duplicate_initialization(self):
        with self.assertRaises(m.core_build.BuildError):
            self.j.advance(m.STEPS[1], self.fail, self.fail)
        with self.assertRaises(FileExistsError):
            self.j.initialize()
        self.assertEqual(self.j.read()["completed"], [])

    def test_plan_mismatch(self):
        with self.assertRaises(m.core_build.BuildError):
            m.Journal(self.root, "b"*64).read()

    def test_data_risk_and_final_acceptance(self):
        for step in m.STEPS:
            state = self.j.advance(step, lambda: None, lambda: True)
            if step in ("unfence_new", "start_new"):
                self.assertEqual(m.recovery_class(state), "new-writes-possible")
        self.assertEqual(m.recovery_class(state), "validation-recorded-operator-acceptance-required")

    def test_symlink_rejected(self):
        path = self.root / "journal.json"
        path.unlink()
        path.symlink_to("/dev/null")
        with self.assertRaises(OSError):
            self.j.read()

    def test_fences_exclude_retained_network(self):
        self.assertNotIn(m.KEEP, m.OLD + m.NEW)
        self.assertEqual(len(set(m.OLD + m.NEW)), len(m.OLD + m.NEW))

    def test_preview_binding(self):
        a = {"files": {"x": {"sha256": "hash"}}}
        a["plan_sha256"] = m.digest_record(a)
        p = {"preview_sha256": a["plan_sha256"], "blockers": []}
        b = {"adoption_preview_sha256": a["plan_sha256"], "blockers": []}
        b["plan_sha256"] = m.digest_record(b)
        result = m.proposal(a, p, b)
        self.assertFalse(result["apply_allowed"])
        self.assertEqual(result["plan_sha256"], m.digest_record(result))
        b["blockers"].append("changed")
        # A blocked preview cannot authorize anything.
        self.assertEqual(m.proposal(a, p, b)["preliminary_blockers"], ["changed"])
        b["blockers"].clear()
        b["extra"] = True
        with self.assertRaises(m.core_build.BuildError):
            m.proposal(a, p, b)
