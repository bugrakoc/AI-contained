# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import unittest
from unittest.mock import patch
from lifecycle import core_build as m


class CoreBuildTests(unittest.TestCase):
    def inspect(self, ref):
        for c, pin in m.PINS.items():
            image = ("a" if c == "inference" else "b") * 64
            if ref in (pin, image):
                return {"id": image, "os": "linux", "arch": "amd64", "repo_digests": [pin]}
        raise AssertionError(ref)

    def test_plan_pins_and_composed_recipe(self):
        plan, ctx = m.prepare("webui", self.inspect)
        self.assertEqual(plan, m.prepare("webui", self.inspect)[0])
        self.assertEqual(plan["pull"], "never")
        self.assertEqual(plan["network"], "none")
        self.assertFalse(plan["deploy"])
        self.assertIn(b"FROM ${BASE_IMAGE} AS core_base", ctx["Containerfile"])
        self.assertIn(b"FROM core_base", ctx["Containerfile"])
        self.assertIn(b'execution_webui_start.py', ctx["Containerfile"])
        self.assertEqual(set(ctx), {"Containerfile", *m.INPUTS["webui"]})

    def test_no_tag_as_provenance(self):
        with self.assertRaises(m.BuildError):
            m.local_base("inference", lambda ref: dict(self.inspect(ref), repo_digests=[]))
        with self.assertRaises(m.BuildError):
            m.local_base("inference", lambda ref: dict(self.inspect(ref), arch="arm64"))

    def test_reject_changed_plan(self):
        plan, _ = m.prepare("inference", self.inspect)
        plan["network"] = "host"
        with self.assertRaises(m.BuildError):
            m.verify_plan(plan, "inference", self.inspect)

    def test_dry_run_and_rejected_approval_do_not_execute(self):
        def fail(*args):
            self.fail("Unexpected build or approval")
        reports = []
        m.run_build(m.CORE, self.inspect, lambda name: False, fail, fail, reports.append, True)
        self.assertEqual(len(reports[0]["plans"]), 2)
        with self.assertRaises(m.BuildError):
            m.run_build(m.CORE, self.inspect, lambda name: False, fail, lambda: "BUILD", reports.append)

    def test_existing_candidate_refused(self):
        with self.assertRaises(m.BuildError):
            m.run_build(m.CORE, self.inspect, lambda name: True, self.fail, self.fail, self.fail, True)

    def test_context_tamper_rejected(self):
        plan, ctx = m.prepare("inference", self.inspect)
        ctx["health.py"] += b"\n# altered"
        with self.assertRaises(m.BuildError):
            m.build_one(plan, ctx, self.inspect, lambda name: False, self.fail)

    def test_offline_build_args_and_receipt(self):
        plan, ctx = m.prepare("inference", self.inspect)
        out = "c"*64
        stages = []
        def inspect(ref):
            if ref in (out, plan["candidate"]):
                return {"id": out, "os": "linux", "arch": "amd64", "repo_digests": []}
            return self.inspect(ref)
        def execute(*args):
            self.assertIn("--network=none", args)
            self.assertIn("--pull=never", args)
            self.assertIn("BASE_IMAGE=" + plan["base"]["id"], args)
            self.assertIn("--http-proxy=false", args)
            self.assertEqual(set(p.name for p in Path(args[-1]).iterdir()), set(ctx))
            stages.append(Path(args[-1]))
            Path(args[args.index("--iidfile")+1]).write_text(out)
        record = m.build_one(plan, ctx, inspect, lambda name: False, execute)
        self.assertEqual(record["output_image_id"], out)
        self.assertFalse(record["deployment_authorized"])
        self.assertFalse(record["independent_attestation"])
        self.assertFalse(stages[0].exists())

    def test_wrong_output_identity(self):
        plan, ctx = m.prepare("inference", self.inspect)
        def execute(*args):
            Path(args[args.index("--iidfile")+1]).write_text("c"*64)
        def inspect(ref):
            if ref == plan["candidate"]:
                return {"id": "d"*64, "os": "linux", "arch": "amd64", "repo_digests": []}
            return self.inspect(ref)
        with self.assertRaises(m.BuildError):
            m.build_one(plan, ctx, inspect, lambda name: False, execute)
