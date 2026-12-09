# SPDX-License-Identifier: GPL-3.0-only
import copy
from pathlib import Path
import unittest

from lifecycle import config as c

IMAGES = dict(inference="a"*64, webui="b"*64, execution="c"*64)
ROOT = Path("/fixture/config")


class ConfigTests(unittest.TestCase):
    def test_full_profile(self):
        value = c.fresh("local", "nvidia", IMAGES, "d"*32)
        files = c.render(value, ROOT)
        self.assertEqual(len(files), 7)
        self.assertEqual(len(value["volumes"]), 5)
        self.assertEqual(len(c.secret_names(value)), 4)
        self.assertEqual(len(c.service_names(value)), 4)
        self.assertIn("AddDevice=nvidia.com/gpu=all", files[c.container_path("inference")])
        for component in IMAGES:
            text=files[c.container_path(component)]
            for line in ("Image="+IMAGES[component],"Pull=never","ReadOnly=true",
                         "DropCapability=all","NoNewPrivileges=true"):
                self.assertIn(line+"\n",text)
        inference=files[c.container_path("inference")]
        webui=files[c.container_path("webui")]
        self.assertIn(":/models:ro",inference)
        self.assertIn("PublishPort=127.0.0.1:18080:8080",webui)
        self.assertIn(":/ipc:ro,z",webui)
        self.assertNotIn("AddDevice=",webui)
        for line in ("Internal=true","DisableDNS=true","IPv6=false"):
            self.assertIn(line+"\n",files[c.NETWORK])
        execution = files[c.container_path("execution")]
        for line in ("Network=none", "ReadOnly=true", "DropCapability=all",
                     "NoNewPrivileges=true", "Pull=never", "SuccessExitStatus=143",
                     "Volume=ai-contained-workspace:/home/user/workspace:Z,U,nocopy"):
            self.assertIn(line+"\n", execution)
        self.assertIn(":/ipc:rw,z",execution)
        self.assertNotIn("AddDevice=",execution)
        self.assertIn('name=ai-contained-execution',files[c.HELPER])
        self.assertIn("OPEN_TERMINAL_API_KEY", files[c.container_path("webui")])
        self.assertNotIn("AI_CONTAINED_EXECUTION=disabled", str(files))

    def test_core_profile_omits_execution_resources(self):
        value = c.fresh("core", "cpu", {k:v for k,v in IMAGES.items() if k != "execution"}, "d"*32)
        files = c.render(value, ROOT)
        self.assertEqual(set(files), {c.NETWORK, c.TARGET, c.container_path("webui"), c.container_path("inference")})
        self.assertEqual(set(value["volumes"]), {"models", "ollama-state", "ui", "cache"})
        self.assertEqual(len(c.secret_names(value)), 3)
        self.assertEqual(c.service_names(value), ("ai-contained-inference.service", "ai-contained-webui.service"))
        text = "\n".join(files.values())
        for forbidden in ("ai-contained-execution", "ai-contained-ipc", "OPEN_TERMINAL_API_KEY",
                          "/ipc", "AddDevice=", "workspace"):
            self.assertNotIn(forbidden, text)
        webui = files[c.container_path("webui")]
        self.assertIn("Environment=AI_CONTAINED_EXECUTION=disabled\n", webui)
        self.assertIn("PublishPort=127.0.0.1:18080:8080\n", webui)
        self.assertIn("Internal=true\n", files[c.NETWORK])
        for component in ("inference", "webui"):
            self.assertIn("Pull=never\n", files[c.container_path(component)])

    def test_mapping_preserved_and_deterministic(self):
        value = c.fresh("local", "cpu", IMAGES, "d"*32)
        value["volumes"]["ui"] = "ai-contained-m3-restore-fixture-ui"
        before = copy.deepcopy(value)
        first = c.render(value, ROOT)
        self.assertEqual(c.render(value, ROOT), first)
        self.assertEqual(value, before)
        self.assertIn("Volume=ai-contained-m3-restore-fixture-ui:/app/backend/data:rw", first[c.container_path("webui")])
        for rel in (c.TARGET, c.IPC, *(c.container_path(k) for k in IMAGES)):
            self.assertIn("AssertPathExists=/fixture/config/ai-contained/s1/start.permit\n", first[rel])

    def test_invalid_configuration(self):
        base = c.fresh("local", "cpu", IMAGES, "d"*32)
        cases = [
            {"schema": True}, {"profile": "other"}, {"profile": "core"},
            {"mode": "auto"}, {"images": dict(IMAGES, webui="latest")},
            {"images": dict(IMAGES, webui=IMAGES["inference"])},
            {"volumes": dict(base["volumes"], ui="/home/user")},
            {"volumes": dict(base["volumes"], ui=base["volumes"]["cache"])},
            {"volumes": dict(base["volumes"], ui="foreign-volume")},
            {"historical_transaction": "unneeded"},
        ]
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(c.ConfigError):
                c.render(dict(base, **changes), ROOT)
        for root in ("relative", "/tmp/../other", "/tmp/with space", "/tmp/%n"):
            with self.subTest(root=root), self.assertRaises(c.ConfigError):
                c.render(base, root)

    def test_core_cannot_accept_execution_image(self):
        with self.assertRaises(c.ConfigError):
            c.fresh("core", "cpu", IMAGES, "d"*32)
