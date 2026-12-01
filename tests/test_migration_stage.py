# SPDX-License-Identifier: GPL-3.0-only
import tempfile
from pathlib import Path
import unittest
from lifecycle import migration_stage as m


class StagingTests(unittest.TestCase):
    def files(self):
        return {rel: {"content": "fixture\n", "sha256": m.preview.digest(b"fixture\n"),
                      "mode": "0700" if rel.endswith(".sh") else "0600"}
                for rel in m.cfg.NEW}

    def test_exact_configuration_inventory(self):
        files = self.files()
        self.assertEqual(set(m.validate_files(files)), m.cfg.NEW)
        files["unrelated.service"] = files[next(iter(files))]
        with self.assertRaises(m.Error):
            m.validate_files(files)

    def test_modified_content_or_mode_refused(self):
        for key, value in (("content", "other"), ("mode", "0777")):
            files = self.files()
            files[next(iter(files))][key] = value
            with self.assertRaises(m.Error):
                m.validate_files(files)

    def test_exclusive_file_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "helper"
            m.atomic_install(path, b"fixture", 0o700)
            self.assertEqual(m.cfg.read_file(path), (b"fixture", 0o700))
            with self.assertRaises(FileExistsError):
                m.atomic_install(path, b"other", 0o600)
            self.assertEqual(m.cfg.read_file(path), (b"fixture", 0o700))
            self.assertEqual({p.name for p in path.parent.iterdir()}, {"helper"})

    def test_existing_symlink_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "link"
            path.symlink_to("missing")
            with self.assertRaises(FileExistsError):
                m.atomic_install(path, b"fixture", 0o600)
            self.assertEqual(str(path.readlink()), "missing")

    def test_approval_mismatch_never_locks(self):
        stage = {"operation": "stage-fenced-configuration", "activation_authorized": False}
        stage["plan_sha256"] = m.tx.digest_record(stage)
        with self.assertRaises(m.Error):
            m.execute(None, None, stage, "STAGE", self.fail, self.fail, self.fail,
                      self.fail, self.fail, lock=self.fail)

    def test_reversal_approval_mismatch_never_locks(self):
        plan = {"operation": "reverse-fenced-staging"}
        plan["plan_sha256"] = m.tx.digest_record(plan)
        with self.assertRaises(m.Error):
            m.reverse(None, None, plan, "REVERSE-STAGE", self.fail, self.fail,
                      self.fail, self.fail, lock=self.fail)

    def test_generated_normalization_preserves_directives_and_arguments(self):
        self.assertEqual(m.normalized("# comment\n\n[Service]\nExecStart=/usr/bin/podman run --pull=never\n"),
                         "[Service]\nExecStart=/usr/bin/podman run --pull=never")
        self.assertNotEqual(m.normalized("ExecStart=podman run --pull=never"),
                            m.normalized("ExecStart=podman run --pull=always"))

    def test_unexpected_reverse_dependency_refused(self):
        def query(*args):
            return "default.target" if args[3] == "WantedBy" else ""
        with self.assertRaises(m.Error):
            m.verify_dependencies("ai-contained.target", query)

    def test_cross_role_dependency_refused(self):
        def query(*args):
            return m.tx.OLD[0] if args[3] == "Wants" else ""
        with self.assertRaises(m.Error):
            m.verify_dependencies("ai-contained.target", query)

    def review_fixture(self):
        review = {"mode": "nvidia", "blockers": [],
                  "hardware": {"mode": "nvidia", "cdi_all": True,
                               "host_gpu_detected": True, "broad_devices_permission_off": True,
                               "temporary_xserver_permission_on": True, "host_checks_passed": True},
                  "configuration": {"fixture": "unchanged"}}
        review["plan_sha256"] = m.tx.digest_record(review)
        return review

    def expired_review(self):
        review = self.review_fixture()
        expected = review["plan_sha256"]
        review["hardware"].update(temporary_xserver_permission_on=False, host_checks_passed=False)
        review["blockers"] = ["NVIDIA host prerequisites not satisfied"]
        review["plan_sha256"] = m.tx.digest_record(review)
        return review, expected

    def test_original_review_accepted(self):
        review = self.review_fixture()
        self.assertEqual(m.review_for_staging(review, review["plan_sha256"]), [])

    def test_expired_permission_only_deferred(self):
        review, expected = self.expired_review()
        before = m.tx.digest_record(review)
        self.assertTrue(m.review_for_staging(review, expected))
        self.assertEqual(m.tx.digest_record(review), before)
        self.assertFalse(review["hardware"]["temporary_xserver_permission_on"])
        self.assertTrue(review["blockers"])

    def test_other_drift_not_deferred(self):
        for field in ("cdi_all", "host_gpu_detected", "broad_devices_permission_off"):
            review, expected = self.expired_review()
            review["hardware"][field] = False
            review["plan_sha256"] = m.tx.digest_record(review)
            with self.assertRaises(m.Error):
                m.review_for_staging(review, expected)
        review, expected = self.expired_review()
        review["configuration"]["fixture"] = "changed"
        review["plan_sha256"] = m.tx.digest_record(review)
        with self.assertRaises(m.Error):
            m.review_for_staging(review, expected)

    def test_additional_blocker_or_bad_digest_refused(self):
        review, expected = self.expired_review()
        review["blockers"].append("Other blocker")
        review["plan_sha256"] = m.tx.digest_record(review)
        with self.assertRaises(m.Error):
            m.review_for_staging(review, expected)
        review, expected = self.expired_review()
        review["plan_sha256"] = "a"*64
        with self.assertRaises(m.Error):
            m.review_for_staging(review, expected)
