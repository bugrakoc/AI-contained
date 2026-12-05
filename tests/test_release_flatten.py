# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("release_flatten",
    Path(__file__).resolve().parents[1]/"scripts"/"release-ci-flatten.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class FlattenTests(unittest.TestCase):
    def test_config_comparison(self):
        a = {"config":{"Env":["A=B"],"Labels":{"a":"b"}}, "rootfs":{"diff_ids":["x"]}}
        b = dict(a, rootfs={"diff_ids":["y"]}, created="later", history=[])
        self.assertEqual(module.comparable_config(a), module.comparable_config(b))
        b["config"] = {"Env":["A=C"],"Labels":{"a":"b"}}
        self.assertNotEqual(module.comparable_config(a), module.comparable_config(b))

    def test_inventory_detects_bytes_mode_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root/"file"
            f.write_bytes(b"one")
            os.link(f, root/"link")
            (root/"symlink").symlink_to("file")
            before = module.inventory(root)
            self.assertEqual(before, module.inventory(root))
            f.chmod(0o700)
            self.assertNotEqual(before, module.inventory(root))
            f.chmod(0o644)
            before = module.inventory(root)
            f.write_bytes(b"two")
            self.assertNotEqual(before, module.inventory(root))
            before = module.inventory(root)
            (root/"link").unlink()
            (root/"link").write_bytes(b"two")
            self.assertNotEqual(before, module.inventory(root))

    def test_symlink_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"link").symlink_to("/nonexistent")
            self.assertEqual(module.inventory(root)["entries"], 2)
