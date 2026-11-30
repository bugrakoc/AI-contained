# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
from lifecycle import migration_storage as m


class MigrationStorageTests(unittest.TestCase):
    def test_mapping(self):
        rows = m.mapping("0 1000 1\n1 100000 65536")
        self.assertTrue(m.contains(rows, 1001))
        self.assertFalse(m.contains(rows, 65537))
        for bad in ("", "1 1000 1", "0 1000 0", "0 1000 2\n1 2000 1",
                    "0 1000 2\n2 1001 1", "0 x 1"):
            with self.assertRaises(m.Error):
                m.mapping(bad)

    def test_volume_path(self):
        info = {"Name": "test", "Driver": "local", "Options": {},
                "Mountpoint": "/store/test/_data"}
        self.assertEqual(m.volume_path("/store", "test", info), Path("/store/test/_data"))
        for patch in ({"Driver": "other"}, {"Name": "other"}, {"Options": {"device": "/tmp"}},
                      {"Mountpoint": "/elsewhere"}):
            with self.assertRaises(m.Error):
                m.volume_path("/store", "test", dict(info, **patch))

    def test_guards_exact_sets_and_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)
            (config / "systemd/user").mkdir(parents=True)
            (config / "ai-contained").mkdir()
            result = m.guard_preview(config)
            self.assertFalse(result["blockers"])
            self.assertEqual(set(result["guards"]), set(m.tx.OLD + m.tx.NEW))
            self.assertTrue(result["retained_network_excluded"])
            self.assertFalse((config / "ai-contained/m3-deployment").exists())
            (config / "systemd/user" / (m.tx.OLD[0] + ".d")).symlink_to("/missing")
            self.assertTrue(m.guard_preview(config)["blockers"])
