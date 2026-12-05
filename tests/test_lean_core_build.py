# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import tempfile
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
                        "BASE_IMAGE="+"a"*64, "OLLAMA_IMAGE="+"b"*64, "/fixture/bundle:/bundle:ro,Z"):
                self.assertIn(arg, args)
            self.assertEqual(set(p.name for p in Path(args[-1]).iterdir()), set(ctx))
            Path(args[args.index("--iidfile")+1]).write_text(image)
        with patch.object(m, "verify_bundle") as verify:
            record = m.build_one(plan, ctx, inspect, lambda _: False, execute, bundle=Path("/fixture/bundle"))
            self.assertEqual(verify.call_count, 2)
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

    def test_security_lock_and_missing_bundle(self):
        plan, ctx = m.prepare("inference", self.inspect)
        self.assertEqual(len(plan["security"]["archives"]), 3)
        self.assertIn(b"RUN /bin/sh /bundle/install.sh", ctx["Containerfile"])
        with self.assertRaises(m.Error):
            m.build_one(plan, ctx, self.inspect, lambda _: False, self.fail)
        files = m.security_inputs()
        files["archives.sha256"] += files["archives.sha256"]
        with self.assertRaises(m.Error):
            m.security_plan(files)

    def test_acquisition_approval_and_second_approval(self):
        reports = []
        calls = []
        def approve():
            phrase = reports[-1]["approval_phrase"]
            return phrase if phrase.startswith("ACQUIRE ") else "NO"
        def acquire(bundle, plan, execute):
            calls.append("acquire")
        with patch.object(core_build, "lock_runtime", return_value=nullcontext()), \
             patch.object(m, "acquire_bundle", side_effect=acquire), \
             patch.object(m, "build_one") as build:
            with self.assertRaises(m.Error):
                m.run_build(("inference",), self.inspect, lambda _: False,
                            self.fail, approve, reports.append)
            build.assert_not_called()
        self.assertEqual(calls, ["acquire"])
        self.assertTrue(reports[0]["downloads"])
        self.assertFalse(reports[-1]["downloads"])

    def test_archive_hash_rejects_tampering(self):
        plan, _ = m.prepare("inference", self.inspect)
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            (bundle / "debs").mkdir()
            for name, data in m.security_inputs().items():
                (bundle / name).write_bytes(data)
            for name in plan["security"]["archives"]:
                (bundle / "debs" / name).write_bytes(b"wrong")
            with self.assertRaisesRegex(m.Error, "archive digest differs"):
                m.verify_bundle(bundle, plan)
