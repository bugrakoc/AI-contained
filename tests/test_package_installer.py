# SPDX-License-Identifier: GPL-3.0-only
"""Test static wheel safety without installing or executing a third-party package."""
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from lifecycle import adoption_preview, package_cli, package_operations as ops
from test_package_operations import evidence, observed, locked, request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("package_installer_fixture",
                                              ROOT / "execution/package-install-v1.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class WheelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wheel = Path(tmp.name) / "fixture.whl"

    def make(self, names):
        with zipfile.ZipFile(self.wheel, "w") as archive:
            for name in names:
                archive.writestr(name, b"synthetic")

    def test_ordinary_module_layout(self):
        self.make(["example/__init__.py", "example-1.0.dist-info/METADATA",
                   "example-1.0.dist-info/WHEEL"])
        installer.inspect_wheels([self.wheel])

    def test_unsafe_wheel_members(self):
        for name in ("../outside", "/absolute", "a/../../outside", "a\\b",
                     "a//b", "a/./b", "C:bad", "startup.pth", "A.PTH",
                     "x.data/scripts/python", "sitecustomize.py",
                     "usercustomize/__init__.py"):
            self.make([name])
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                installer.inspect_wheels([self.wheel])

    def test_symlink(self):
        item = zipfile.ZipInfo("symlink")
        item.create_system = 3
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.make([item])
        with self.assertRaises(RuntimeError):
            installer.inspect_wheels([self.wheel])

    def test_expansion_bound(self):
        self.make(["module.py"])
        with patch.object(installer, "MAX_EXPANDED", 1), self.assertRaises(RuntimeError):
            installer.inspect_wheels([self.wheel])

    def test_member_bound(self):
        self.make(["module.py", "other.py"])
        with patch.object(installer, "MAX_MEMBERS", 1), self.assertRaises(RuntimeError):
            installer.inspect_wheels([self.wheel])


class CLITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "review.json"

    def test_request_command_no_host_queries(self):
        self.path.write_text(json.dumps(request()))
        result = subprocess.run([sys.executable, str(ROOT / "ai-contained"),
                                 "packages", "request", str(self.path)],
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["acquisition_authorized"])

    def test_running_image_drift_blocks_plan(self):
        self.path.write_text(json.dumps(locked()))
        with patch.object(package_cli.build_evidence, "check", return_value=evidence()), \
             patch.object(package_cli.migration_status, "report", return_value=observed()):
            with self.assertRaises(ops.Error):
                package_cli.run("plan", self.path, self.root, host_check=Mock(),
                                query=Mock(), podman=Mock(return_value="a" * 64),
                                exists=Mock(), interactive=False, ask=Mock(), show=Mock())

    def test_running_reviewed_image_allows_readonly_plan(self):
        self.path.write_text(json.dumps(locked()))
        image = adoption_preview.REVIEWED["execution"][0]
        show = Mock()
        with patch.object(package_cli.build_evidence, "check", return_value=evidence()), \
             patch.object(package_cli.migration_status, "report", return_value=observed()):
            result = package_cli.run("plan", self.path, self.root, host_check=Mock(),
                                    query=Mock(), podman=Mock(return_value=image),
                                    exists=Mock(), interactive=False, ask=Mock(), show=show)
        self.assertEqual(result, 0)
        self.assertFalse(show.call_args.args[0]["activation_authorized"])


if __name__ == "__main__":
    unittest.main()
