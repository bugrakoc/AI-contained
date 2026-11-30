# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
from lifecycle import backup_preview as m


class BackupPreviewTests(unittest.TestCase):
    def test_all_writable_mounts(self):
        self.assertEqual(set(m.WRITABLE), {"ollama-state", "ui", "cache", "workspace"})

    def test_size_parser(self):
        self.assertEqual(m.parse_du("123\t/cache", "/cache"), 123)
        for bad in ("123 /cache", "123\t/other", "-1\t/cache", "1\t/cache\n2\t/private"):
            with self.assertRaises(m.core_build.BuildError):
                m.parse_du(bad, "/cache")

    def test_capacity(self):
        data = {"a": {"apparent_bytes": 100, "allocated_bytes": 200},
                "b": {"apparent_bytes": 300, "allocated_bytes": 100}}
        self.assertEqual(m.capacity(data, 100)["estimated_required_bytes"], m.GIB + 1000)
        self.assertFalse(m.capacity(data, m.GIB + 999)["estimate_fits"])
        self.assertTrue(m.capacity(data, m.GIB + 1000)["estimate_fits"])

    def test_measure_never_reads_file_contents(self):
        calls = []
        def podman(*args):
            calls.append(args)
            return "123\t" + args[-1]
        data = m.measure(podman)
        self.assertEqual(set(data), set(m.WRITABLE))
        self.assertEqual(len(calls), 8)
        self.assertTrue(all(c[0] == "exec" and c[2] == "du" for c in calls))
        self.assertTrue(all("--one-file-system" in c and "--count-links" in c for c in calls))

    def test_linked_destination_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "link").symlink_to(root)
            with self.assertRaises(m.core_build.BuildError):
                m.destination(root / "link" / "backup")

    def test_blocked_preflight_does_not_measure(self):
        result = m.proposal({"plan_sha256": "a"}, {"preview_sha256": "a", "blockers": ["unsafe"]},
                            self.fail, Path("/unused"))
        self.assertEqual(result["blockers"], ["unsafe"])
        self.assertFalse(result["apply_allowed"])
