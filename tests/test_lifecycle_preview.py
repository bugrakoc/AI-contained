# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import unittest
from lifecycle import preview as m


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.ids = dict(zip(m.COMPONENTS, ("a"*64, "b"*64, "c"*64)))
        self.refs = dict(m.DEFAULT_REFS)
        self.config = Path("/home/operator/.config")

    def inspect(self, ref):
        for c, image in self.ids.items():
            if ref in (image, self.refs[c]):
                return "sha256:" + image, "linux", "amd64"
        raise AssertionError(ref)

    def test_deterministic_preview(self):
        a = m.preview(self.refs, self.inspect, "nvidia", self.config)
        b = m.preview(self.refs, self.inspect, "nvidia", self.config)
        self.assertEqual(a, b)
        self.assertFalse(a["apply_allowed"])
        self.assertFalse(a["provenance_verified"])
        self.assertEqual(len(a["files"]), 7)

    def test_isolation_and_exact_ids(self):
        p = m.preview(self.refs, self.inspect, "nvidia", self.config)
        files = p["files"]
        for c, image in self.ids.items():
            data = files["containers/systemd/ai-contained-" + c + ".container"]["content"]
            for line in ("Image=" + image, "Pull=never", "ReadOnly=true",
                         "DropCapability=all", "NoNewPrivileges=true"):
                self.assertIn(line + "\n", data)
            self.assertNotIn(self.refs[c], data)
        i = files["containers/systemd/ai-contained-inference.container"]["content"]
        w = files["containers/systemd/ai-contained-webui.container"]["content"]
        e = files["containers/systemd/ai-contained-execution.container"]["content"]
        n = files["containers/systemd/ai-contained.network"]["content"]
        self.assertIn("AddDevice=nvidia.com/gpu=all", i)
        self.assertIn("--memory=24g --memory-swap=28g", i)
        self.assertIn(":/models:ro", i)
        self.assertIn("Network=none", e)
        self.assertIn(":/ipc:rw,z", e)
        self.assertIn(":/ipc:ro,z", w)
        self.assertIn("PublishPort=127.0.0.1:18080:8080", w)
        self.assertNotIn("AddDevice=", w + e)
        self.assertIn("Internal=true", n)
        self.assertIn("DisableDNS=true", n)
        self.assertIn("IPv6=false", n)

    def test_cpu_is_explicit(self):
        p = m.preview(self.refs, self.inspect, "cpu", self.config)
        i = p["files"]["containers/systemd/ai-contained-inference.container"]["content"]
        self.assertIn("AI_CONTAINED_INFERENCE_MODE=cpu", i)
        self.assertIn("--memory=20g --memory-swap=20g", i)
        self.assertNotIn("AddDevice=", i)

    def test_invalid_input(self):
        with self.assertRaises(m.RenderError):
            m.preview(self.refs, self.inspect, "auto", self.config)
        with self.assertRaises(m.RenderError):
            m.preview(self.refs, self.inspect, "cpu", Path("/home/a b/.config"))
        with self.assertRaises(m.RenderError):
            m.collect(dict(self.refs, inference="--bad"), self.inspect)
        with self.assertRaises(m.RenderError):
            m.collect(self.refs, lambda ref: ("a"*64, "linux", "arm64"))

    def test_drift_and_duplicate_ids(self):
        calls = []
        def drift(ref):
            calls.append(ref)
            image, os_name, arch = self.inspect(ref)
            return ("d"*64 if len(calls) == 3 else image, os_name, arch)
        with self.assertRaises(m.RenderError):
            m.collect(self.refs, drift)
        with self.assertRaises(m.RenderError):
            m.collect(self.refs, lambda ref: ("a"*64, "linux", "amd64"))

    def test_helper_uses_new_container(self):
        p = m.preview(self.refs, self.inspect, "cpu", self.config)
        helper = p["files"]["ai-contained/m3/ipc-lifecycle.sh"]["content"]
        self.assertIn('name=ai-contained-execution', helper)
        self.assertIn('container exists "$name"', helper)
        self.assertIn('exec "$name" python', helper)
        self.assertNotIn("ai-contained-m2", helper)
