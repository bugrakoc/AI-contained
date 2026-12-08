# SPDX-License-Identifier: GPL-3.0-only
"""Test static wheel safety without installing or executing a third-party package."""
import base64
import hashlib
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from lifecycle import adoption_preview, package_cli, package_operations as ops
from lifecycle import maintenance
from test_package_operations import evidence, observed, locked, request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("package_installer_fixture",
                                              ROOT / "execution/package-install-v1.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def separate_fixture_library_aliases(base):
    """Keep the disposable venv's purelib and platlib physically distinct.

    Some Python builds enumerate both lib and lib64 on sys.path. A venv's
    lib64 -> lib alias can make importlib.metadata discover one distribution
    twice. Change only the freshly created test venv, not the host or installer.
    """
    for alias, real in ((base / "lib64", base / "lib"),
                        (base / "lib", base / "lib64")):
        if alias.is_symlink():
            if real.is_symlink() or not real.is_dir() or alias.resolve() != real.resolve():
                raise RuntimeError("Unexpected library alias in test fixture")
            alias.unlink()
            alias.mkdir()


class WheelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wheel = Path(tmp.name) / "fixture.whl"

    def make(self, names):
        with zipfile.ZipFile(self.wheel, "w") as archive:
            for name in names:
                archive.writestr(name, b"synthetic")

    def test_fixture_library_aliases_are_distinct(self):
        base = self.wheel.parent / "base"
        real = base / "lib"
        real.mkdir(parents=True)
        alias = base / "lib64"
        alias.symlink_to("lib", target_is_directory=True)
        marker = real / "marker"
        marker.write_text("untouched")
        info = real / "fixture-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Name: fixture\nVersion: 1.0\n")
        def discovered():
            return list(importlib.metadata.distributions(path=[str(real), str(alias)]))
        self.assertEqual(len(discovered()), 2)
        separate_fixture_library_aliases(base)
        self.assertFalse(alias.is_symlink())
        self.assertTrue(alias.is_dir())
        self.assertNotEqual(alias.resolve(), real.resolve())
        self.assertEqual(marker.read_text(), "untouched")
        self.assertEqual(len(discovered()), 1)
        separate_fixture_library_aliases(base)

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

    def test_conflicting_wheel_installation_paths(self):
        other = self.wheel.with_name("other.whl")
        self.make(["shared/module.py"])
        with zipfile.ZipFile(other, "w") as archive:
            archive.writestr("shared/module.py", b"conflict")
        with self.assertRaises(RuntimeError):
            installer.inspect_wheels([self.wheel, other])
        with zipfile.ZipFile(other, "w") as archive:
            archive.writestr("shared/other.py", b"separate")
        installer.inspect_wheels([self.wheel, other])
        with zipfile.ZipFile(other, "w") as archive:
            archive.writestr("shared", b"not a directory")
        with self.assertRaises(RuntimeError):
            installer.inspect_wheels([self.wheel, other])

    def test_expansion_bound(self):
        self.make(["module.py"])
        with patch.object(installer, "MAX_EXPANDED", 1), self.assertRaises(RuntimeError):
            installer.inspect_wheels([self.wheel])

    def test_member_bound(self):
        self.make(["module.py", "other.py"])
        with patch.object(installer, "MAX_MEMBERS", 1), self.assertRaises(RuntimeError):
            installer.inspect_wheels([self.wheel])


@unittest.skipUnless(importlib.util.find_spec("pip") and importlib.util.find_spec("packaging"),
                     "Offline installer fixture requires existing pip and packaging")
class OfflineInstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wheels = self.root / "wheels"
        self.wheels.mkdir()
        self.target = self.root / "venv"
        self.lock = self.root / "requirements.lock"
        self.project = "ai_contained_synthetic_fixture_m34"
        self.version = "1.0"

    def wheel(self, requires=""):
        dist = self.project + "-" + self.version + ".dist-info/"
        members = {
            self.project + "/__init__.py": b"VALUE = 42\n",
            dist + "METADATA": (
                "Metadata-Version: 2.1\nName: " + self.project.replace("_", "-")
                + "\nVersion: " + self.version + "\n" + requires + "\n").encode(),
            dist + "WHEEL": b"Wheel-Version: 1.0\nGenerator: synthetic-fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
        record = ""
        for name, data in members.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            record += name + ",sha256=" + digest + "," + str(len(data)) + "\n"
        members[dist + "RECORD"] = (record + dist + "RECORD,,\n").encode()
        path = self.wheels / (self.project + "-" + self.version + "-py3-none-any.whl")
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        self.lock.write_text(self.project.replace("_", "-") + "==" + self.version
                             + " --hash=sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() + "\n")

    def install(self):
        # The CI host may have duplicate system/user distribution metadata.
        # Use an isolated test baseline with copies of its existing trusted
        # pip and packaging modules, never resolve or acquire dependencies.
        base = self.root / "base"
        subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", str(base)],
                       check=True, capture_output=True, timeout=30)
        separate_fixture_library_aliases(base)
        python = str(base / "bin/python")
        site = Path(subprocess.check_output(
            [python, "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
            text=True, timeout=30).strip())
        site.mkdir(parents=True, exist_ok=True)
        for name in ("pip", "packaging"):
            module = importlib.util.find_spec(name)
            shutil.copytree(Path(module.origin).parent, site / name)
            dist = importlib.metadata.distribution(name)
            metadata = dist.read_text("METADATA") or dist.read_text("PKG-INFO")
            self.assertIsNotNone(metadata)
            info = site / (name + "-" + dist.version + ".dist-info")
            info.mkdir()
            (info / "METADATA").write_text(metadata)
        script = (
            "import importlib.util, pathlib, sys\n"
            "spec=importlib.util.spec_from_file_location('fixture',sys.argv[1])\n"
            "m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "m.TARGET,m.LOCK,m.WHEELS=map(pathlib.Path,sys.argv[2:])\n"
            "try: m.main()\n"
            "except RuntimeError as e:\n"
            " if str(e)=='Duplicate installed Python distribution':\n"
            "  import importlib.metadata as md\n"
            "  print([(d.metadata['Name'],str(d.locate_file(''))) for d in md.distributions()],file=sys.stderr)\n"
            " raise\n"
        )
        return subprocess.run([python, "-I", "-c", script,
                               str(ROOT / "execution/package-install-v1.py"),
                               str(self.target), str(self.lock), str(self.wheels)],
                              text=True, capture_output=True, timeout=120)

    def test_real_offline_install_and_explicit_import(self):
        self.wheel()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        output = subprocess.check_output([str(self.target / "bin/python"), "-I", "-c",
                                           "import " + self.project + " as m; print(m.VALUE)"],
                                          text=True, timeout=30)
        self.assertEqual(output.strip(), "42")
        self.assertEqual((self.target / "requirements.lock").read_bytes(), self.lock.read_bytes())

    def test_missing_dependency_rejected(self):
        self.wheel("Requires-Dist: ai-contained-nonexistent-fixture-m34>=1\n")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unresolved or unsupported Python dependency", result.stderr)


class CLITests(unittest.TestCase):
    def setUp(self):
        # Never discover a real user's installation or package cache in a mocked CLI test.
        xdg = tempfile.TemporaryDirectory()
        self.addCleanup(xdg.cleanup)
        root = Path(xdg.name)
        env = patch.dict("os.environ", {
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_CACHE_HOME": str(root / "cache"),
        })
        env.start()
        self.addCleanup(env.stop)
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
        with patch.object(maintenance, "package_context", return_value=(observed(), evidence(),
                      evidence()["components"]["execution"]["image_id"])), \
             patch.object(package_cli.migration_status, "report", return_value=observed()):
            with self.assertRaises(ops.Error):
                package_cli.run("plan", self.path, self.root, host_check=Mock(),
                                query=Mock(), podman=Mock(return_value="a" * 64),
                                exists=Mock(), interactive=False, ask=Mock(), show=Mock())

    def test_running_reviewed_image_allows_readonly_plan(self):
        self.path.write_text(json.dumps(locked()))
        image = adoption_preview.REVIEWED["execution"][0]
        show = Mock()
        with patch.object(maintenance, "package_context", return_value=(observed(), evidence(),
                      evidence()["components"]["execution"]["image_id"])), \
             patch.object(package_cli.migration_status, "report", return_value=observed()):
            result = package_cli.run("plan", self.path, self.root, host_check=Mock(),
                                    query=Mock(), podman=Mock(return_value=image),
                                    exists=Mock(), interactive=False, ask=Mock(), show=show)
        self.assertEqual(result, 0)
        self.assertFalse(show.call_args.args[0]["activation_authorized"])


if __name__ == "__main__":
    unittest.main()
