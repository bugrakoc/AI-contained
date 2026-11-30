# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the exact embedded Quadlet transition code without Podman/systemd."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/execution-revision-manage.sh"
CODE = SCRIPT.read_text().split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
OI, OW, NI, NW = (c * 64 for c in "abcd")
NAMES = ("ai-contained-m1-inference.container", "ai-contained-m2-webui.container")


class RevisionQuadletTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.qdir = self.root / "quadlets"
        self.qdir.mkdir()
        self.backup = self.root / "backup"
        self.original = (
            f"[Container]\nContainerName=ai-contained-m1-inference\nImage={OI}\n"
            "AddDevice=nvidia.com/gpu=all\n"
            "PodmanArgs=--no-hosts --memory=24g --memory-swap=28g\n",
            f"[Container]\nContainerName=ai-contained-m2-webui\nImage={OW}\n"
            "PodmanArgs=--no-hosts --memory=2g --memory-swap=2g\n",
        )
        for name, data in zip(NAMES, self.original):
            (self.qdir / name).write_text(data)
            (self.qdir / name).chmod(0o600)

    def phase(self, phase, ok=True):
        result = subprocess.run(
            [sys.executable, "-", phase, str(self.qdir), str(self.backup), OI, OW, NI, NW],
            input=CODE, text=True, capture_output=True, umask=0o077,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result

    def contents(self, directory):
        return tuple((directory / name).read_text() for name in NAMES)

    def test_roundtrip_reuses_backup_without_overwrite(self):
        self.phase("preflight")
        self.phase("backup")
        before = tuple((self.backup / n).stat().st_mtime_ns for n in NAMES)
        self.phase("activate-write")
        revised = self.contents(self.qdir)
        self.assertIn("Image=" + NI, revised[0])
        self.assertIn("Environment=AI_CONTAINED_INFERENCE_MODE=nvidia", revised[0])
        self.assertIn("Image=" + NW, revised[1])
        self.phase("rollback-check")
        self.phase("rollback-write")
        self.assertEqual(self.contents(self.qdir), self.original)
        self.phase("preflight")
        self.phase("backup")
        self.phase("activate-write")
        self.assertEqual(self.contents(self.qdir), revised)
        self.assertEqual(self.contents(self.backup), self.original)
        self.assertEqual(before, tuple((self.backup / n).stat().st_mtime_ns for n in NAMES))

    def test_changed_original_refuses_reactivation(self):
        self.phase("backup")
        with (self.qdir / NAMES[1]).open("a") as f:
            f.write("# changed\n")
        self.phase("preflight", False)
        self.phase("backup", False)
        self.assertEqual(self.contents(self.backup), self.original)

    def test_mixed_revision_can_rollback(self):
        self.phase("backup")
        self.phase("activate-write")
        (self.qdir / NAMES[1]).write_text(self.original[1])
        self.phase("rollback-check")
        self.phase("rollback-write")
        self.assertEqual(self.contents(self.qdir), self.original)

    def test_unsafe_backup_rejected(self):
        self.phase("backup")
        (self.backup / NAMES[0]).chmod(0o644)
        self.phase("preflight", False)
        self.phase("rollback-check", False)

    def test_symlink_backup_rejected(self):
        self.backup.symlink_to(self.qdir, target_is_directory=True)
        self.phase("preflight", False)
        self.phase("backup", False)
        self.assertEqual(self.contents(self.qdir), self.original)


if __name__ == "__main__":
    unittest.main()
