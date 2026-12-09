# SPDX-License-Identifier: GPL-3.0-only
import unittest
from lifecycle import runtime_checks as m


class RuntimeChecksTests(unittest.TestCase):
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
