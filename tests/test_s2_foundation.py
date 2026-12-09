# SPDX-License-Identifier: GPL-3.0-only
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lifecycle import config as c
from lifecycle.host import Host, HostError, replace_owned, remove_owned, write_new

IMAGES = dict(inference="a"*64, webui="b"*64, execution="c"*64)


class ManifestTests(unittest.TestCase):
    def base(self, profile="local"):
        return c.fresh(profile, "cpu",
                       {k: IMAGES[k] for k in c.PROFILES[profile]}, "d"*32)

    def test_upgrade_preserves_s1_rendering_and_identity(self):
        for profile in c.PROFILES:
            with self.subTest(profile=profile):
                before = self.base(profile)
                original = copy.deepcopy(before)
                after = c.upgrade(before)
                self.assertEqual(before, original)
                self.assertEqual(after["schema"], 2)
                self.assertEqual(after["state"], "installed")
                self.assertEqual(after["identity"], before["identity"])
                self.assertEqual(after["volumes"], before["volumes"])
                self.assertEqual(after["previous"], dict.fromkeys(before["images"]))
                self.assertIsNone(after["retained_workspace"])
                self.assertEqual(c.render(before, "/fixture/config"), c.render(after, "/fixture/config"))
                self.assertEqual(c.secret_names(before), c.secret_names(after))
                self.assertEqual(c.upgrade(after), after)
                after["volumes"]["ui"] = "ai-contained-other-ui"
                self.assertEqual(before, original)

    def test_invalid_previous_selection(self):
        value = c.upgrade(self.base())
        for previous in ({}, dict(value["previous"], execution="latest"),
                         dict(value["previous"], execution=IMAGES["webui"]),
                         dict(value["previous"], execution=True),
                         dict(value["previous"], execution="e"*64, webui="e"*64)):
            with self.subTest(previous=previous), self.assertRaises(c.ConfigError):
                c.validate(dict(value, previous=previous))
        value["previous"]["execution"] = "e"*64
        self.assertEqual(c.validate(value), value)

    def test_dormant_workspace_not_rendered_or_mounted(self):
        value = c.upgrade(self.base("core"))
        value["retained_workspace"] = "ai-contained-retained-workspace"
        self.assertEqual(c.validate(value), value)
        self.assertNotIn("workspace", "\n".join(c.render(value, "/fixture/config").values()))
        self.assertNotIn("ai-contained-execution-key", c.secret_names(value))
        for name in ("foreign", value["volumes"]["ui"], "/tmp/path", True):
            with self.subTest(name=name), self.assertRaises(c.ConfigError):
                c.validate(dict(value, retained_workspace=name))
        with self.assertRaises(c.ConfigError):
            c.validate(dict(c.upgrade(self.base()), retained_workspace="ai-contained-other"))

    def test_schema_and_state_strict(self):
        value = c.upgrade(self.base())
        for changes in ({"schema": 3}, {"schema": True}, {"state": "partial"},
                        {"state": None}, {"journal": {}}, {"previous": None}):
            with self.subTest(changes=changes), self.assertRaises(c.ConfigError):
                c.validate(dict(value, **changes))
        detached = dict(value, state="detached")
        self.assertEqual(c.validate(detached), detached)
        with self.assertRaisesRegex(HostError, "detached"):
            Host(config_root="/fixture/config").verify_sources(detached)


class PrivateFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "managed"
        write_new(self.path, b"before")

    def test_replace_then_remove(self):
        replace_owned(self.path, b"before", b"after")
        self.assertEqual(self.path.read_bytes(), b"after")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        remove_owned(self.path, b"after")
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_wrong_bytes_and_mode_refused(self):
        with self.assertRaises(HostError):
            replace_owned(self.path, b"wrong", b"after")
        with self.assertRaises(HostError):
            remove_owned(self.path, b"wrong")
        self.path.chmod(0o400)
        with self.assertRaises(HostError):
            replace_owned(self.path, b"before", b"after")
        with self.assertRaises(HostError):
            remove_owned(self.path, b"before")
        self.assertEqual(self.path.read_bytes(), b"before")

    def test_symlink_refused(self):
        self.path.unlink()
        other = self.root / "other"
        write_new(other, b"before")
        self.path.symlink_to(other)
        with self.assertRaises(HostError):
            replace_owned(self.path, b"before", b"after")
        with self.assertRaises(HostError):
            remove_owned(self.path, b"before")
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(other.read_bytes(), b"before")

    def test_replace_failure_retains_original(self):
        with patch("lifecycle.host.os.replace", side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                replace_owned(self.path, b"before", b"after")
        self.assertEqual(self.path.read_bytes(), b"before")
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_helper_mode_preserved(self):
        self.path.chmod(0o700)
        replace_owned(self.path, b"before", b"after", mode=0o700)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o700)
        remove_owned(self.path, b"after", mode=0o700)


if __name__ == "__main__":
    unittest.main()
