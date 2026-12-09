# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lifecycle import artifacts, core_build, webui_core_build as w, lean_core_build as m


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

    def test_receipt_matches_without_upstream_images(self):
        for component in ("inference","webui"):
            plan, _ = m.prepare(component,self.inspect)
            self.assertTrue(artifacts.standard_matches(plan,component))
            legacy = dict(plan, inputs=dict(plan["inputs"], **{"ai-contained":"f"*64}))
            self.assertTrue(artifacts.standard_matches(legacy,component))
            legacy["context"] = dict(plan["context"], Containerfile="0"*64)
            self.assertFalse(artifacts.standard_matches(legacy,component))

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


    def test_webui_standard_recipe_and_receipt(self):
        plan, ctx = m.prepare("webui", self.inspect)
        old, _ = core_build.prepare("webui", self.inspect)
        self.assertEqual((plan, ctx), w.prepare(self.inspect))
        self.assertNotIn("experimental", plan)
        self.assertNotEqual(plan["plan_sha256"], old["plan_sha256"])
        self.assertEqual(len(plan["security"]["archives"]), 4)
        self.assertEqual(len(plan["python_security"]["wheels"]), 12)
        self.assertNotIn("av", plan["python_security"]["new"])
        self.assertIn(b"RUN /bin/sh /bundle/install.sh && python -I /bundle/python-security.py install", ctx["Containerfile"])
        with self.assertRaises(m.Error):
            m.build_one(plan, ctx, self.inspect, lambda _: False, self.fail)
        image = "d"*64
        def inspect(ref):
            if ref in (image, plan["candidate"]):
                return {"id": image, "os":"linux", "arch":"amd64", "repo_digests":[]}
            return self.inspect(ref)
        def execute(*args):
            for arg in ("--network=none", "--pull=never", "--http-proxy=false",
                        "BASE_IMAGE="+"c"*64, "/fixture/webui:/bundle:ro,Z"):
                self.assertIn(arg, args)
            self.assertNotIn("io.ai-contained.experimental=webui-security", args)
            self.assertEqual(set(p.name for p in Path(args[-1]).iterdir()), set(ctx))
            Path(args[args.index("--iidfile")+1]).write_text(image)
        with patch.object(w, "verify_bundle") as verify:
            record = m.build_one(plan, ctx, inspect, lambda _: False, execute, bundle=Path("/fixture/webui"))
            self.assertEqual(verify.call_count, 2)
        self.assertEqual(artifacts.validate_record_metadata(record), ("webui", image))
        self.assertFalse(record["deployment_authorized"])
        self.assertFalse(record["runtime_validated"])

    def test_webui_acquire_and_build_approval(self):
        reports = []
        calls = []
        def approve():
            phrase = reports[-1]["approval_phrase"]
            return phrase if phrase.startswith("ACQUIRE ") else "NO"
        with patch.object(core_build, "lock_runtime", return_value=nullcontext()), \
             patch.object(w, "acquire_bundle", side_effect=lambda *a: calls.append("acquire")), \
             patch.object(m, "build_one") as build:
            with self.assertRaises(m.Error):
                m.run_build(("webui",), self.inspect, lambda _: False, self.fail,
                            approve, reports.append)
            build.assert_not_called()
        self.assertEqual(calls, ["acquire"])
        self.assertTrue(reports[0]["downloads"])
        self.assertFalse(reports[-1]["downloads"])

    def test_webui_registration_rejects_old_or_experimental_plan(self):
        current, _ = w.prepare(self.inspect)
        old, _ = core_build.prepare("webui", self.inspect)
        image = "d"*64
        def record(plan):
            return {"schema":1, "kind":"local-controlled-build-record", "plan":plan,
                    "output_image_id":image, "platform":"linux/amd64",
                    "runtime_validated":False, "independent_attestation":False,
                    "deployment_authorized":False}
        with patch.object(artifacts, "validate_record", return_value=("webui", image)), \
             patch.object(core_build, "image_info", side_effect=lambda _, ref: self.inspect(ref)), \
             patch.object(artifacts, "private_directory", side_effect=AssertionError("Must not write")):
            for plan in (old, dict(current, experimental=True)):
                with self.assertRaises(m.Error):
                    artifacts.publish(record(plan), self.fail)
