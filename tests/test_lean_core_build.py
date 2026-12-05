# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import unittest
from unittest.mock import patch

from lifecycle import artifacts, core_build, lean_core_build as m


class LeanCoreTests(unittest.TestCase):
    def inspect(self, ref):
        for pin, image in ((m.PYTHON, "a"*64), (m.OLLAMA, "b"*64),
                           (m.PINS["webui"], "c"*64)):
            if ref in (pin, image):
                return {"id": image, "os": "linux", "arch": "amd64", "repo_digests": [pin]}
        raise AssertionError(ref)

    def test_two_sources_bound(self):
        plan, ctx = m.prepare("inference", self.inspect)
        self.assertEqual(plan, m.prepare("inference", self.inspect)[0])
        self.assertEqual(plan["base"]["reference"], m.PYTHON)
        self.assertEqual(plan["ollama_source"]["reference"], m.OLLAMA)
        self.assertIn(m.LOCK, plan["inputs"])
        self.assertIn(b"FROM ${OLLAMA_IMAGE}", ctx["Containerfile"])
        self.assertEqual(artifacts.base_references("inference"), (m.PYTHON, m.OLLAMA))
        self.assertNotEqual(core_build.PINS["inference"], m.PYTHON)

    def test_second_source_rechecked(self):
        plan, ctx = m.prepare("inference", self.inspect)
        def wrong(ref):
            info = self.inspect(ref)
            if ref == m.OLLAMA:
                return dict(info, arch="arm64")
            return info
        with self.assertRaises(m.Error):
            m.build_one(plan, ctx, wrong, lambda _: False, self.fail)

    def test_offline_build_and_receipt(self):
        plan, ctx = m.prepare("inference", self.inspect)
        image = "d"*64
        def inspect(ref):
            if ref in (image, plan["candidate"]):
                return {"id": image, "os": "linux", "arch": "amd64", "repo_digests": []}
            return self.inspect(ref)
        def execute(*args):
            for arg in ("--network=none", "--pull=never", "--http-proxy=false",
                        "BASE_IMAGE="+"a"*64, "OLLAMA_IMAGE="+"b"*64):
                self.assertIn(arg, args)
            self.assertEqual(set(p.name for p in Path(args[-1]).iterdir()), set(ctx))
            Path(args[args.index("--iidfile")+1]).write_text(image)
        record = m.build_one(plan, ctx, inspect, lambda _: False, execute)
        self.assertEqual(artifacts.validate_record_metadata(record), ("inference", image))
        self.assertFalse(record["deployment_authorized"])
        for bad in (None, {"reference": m.OLLAMA, "id": "a"*64, "platform": "linux/amd64"}):
            changed = dict(plan, ollama_source=bad)
            changed.pop("plan_sha256")
            changed["plan_sha256"] = core_build.canonical(changed)
            with self.assertRaises(m.Error):
                artifacts.validate_record_metadata(dict(record, plan=changed))

    def test_preview_and_decline(self):
        reports = []
        m.run_build(core_build.CORE, self.inspect, lambda _: False, self.fail,
                    self.fail, reports.append, True)
        self.assertEqual(len(reports[0]["plans"]), 2)
        with self.assertRaises(m.Error):
            m.run_build(core_build.CORE, self.inspect, lambda _: False, self.fail,
                        lambda: "NO", reports.append)
        with patch.object(core_build, "lock_runtime", return_value=nullcontext()):
            with self.assertRaises(m.Error):
                m.run_build(("inference",), self.inspect, lambda _: True, self.fail,
                            self.fail, reports.append)
