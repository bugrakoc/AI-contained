# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from lifecycle import migration_staged_activation as m


class StagedActivationTests(unittest.TestCase):
    def test_incomplete_or_unreviewed_stage_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {"completed": list(m.tx.STEPS[:7]), "pending": "verify_effective_units"}
            staged = {"plan_sha256": m.stage.REVIEWED_STAGE}
            with self.assertRaises(m.Error):
                m.completion(Path(tmp), {}, staged, state)
            state = {"completed": list(m.tx.STEPS[:8]), "pending": None}
            with self.assertRaises(m.Error):
                m.completion(Path(tmp), {}, {"plan_sha256": "a"*64}, state)

    def test_prior_activation_or_reversal_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staged = {"plan_sha256": m.stage.REVIEWED_STAGE}
            state = {"completed": list(m.tx.STEPS[:8]), "pending": None}
            for name in ("activation-intent.json", m.stage.REVERSE_INTENT, "recovery-intent.json"):
                path = root / name
                path.touch()
                with self.assertRaises(m.Error):
                    m.completion(root, {}, staged, state)
                path.unlink()
