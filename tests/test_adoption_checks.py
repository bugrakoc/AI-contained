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

    def test_timeout_policy_exact_semantics(self):
        self.assertTrue(m.timeout_policy(b"# comment\n[Service]\nTimeoutStopFailureMode=abort\n"))
        for data in (b"[Service]\nTimeoutStopFailureMode=kill\n",
                     b"[Service]\nTimeoutStopFailureMode=abort\nExecStop=/bin/true\n",
                     b"[Unit]\nTimeoutStopFailureMode=abort\n", b"\xff"):
            self.assertFalse(m.timeout_policy(data))

    def test_unknown_dropin_remains_blocked(self):
        result = m.dropin_summary("/home/test/.config/systemd/user/service.d/override.conf")
        self.assertEqual(result, [{"kind": "unreviewed", "reviewed_policy_matches": False}])

    def test_none_network_empty_and_placeholder(self):
        for shape in ({}, None, {"none": {"IPAddress": "", "Gateway": "", "IPPrefixLen": 0}}):
            self.assertTrue(m.execution_network("none", shape, ["lo"])["passed"])

    def test_none_network_rejects_other_modes_and_interfaces(self):
        for mode, shape, interfaces in (
                ("host", {}, ["lo"]), ("none", {}, ["eth0", "lo"]),
                ("none", {"foreign": {}}, ["lo"]), ("none", {"none": {"IPAddress": "10.0.0.1"}}, ["lo"]),
                ("none", {"none": None}, ["lo"]), ("none", [], ["lo"])):
            self.assertFalse(m.execution_network(mode, shape, interfaces)["passed"])
