# SPDX-License-Identifier: GPL-3.0-only
import hashlib
from pathlib import Path
import tempfile
import unittest

from lifecycle import package_apt as apt

DATA = b"synthetic archive, not a Debian package"


def review(name="tree", version="2.2.1-1", digest=None):
    return {"schema": 1,
            "request": {"schema": 1, "ecosystem": "apt",
                        "packages": [{"name": name, "version": version}]},
            "lock": [{"name": name, "version": version,
                      "sha256": digest or hashlib.sha256(DATA).hexdigest()}]}


class AptFoundationTests(unittest.TestCase):
    def test_exact_lock_and_epoch(self):
        self.assertEqual(apt.lock_bytes(apt.exact_rows(review())),
                         b"tree=2.2.1-1\n")
        self.assertEqual(apt.lock_bytes(apt.exact_rows(review(version="1:2.0~rc1-2"))),
                         b"tree=1:2.0~rc1-2\n")

    def test_selection_syntax_rejected(self):
        for name, version in (("tree+", "1"), ("tree-", "1"),
                              ("tree:amd64", "1"), ("tree", "1+"),
                              ("tree", "1-"), ("tree", "1:2:3"),
                              ("tree", "1;id"), ("--tree", "1")):
            with self.subTest(name=name, version=version), self.assertRaises(apt.Error):
                apt.exact_rows(review(name, version))

    def test_only_exact_additions(self):
        rows = apt.exact_rows(review())
        before = {"base": "1"}
        apt.verify_changes(before, {"base": "1", "tree": "2.2.1-1"}, rows)
        for after in ({"tree": "2.2.1-1"},
                      {"base": "2", "tree": "2.2.1-1"},
                      {"base": "1", "tree": "2"},
                      {"base": "1", "tree": "2.2.1-1", "other": "1"}):
            with self.subTest(after=after), self.assertRaises(apt.Error):
                apt.verify_changes(before, after, rows)
        with self.assertRaises(apt.Error):
            apt.verify_changes({"tree": "1"}, {"tree": "2.2.1-1"}, rows)

    def test_archive_exact_inventory_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "tree_2.2.1-1_amd64.deb"
            archive.write_bytes(DATA)
            rows = apt.exact_rows(review())
            self.assertEqual(apt.verify_archives(root, rows)["archive_bytes"], len(DATA))
            other = root / "other.deb"
            other.write_bytes(DATA)
            with self.assertRaises(apt.Error):
                apt.verify_archives(root, rows)
            other.unlink()
            archive.write_bytes(b"tampered")
            with self.assertRaises(apt.Error):
                apt.verify_archives(root, rows)
            archive.unlink()
            with self.assertRaises(apt.Error):
                apt.verify_archives(root, rows)

    def test_archive_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tree.deb").symlink_to("/etc/passwd")
            with self.assertRaises((OSError, apt.Error)):
                apt.verify_archives(root, apt.exact_rows(review()))
