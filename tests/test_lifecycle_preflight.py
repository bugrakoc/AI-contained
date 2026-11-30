# SPDX-License-Identifier: GPL-3.0-only
import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

loader = importlib.machinery.SourceFileLoader("lifecycle", str(Path(__file__).resolve().parents[1] / "ai-contained"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


class LifecyclePreflightTests(unittest.TestCase):
    def test_immutable_image(self):
        data = b"[Container]\nContainerName=x\nImage=sha256:" + b"a" * 64 + b"\nPull=never\n"
        self.assertEqual(m.container_fields(data, "x"), "a" * 64)
        for bad in (data.replace(b"Pull=never", b"Pull=always"),
                    data.replace(b"sha256:" + b"a" * 64, b"latest"),
                    data + b"Image=" + b"b" * 64 + b"\n",
                    data.replace(b"ContainerName=x", b"ContainerName=y")):
            with self.assertRaises(m.PreflightError):
                m.container_fields(bad, "x")

    def test_symlink_and_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "unit"
            p.write_bytes(b"test")
            p.chmod(0o600)
            self.assertEqual(m.read_owned(p), b"test")
            p.chmod(0o666)
            with self.assertRaises(m.PreflightError):
                m.read_owned(p)
            q = p.with_name("link")
            q.symlink_to(p)
            with self.assertRaises(m.PreflightError):
                m.read_owned(q)
            p.unlink()
            self.assertTrue(m.present(q))

    def test_query_errors_not_absence(self):
        def runner(*args):
            return subprocess.CompletedProcess(args, 125, "", "private error")
        with self.assertRaises(m.PreflightError):
            m.exists(runner, "volume", "test")

    def test_fresh_collision(self):
        inv = {"units": {}, "legacy_extra_units": [], "containers": {}, "volumes": {},
               "secrets_present": {}, "network_present": False, "reserved_name_collisions": []}
        self.assertFalse(m.fresh(inv, "cpu")["blockers"])
        inv["volumes"]["old"] = True
        self.assertTrue(m.fresh(inv, "cpu")["blockers"])
        inv["volumes"].clear()
        inv["reserved_name_collisions"].append("volume:ai-contained-models")
        self.assertTrue(m.fresh(inv, "nvidia")["blockers"])

    def test_missing_legacy_blocks_adoption(self):
        inv = {"units": dict.fromkeys(m.UNIT_FILES, False),
               "volumes": {"model": False}, "secrets_present": {"key": False},
               "containers": dict.fromkeys((*m.NAMES.values(), m.M1 + "-webui",
                                             m.M1 + "-core"), False),
               "reserved_name_collisions": []}
        with tempfile.TemporaryDirectory() as directory:
            report = m.adoption(Path(directory), inv, None)
            self.assertEqual(len(report["blockers"]), len(m.UNIT_FILES) + 2)
            self.assertEqual(report["records"], {})
            # A present conflicting legacy container must still block adoption.
            inv["containers"][m.M1 + "-webui"] = True
            report = m.adoption(Path(directory), inv, None)
            self.assertIn("Conflicting legacy container: " + m.M1 + "-webui",
                          report["blockers"])
            self.assertEqual(len(report["blockers"]), len(m.UNIT_FILES) + 3)

    def test_secret_query_is_names_only_and_no_mutations(self):
        calls = []
        def runner(*args):
            calls.append(args)
            if args[2:4] == ("secret", "ls"):
                return subprocess.CompletedProcess(args, 0, m.SECRETS[0] + "\n", "")
            self.assertEqual(args[3], "exists")
            return subprocess.CompletedProcess(args, 1, "", "")
        with tempfile.TemporaryDirectory() as directory:
            inv = m.inventory(Path(directory), runner)
        self.assertTrue(inv["secrets_present"][m.SECRETS[0]])
        self.assertFalse(any(inv["volumes"].values()))
        self.assertTrue(all(x[:2] == ("podman", "--remote=false") for x in calls))


if __name__ == "__main__":
    unittest.main()
