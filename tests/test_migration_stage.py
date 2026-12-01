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
