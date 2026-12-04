# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import unittest
from lifecycle import adoption_preview as m


class AdoptionPreviewTests(unittest.TestCase):
    def test_mapping_reuses_data_and_bridge(self):
        images = {c: {"id": v[0]} for c, v in m.REVIEWED.items()}
        files = m.mapped_files(images, "nvidia", Path("/home/test/.config"))
        self.assertEqual(len(files), 6)
        self.assertNotIn("containers/systemd/ai-contained.network", files)
        inf = files["containers/systemd/ai-contained-inference.container"]["content"]
        web = files["containers/systemd/ai-contained-webui.container"]["content"]
        exe = files["containers/systemd/ai-contained-execution.container"]["content"]
        self.assertIn("Volume=ai-contained-m1-models:/models:ro", inf)
        self.assertIn("Volume=ai-contained-m2-ui:/app/backend/data:rw", web)
        self.assertIn("Volume=ai-contained-m2-workspace:/home/user/workspace:Z,U,nocopy", exe)
        self.assertIn("Network=ai-contained-m1.network", inf)
        self.assertIn("Network=ai-contained-m1.network", web)
        self.assertIn("Network=none", exe)
        self.assertIn("Secret=ai-contained-m2-execution-key,", exe)
        self.assertIn("Secret=ai-contained-m2-webui-key,", web)
        self.assertIn("Secret=ai-contained-m1-admin-email,", web)
        for record in files.values():
            self.assertEqual(record["sha256"], m.preview.digest(record["content"].encode()))

    def test_mount_exactness(self):
        rows = [{"Type": "volume", "Name": "ai-contained-m1-models", "Destination": "/models", "RW": False},
                {"Type": "volume", "Name": "ai-contained-m1-ollama-state", "Destination": "/root/.ollama", "RW": True}]
        self.assertTrue(m.mount_check("inference", rows))
        self.assertFalse(m.mount_check("inference", rows[:1]))
        self.assertFalse(m.mount_check("inference", [dict(rows[0], RW=True), rows[1]]))
        self.assertFalse(m.mount_check("inference", rows + [{"Type": "volume", "Name": "unknown", "Destination": "/extra", "RW": True}]))

    def test_duplicate_mount_refused(self):
        row = {"Type": "volume", "Name": "ai-contained-m2-workspace", "Destination": "/home/user/workspace", "RW": True}
        with self.assertRaises(m.core_build.BuildError):
            m.mount_check("execution", [row, row])
