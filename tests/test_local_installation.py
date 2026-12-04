# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from lifecycle import local_installation as l, migration_publication as pub
from lifecycle import migration_config as cfg


class LocalInstallationTests(unittest.TestCase):
    def fixture(self, root):
        for rel in sorted(pub.PATHS):
            path = root / rel
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            cfg.write_exclusive(path, ("fixture " + rel + "\n").encode())
        return pub.inspect(root)

    def test_uninstall_and_reinstall_preserve_exact_old_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = self.fixture(root)
            sentinel = root / "unrelated.txt"
            sentinel.write_text("keep")
            l.remove_sources(root, target, lambda: True)
            detached = pub.inspect(root)
            self.assertTrue(all(detached[rel] is None for rel in cfg.NEW))
            self.assertTrue(all(detached[rel] == target[rel] for rel in cfg.OLD))
            self.assertEqual(sentinel.read_text(), "keep")
            l.install_sources(root, target, lambda: True)
            self.assertEqual(pub.inspect(root), target)
            self.assertEqual(sentinel.read_text(), "keep")

    def test_refuse_unknown_bytes_and_nonstopped_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = self.fixture(root)
            with self.assertRaises(l.Error):
                l.remove_sources(root, target, lambda: False)
            self.assertEqual(pub.inspect(root), target)
            rel = sorted(cfg.NEW)[0]
            (root / rel).write_text("foreign data")
            with self.assertRaises(l.Error):
                l.remove_sources(root, target, lambda: True)
            self.assertEqual((root / rel).read_text(), "foreign data")
            with self.assertRaises(l.Error):
                l.install_sources(root, target, lambda: True)

    def test_explicit_reinstall_handles_known_partial_detach(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = self.fixture(root)
            (root / sorted(cfg.NEW)[0]).unlink()
            l.install_sources(root, target, lambda: True)
            self.assertEqual(pub.inspect(root), target)

    def test_never_accept_missing_legacy_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = self.fixture(root)
            (root / sorted(cfg.OLD)[0]).unlink()
            with self.assertRaises(l.Error):
                l.install_sources(root, target, lambda: True)
