# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import unittest
from lifecycle import adoption_checks as m


class AdoptionChecksTests(unittest.TestCase):
    def test_consumers(self):
        self.assertTrue(m.consumers("one\ntwo", ["two", "one"])["expected_only"])
        self.assertFalse(m.consumers("one\nforeign", ["one"])["expected_only"])
        self.assertFalse(m.consumers("", ["one"])["expected_only"])

    def test_property_parse(self):
        raw = "\n".join(k + "=" for k in m.PROPERTIES)
        self.assertEqual(set(m.parse_properties(raw)), set(m.PROPERTIES))
        for bad in (raw + "\nLoadState=loaded", raw + "\nOther=abc", "LoadState=loaded"):
            with self.assertRaises(m.core_build.BuildError):
                m.parse_properties(bad)

    def test_unit_summary_redacts_unknown(self):
        p = dict.fromkeys(m.PROPERTIES, "")
        p.update(SourcePath="/home/test/config", LoadState="loaded", ActiveState="active",
                 DropInPaths="/private/path", WantedBy="default.target private.service ai-contained-m2.target")
        data = m.unit_summary(p, Path("/home/test/config"))
        self.assertTrue(data["source_matches"])
        self.assertEqual(data["dropin_count"], 1)
        self.assertEqual(data["dependencies"]["WantedBy"]["other_count"], 2)
        self.assertTrue(data["dependencies"]["WantedBy"]["default_target"])
        self.assertNotIn("private", str(data))

    def test_fragment_path_for_native(self):
        p = dict.fromkeys(m.PROPERTIES, "")
        p["FragmentPath"] = "/home/test/native"
        self.assertTrue(m.unit_summary(p, Path("/home/test/native"))["source_matches"])
        self.assertFalse(m.unit_summary(p, Path("/other"))["source_matches"])
