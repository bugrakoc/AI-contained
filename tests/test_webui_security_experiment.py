# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
from pathlib import Path
import unittest
from lifecycle import artifacts, core_build, preview

spec = importlib.util.spec_from_file_location("webui_security",
    Path(__file__).resolve().parents[1]/"scripts/release-ci-webui-security.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class WebUISecurityExperimentTests(unittest.TestCase):
    def inspect(self, ref):
        self.assertIn(ref, (core_build.PINS["webui"], "a"*64))
        return {"id":"a"*64, "os":"linux", "arch":"amd64",
                "repo_digests":[core_build.PINS["webui"]]}

    def test_plan_is_experimental_and_preserves_upstream(self):
        plan, context, files = m.prepare(self.inspect)
        self.assertEqual((plan, context, files), m.prepare(self.inspect))
        self.assertTrue(plan["experimental"])
        self.assertEqual(plan["base"]["reference"], core_build.PINS["webui"])
        self.assertEqual(set(plan["security"]["packages"]), set(m.NAMES))
        self.assertEqual(len(plan["security"]["archives"]), 4)
        self.assertEqual(len(plan["python_security"]["wheels"]), 12)
        self.assertIn(b"python -I /bundle/python-security.py install", context["Containerfile"])
        self.assertIn(b"RUN /bin/sh /bundle/install.sh", context["Containerfile"])
        self.assertEqual(plan["network"], "none")
        self.assertEqual(plan["pull"], "never")
        self.assertFalse(plan["deploy"])
        self.assertEqual(core_build.canonical({k:v for k,v in plan.items()
            if k != "plan_sha256"}), plan["plan_sha256"])
        self.assertNotEqual(plan["plan_sha256"], core_build.prepare("webui",self.inspect)[0]["plan_sha256"])

    def test_lock_rejects_duplicate_and_missing_package(self):
        _, _, files = m.prepare(self.inspect)
        lock = files["archives.sha256"]
        for bad in (lock+lock, b"\n".join(lock.splitlines()[:-1])+b"\n"):
            with self.assertRaises(m.ERROR):
                m.security_plan(dict(files, **{"archives.sha256":bad}))

    def test_python_lock_and_inventory(self):
        _, _, files = m.prepare(self.inspect)
        raw = files["python-requirements.txt"]
        review = m.python_security.plan(raw)
        for bad in (raw+raw, raw.replace(b"1.9.1",b"1.9.2"), b"\n".join(raw.splitlines()[:-1])+b"\n"):
            with self.assertRaises(ValueError):
                m.python_security.plan(bad)
        before = {k:v for k,v in review["old"].items() if v is not None}
        before["unrelated"] = "1"
        after = dict(before, **review["new"])
        m.python_security.check_delta(before, after, review)
        with self.assertRaises(ValueError):
            m.python_security.check_delta(dict(before, nh3="0.3.7"), after, review)
        for bad in (dict(after, unrelated="2"), dict(after, extra="1"), before):
            with self.assertRaises(ValueError):
                m.python_security.check_delta(before, bad, review)

    def test_pyav_compatibility_pin_preserved(self):
        plan, _, files = m.prepare(self.inspect)
        review = plan["python_security"]
        self.assertNotIn("av", review["new"])
        self.assertNotIn("av", review["old"])
        self.assertEqual(review["new"]["opencv-python-headless"], "5.1.0.95")
        self.assertNotIn(b"av==", files["python-requirements.txt"])
        with self.assertRaises(ValueError):
            m.python_security.plan(files["python-requirements.txt"] +
                b"av==19.0.2 --hash=sha256:" + b"0"*64 + b"\n")
        before = {k:v for k,v in review["old"].items() if v is not None}
        before["av"] = "14.0.1"
        after = dict(before, **review["new"])
        m.python_security.check_delta(before, after, review)
        with self.assertRaises(ValueError):
            m.python_security.check_delta(before, dict(after, av="19.0.2"), review)

    def test_spacy_model_source_and_hash(self):
        _, _, files = m.prepare(self.inspect)
        raw = files["python-requirements.txt"]
        review = m.python_security.plan(raw)
        self.assertIsNone(review["old"]["en-core-web-sm"])
        self.assertEqual(review["new"]["en-core-web-sm"], "3.8.0")
        self.assertEqual(review["direct_sources"], {
            m.python_security.MODEL_WHEEL: m.python_security.MODEL_URL})
        self.assertNotIn(b"https://", raw)
        requirements = m.python_security.acquisition_requirements(raw, review)
        self.assertIn("en-core-web-sm @ " + m.python_security.MODEL_URL
                      + " --hash=sha256:" + m.python_security.MODEL_SHA256, requirements)
        with self.assertRaises(ValueError):
            m.python_security.plan(raw.replace(
                m.python_security.MODEL_SHA256.encode(), b"0"*64))
        with self.assertRaises(ValueError):
            m.python_security.acquisition_requirements(raw, dict(review, direct_sources={}))


if __name__ == "__main__":
    unittest.main()
