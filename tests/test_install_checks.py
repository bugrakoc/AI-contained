# SPDX-License-Identifier: GPL-3.0-only
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from lifecycle import install_checks as m


class InstallChecksTests(unittest.TestCase):
    def test_route_overlap(self):
        self.assertEqual(m.route_conflicts('[{"dst":"default"},{"dst":"192.168.0.0/24"}]'), 0)
        self.assertEqual(m.route_conflicts('[{"dst":"10.203.0.0/16"},{"dst":"10.203.71.3"}]'), 2)
        with self.assertRaises(m.CheckError):
            m.route_conflicts('[{}]')

    def test_podman_subnet_overlap(self):
        self.assertEqual(m.podman_conflicts('[{"subnet":"10.203.71.0/29"}]'), 1)
        self.assertEqual(m.podman_conflicts('[{"Subnet":"10.88.0.0/16"}]'), 0)
        with self.assertRaises(m.CheckError):
            m.podman_conflicts('[{"subnet":"invalid"}]')

    def test_evidence_is_not_provenance(self):
        images = {c: {"id": i} for c, i in m.LEGACY_IDS.items()}
        evidence = m.image_evidence(images)
        self.assertTrue(evidence["all_match"])
        self.assertFalse(evidence["provenance_verified"])
        images["inference"]["id"] = "a"*64
        self.assertFalse(m.image_evidence(images)["all_match"])

    def test_cpu_no_nvidia_queries(self):
        def fail(*args):
            self.fail("CPU must not query NVIDIA")
        data, blockers = m.hardware(fail, "cpu")
        self.assertTrue(data["host_checks_passed"])
        self.assertEqual(blockers, [])

    def test_nvidia_requires_broad_permission_off(self):
        answers = {("nvidia-ctk","cdi","list"): "nvidia.com/gpu=all",
                   ("nvidia-smi","-L"): "GPU 0: synthetic",
                   ("getsebool","container_use_xserver_devices"): "container_use_xserver_devices --> on",
                   ("getsebool","container_use_devices"): "container_use_devices --> off"}
        data, errors = m.hardware(lambda *a: answers[a], "nvidia")
        self.assertTrue(data["host_checks_passed"])
        self.assertFalse(errors)
        answers[("getsebool","container_use_devices")] = "container_use_devices --> on"
        self.assertTrue(m.hardware(lambda *a: answers[a], "nvidia")[1])

    def test_collision_report_and_query_failure(self):
        def query(*args):
            if args[0] == "ss":
                return "occupied"
            if args[0] == "ip":
                raise RuntimeError("private error")
            if args[0] == "systemctl":
                return "not-found"
            self.fail(args)
        def podman(*args):
            if args[:2] == ("network", "ls"):
                return "legacy"
            return '[{"subnet":"10.203.71.0/29"}]'
        with TemporaryDirectory() as d, patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}):
            report, blockers = m.checks(query, podman, "cpu", {}, Path(d), {},
                                       generate=lambda files: {"passed": True})
        self.assertTrue(report["port"]["occupied"])
        self.assertEqual(report["podman_networks"]["overlapping_subnets"], 1)
        self.assertEqual(len(blockers), 3)
        self.assertNotIn("private error", str(report))
