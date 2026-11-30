# SPDX-License-Identifier: GPL-3.0-only
import unittest
from unittest.mock import patch
from lifecycle import build_evidence as b, migration_activation_preview as a


class ActivationReviewTests(unittest.TestCase):
    def test_completed_preparation_only(self):
        self.assertTrue(a.require_completed({"completed": list(a.prep.STEPS), "pending": None}))
        for state in ({"completed": list(a.prep.STEPS[:-1]), "pending": a.prep.STEPS[-1]},
                      {"completed": list(a.tx.STEPS), "pending": None}):
            with self.assertRaises(a.Error):
                a.require_completed(state)

    def test_exact_stop_amendment(self):
        data = b"[Service]\nRestart=on-failure\nRestartSec=10\nTimeoutStartSec=180\nTimeoutStopSec=45\n"
        amended = a.amendment(data)
        self.assertEqual(amended.replace(b"SuccessExitStatus=143\nRestartForceExitStatus=143\n", b""), data)
        with self.assertRaises(a.Error):
            a.amendment(amended)

    def test_only_cli_may_have_evolved(self):
        old = {"ai-contained": b"old cli", "core/policy.py": b"policy"}
        current = {"ai-contained": b.preview.digest(b"new cli"),
                   "core/policy.py": b.preview.digest(b"policy")}
        read = lambda rev, path: old[path]
        result = b.historical_hashes(b.CORE_REV, current, read)
        self.assertEqual(result["ai-contained"], b.preview.digest(old["ai-contained"]))
        current["core/policy.py"] = b.preview.digest(b"changed")
        with self.assertRaises(b.Error):
            b.historical_hashes(b.CORE_REV, current, read)

    def test_wrong_historical_digest_refused(self):
        plan = {"inputs": {"ai-contained": b.preview.digest(b"new cli")},
                "candidate": "old", "plan_sha256": "a"*64}
        with patch.object(b.core, "prepare", return_value=(plan, {})):
            with self.assertRaises(b.Error):
                b.core_plan("inference", self.fail, lambda *a: b"old cli")

    def test_candidate_tag_and_id_both_verified(self):
        image, digest = b.adoption.REVIEWED["inference"]
        plan = {"plan_sha256": digest, "candidate": "local:test", "base": {}}
        calls = []
        def podman(*args):
            calls.append(args[-1])
            return image + " linux amd64 inference " + digest
        self.assertEqual(b.verify_image("inference", plan, podman)["image_id"], image)
        self.assertEqual(calls, [image, "local:test"])
        with self.assertRaises(b.Error):
            b.verify_image("inference", plan, lambda *a: "b"*64 + " linux amd64 inference " + digest)
