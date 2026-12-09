# SPDX-License-Identifier: GPL-3.0-only
import unittest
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
