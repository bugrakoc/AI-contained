# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
from lifecycle import migration_guard as m


class MigrationGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name)
        (self.config / "systemd/user").mkdir(parents=True)
        (self.config / "ai-contained").mkdir()
        self.plan = m.storage.guard_preview(self.config)

    def install(self):
        m.install(self.config, self.plan)

    def test_install_exact_guard_set(self):
        self.install()
        self.assertEqual(m.verify(self.config), "legacy")
        self.assertFalse(m.guard_path(self.config, m.tx.KEEP).exists())
        for unit, record in self.plan["guards"].items():
            self.assertEqual(m.cfg.preview.digest(m.guard_path(self.config, unit).read_bytes()),
                             record["sha256"])
        with self.assertRaises(m.Error):
            self.install()

    def test_requires_intermediate_blocked_state(self):
        self.install()
        with self.assertRaises(m.Error):
            m.permit(self.config, "new", self.fail)
        m.block_all(self.config)
        self.assertIsNone(m.verify(self.config))
        with self.assertRaises(m.Error):
            m.permit(self.config, "new", lambda: False)
        self.assertIsNone(m.verify(self.config))
        m.permit(self.config, "new", lambda: True)
        self.assertEqual(m.verify(self.config), "new")
        m.block_all(self.config)
        m.permit(self.config, "legacy", lambda: True)
        self.assertEqual(m.verify(self.config), "legacy")

    def test_guard_drift_blocks_permit(self):
        self.install()
        m.block_all(self.config)
        m.guard_path(self.config, m.tx.NEW[0]).write_text("changed")
        with self.assertRaises(m.Error):
            m.permit(self.config, "new", self.fail)

    def test_unknown_selector_refused(self):
        self.install()
        active = m.selector_path(self.config) / "active"
        active.unlink()
        active.symlink_to("/tmp")
        with self.assertRaises(m.Error):
            m.verify(self.config)

    def test_collision_before_any_write(self):
        m.guard_path(self.config, m.tx.NEW[0]).parent.mkdir()
        with self.assertRaises(m.Error):
            self.install()
        self.assertFalse(m.selector_path(self.config).exists())

    def test_loaded_guard_verification(self):
        self.install()
        unit = m.tx.OLD[0]
        def query(*args):
            return {"LoadState": "loaded", "DropInPaths": str(m.guard_path(self.config, unit)),
                    "NeedDaemonReload": "no"}[args[3]]
        self.assertTrue(m.verify_loaded(self.config, query, [unit]))
        for prop, wrong in (("LoadState", "not-found"), ("DropInPaths", ""), ("NeedDaemonReload", "yes")):
            def bad(*args):
                return wrong if args[3] == prop else query(*args)
            with self.assertRaises(m.Error):
                m.verify_loaded(self.config, bad, [unit])

    def test_extra_permit_refused(self):
        self.install()
        (m.selector_path(self.config) / "legacy" / "new.permit").touch()
        with self.assertRaises(m.Error):
            m.verify(self.config)
