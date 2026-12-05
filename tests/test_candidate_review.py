# SPDX-License-Identifier: GPL-3.0-only
import json
import unittest
from unittest.mock import patch

from lifecycle import candidate_review as review, cache_ownership

IMAGE = "a" * 64
BASE = "b" * 64
PLAN = "c" * 64
SLOT = "d" * 64
OWNER = "e" * 32
TAG = "localhost/ai-contained-execution:pkg-v1-" + "f" * 24
CONFIG = {"User": "1001:0", "Entrypoint": ["entrypoint"]}
LABELS = {"io.ai-contained.component": "execution",
          "io.ai-contained.package-plan": PLAN, cache_ownership.LABEL: OWNER}
ROW = {"id": SLOT, "image_id": IMAGE, "candidate": TAG, "kind": "python",
       "build_plan_sha256": PLAN, "retention": "managed-v1",
       "build_record": "verified", "bundle_integrity": "disposed-verified-receipt"}
OP = {"id": OWNER, "kind": "python-build", "phase": "published", "slot": SLOT,
      "image_id": IMAGE, "candidate": TAG, "plan_sha256": PLAN}


class CandidateReviewTests(unittest.TestCase):
    def podman(self, *args):
        self.assertEqual(args[:3], ("image", "inspect", "--format"))
        fmt, ref = args[3:]
        self.assertIn(ref, (IMAGE, TAG, BASE))
        if fmt == "{{json .Config}}":
            return json.dumps(dict(CONFIG, Labels={} if ref == BASE else LABELS))
        return (BASE if ref == BASE else IMAGE) + " linux amd64 []"

    def inspect(self, row=ROW, ops=(OP,), podman=None):
        return review.inspect_candidate(row, ops, podman or self.podman, CONFIG)

    def test_accepted_base_checks_exact_id_and_labels_without_git(self):
        with patch.dict(review.adoption_preview.REVIEWED, execution=(BASE, PLAN)):
            def base_query(*args):
                if args[-2] == "{{json .Config}}":
                    return json.dumps(dict(CONFIG, Labels={"io.ai-contained.component": "execution",
                                                            "io.ai-contained.build-plan": PLAN}))
                return self.podman(*args)
            self.assertEqual(review.reviewed_base(base_query), (BASE, CONFIG))
            with self.assertRaises(review.Error):
                review.reviewed_base(self.podman)
            def wrong_image(*args):
                if args[-2] == "{{json .Config}}":
                    return base_query(*args)
                return IMAGE + " linux amd64 []"
            with self.assertRaises(review.Error):
                review.reviewed_base(wrong_image)

    def test_verified_candidate(self):
        self.assertEqual(self.inspect(), "published-journal")

    def test_historical_receipt_not_ownership(self):
        self.assertEqual(self.inspect(dict(ROW, retention="protected-v1"), ()),
                         "historical-receipt-only")

    def test_managed_missing_journal_rejected(self):
        with self.assertRaises(review.Error):
            self.inspect(ops=())

    def test_mismatched_or_ambiguous_journal_rejected(self):
        for ops in ((dict(OP, slot="1"*64),), (OP, dict(OP, id="2"*32)),
                    (dict(OP, phase="failed"),)):
            with self.subTest(ops=ops), self.assertRaises(review.Error):
                self.inspect(ops=ops)

    def test_retagged_image_rejected(self):
        def retag(*args):
            if args[-1] == TAG and args[-2] != "{{json .Config}}":
                return BASE + " linux amd64 []"
            return self.podman(*args)
        with self.assertRaises(review.Error):
            self.inspect(podman=retag)

    def test_config_and_provenance_drift_rejected(self):
        for changes in ({"User": "0"}, {"Labels": {}},
                        {"Labels": dict(LABELS, **{cache_ownership.LABEL: "0"*32})}):
            def drift(*args):
                if args[-2] == "{{json .Config}}":
                    return json.dumps(dict(dict(CONFIG, Labels=LABELS), **changes))
                return self.podman(*args)
            with self.subTest(changes=changes), self.assertRaises(review.Error):
                self.inspect(podman=drift)

    def test_second_snapshot_detects_drift(self):
        count = 0
        def changing(*args):
            nonlocal count
            if args[-1] == TAG and args[-2] != "{{json .Config}}":
                count += 1
                if count == 2:
                    return BASE + " linux amd64 []"
            return self.podman(*args)
        with self.assertRaises(review.Error):
            self.inspect(podman=changing)

    def report(self, blockers=(), ops=(OP,), slots=(ROW,)):
        observed = {"transaction": {"reference": {"id": "fixture"}}}
        def inventory(*_, receipt_only=False):
            self.assertTrue(receipt_only)
            return {"blockers": blockers, "slots": slots, "operations": ops}
        return review.report(None, None, observed, None, self.podman,
                             inventory=inventory, base_review=lambda _: (BASE, CONFIG))

    @patch.object(review.package_state, "verify", return_value="stopped")
    def test_report_never_authorizes_and_preserves_blockers(self, verify):
        result = self.report(blockers=["cache blocker"])
        self.assertEqual(result["blockers"], ["cache blocker"])
        self.assertEqual(result["deployment_state"], "stopped")
        self.assertIs(result["read_only"], True)
        self.assertIs(result["activation_authorized"], False)
        self.assertIs(result["runtime_validated"], False)
        self.assertIs(result["independent_attestation"], False)
        self.assertEqual(result["candidates"][0]["image_review"],
                         "local-identity-and-config-verified")
        self.assertIs(result["candidates"][0]["activation_authorized"], False)

    @patch.object(review.package_state, "verify", side_effect=review.Error("private diagnostic"))
    def test_unverified_deployment_fails_closed(self, verify):
        result = self.report()
        self.assertTrue(result["blockers"])
        self.assertNotIn("private diagnostic", str(result))
        self.assertEqual(result["candidates"], [])

    @patch.object(review.package_state, "verify", return_value="active")
    def test_failed_candidate_report_is_sanitized(self, verify):
        result = self.report(ops=())
        self.assertTrue(result["blockers"])
        self.assertEqual(result["candidates"][0]["image_review"], "blocked")
        self.assertIs(result["candidates"][0]["activation_authorized"], False)

    @patch.object(review.package_state, "verify", return_value="stopped")
    def test_unbuilt_slots_not_candidates(self, verify):
        result = self.report(slots=({"build_record": "absent"},))
        self.assertEqual(result["candidates"], [])
        self.assertIs(result["activation_authorized"], False)


if __name__ == "__main__":
    unittest.main()
