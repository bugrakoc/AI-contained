# SPDX-License-Identifier: GPL-3.0-only
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from lifecycle import migration_archive as m


def make_tar(items):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as out:
        for name, kind, link in items:
            item = tarfile.TarInfo(name)
            item.type = kind
            item.linkname = link
            out.addfile(item)
    stream.seek(0)
    return stream


class MigrationArchiveTests(unittest.TestCase):
    def test_paths(self):
        self.assertEqual(m.member_path("./nested/data"), "nested/data")
        self.assertEqual(m.member_path("./"), ".")
        for name in ("/abs", "../escape", "a/../b", "a//b", "a/./b", "a\nb", "a\\b"):
            with self.assertRaises(m.Error):
                m.member_path(name)

    def test_members_and_hardlinks(self):
        root = (".", tarfile.DIRTYPE, "")
        file = ("./a", tarfile.REGTYPE, "")
        self.assertEqual(m.archive_members(make_tar([root, file, ("b", tarfile.LNKTYPE, "./a")]), 10), 3)

    def test_archive_traversal_and_link_parent(self):
        root = (".", tarfile.DIRTYPE, "")
        for items in (
                [root, ("../escape", tarfile.REGTYPE, "")],
                [root, ("link", tarfile.SYMTYPE, "/tmp")],
                [root, ("link", tarfile.SYMTYPE, "../elsewhere")],
                [root, ("link", tarfile.SYMTYPE, "dir"), ("link/file", tarfile.REGTYPE, "")],
                [root, ("link", tarfile.LNKTYPE, "missing")],
                [root, ("fifo", tarfile.FIFOTYPE, "")],
                [root, ("a", tarfile.REGTYPE, ""), ("./a", tarfile.REGTYPE, "")]):
            with self.assertRaises(m.Error):
                m.archive_members(make_tar(items), 10)

    def test_special_source_and_external_hardlink(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "volume"
            root.mkdir()
            os.mkfifo(root / "fifo")
            with self.assertRaises(m.Error):
                m.inventory(root)
            (root / "fifo").unlink()
            (root / "file").write_bytes(b"fixture")
            os.link(root / "file", Path(tmp) / "external")
            with self.assertRaises(m.Error):
                m.inventory(root)

    def test_roundtrip_tamper_and_nonempty(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source, target, store = (base / n for n in ("source", "target", "store"))
            for p in (source, target, store):
                p.mkdir(mode=0o700)
            (source / "data").write_bytes(b"\x00\xff")
            (source / "link").symlink_to("data")
            archive = store / "backup.tar"
            receipt = m.create(source, archive)
            with self.assertRaises(FileExistsError):
                m.create(source, archive)
            (target / "keep").touch()
            with self.assertRaises(m.Error):
                m.restore_empty(target, archive, receipt)
            (target / "keep").unlink()
            with archive.open("ab") as f:
                f.write(b"x")
            with self.assertRaises(m.Error):
                m.restore_empty(target, archive, receipt)
            self.assertFalse(any(target.iterdir()))
            with archive.open("r+b") as f:
                f.truncate(receipt["archive_bytes"])
            m.restore_empty(target, archive, receipt)
            self.assertEqual(m.inventory(source), m.inventory(target))

    def test_linked_archive_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "link"
            p.symlink_to("/dev/null")
            with self.assertRaises(OSError):
                m.verified_stream(p)
