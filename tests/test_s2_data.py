# SPDX-License-Identifier: GPL-3.0-only
import copy
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import config as c, core_build, s2_data as d
from lifecycle import archive as archive
from lifecycle.host import HostError, MANIFEST, decode, encode, write_new, replace_owned, scope
from lifecycle.s1 import parser

TOKEN = "a"*16
NAME = "s2-backup-"+TOKEN
IMAGES = dict(inference="a"*64, webui="b"*64, execution="c"*64)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.host = Mock()
        self.host.config = self.root/"config"
        self.host.data = self.root/"data"
        self.host.manifest = self.host.config/MANIFEST
        self.host.config.mkdir(mode=0o700)
        self.host.data.mkdir(mode=0o700)
        self.value = c.fresh("core", "cpu", {k: IMAGES[k] for k in c.PROFILES["core"]}, "d"*32)
        self.host.read.side_effect = lambda: copy.deepcopy(self.value)
        self.host.prop.return_value = "inactive"
        self.host.snapshot.side_effect = lambda v: {
            k: {"unit": "inactive", "container": None} for k in v["images"]}
        self.host.podman.return_value = "0 1000 1"
        self.host.names.return_value = set()

    def fixture_backup(self, include_models=False):
        path = d.backup_path(self.host, NAME)
        path.mkdir(mode=0o700, parents=True)
        path.parent.chmod(0o700)
        source = self.root/"source"
        source.mkdir()
        (source/"proof").write_text("backup proof")
        keys = [k for k in d.mappings(self.value) if include_models or k != "models"]
        receipts = {k: archive.create(source, path/(k+".tar")) for k in keys}
        saved = {"schema": 1, "configuration": self.value, "namespace": d.namespace(self.host),
                 "archives": receipts, "models_included": include_models,
                 "images_included": False, "secrets_included": False}
        write_new(path/"backup.json", encode(saved))
        return path

    def test_cli_parses_preview_and_apply(self):
        self.assertFalse(getattr(parser().parse_args(["backup"]),"dry_run",False))
        args = parser().parse_args(["backup","--include-models","--dry-run"])
        self.assertTrue(args.include_models and args.dry_run)
        self.assertEqual(parser().parse_args(["restore",NAME]).backup, NAME)

    def test_backup_selection_filters_compatibility_and_sizes(self):
        path=self.fixture_backup()
        rows=d.backup_choices(self.host)
        self.assertEqual([r["backup"] for r in rows],[NAME])
        self.assertEqual(rows[0]["keys"],["cache","ollama-state","ui"])
        self.assertGreater(rows[0]["bytes"],0)
        self.assertEqual(rows[0]["integrity"],"not yet verified")
        self.host.podman.return_value="0 2000 1"
        self.assertEqual(d.backup_choices(self.host),[])
        self.host.podman.return_value="0 1000 1"
        with (path/"ui.tar").open("ab") as stream:
            stream.write(b"changed")
        self.assertEqual(d.backup_choices(self.host),[])

    def test_scope_and_preview_without_writes(self):
        plan = d.backup_plan(self.host, NAME)
        self.assertEqual(plan["keys"], ["cache","ollama-state","ui"])
        self.assertFalse(d.backup_path(self.host, NAME).exists())
        self.assertFalse(plan["secrets_included"])
        self.assertFalse(plan["images_included"])
        self.value = c.upgrade(self.value)
        self.value["retained_workspace"] = "ai-contained-retained-workspace"
        self.assertEqual(d.backup_plan(self.host, NAME, True)["keys"],
                         ["cache","models","ollama-state","ui","workspace"])
        self.host.system.assert_not_called()
        self.host.inhibit.assert_not_called()

    def test_partial_stack_refused(self):
        self.host.snapshot.side_effect = None
        self.host.snapshot.return_value = {
            "webui": {"unit": "active", "container": {"state": "running", "health": "healthy"}},
            "inference": {"unit": "inactive", "container": None}}
        with self.assertRaisesRegex(HostError, "fully healthy"):
            d.backup_plan(self.host, NAME)

    def test_approval_and_stale_backup(self):
        plan = d.backup_plan(self.host, NAME)
        with self.assertRaisesRegex(HostError, "not authorized"):
            d.apply_backup(self.host, plan, lambda _: False, lock=nullcontext)
        self.value["volumes"]["ui"] = "ai-contained-new-ui"
        with self.assertRaisesRegex(HostError, "changed"):
            d.apply_backup(self.host, plan, lambda _: True, lock=nullcontext)
        self.host.inhibit.assert_not_called()

    def test_fresh_restore_mapping_and_original_model_preserved(self):
        self.fixture_backup()
        plan = d.restore_plan(self.host, NAME, TOKEN)
        self.assertEqual(plan["desired"]["identity"], self.value["identity"])
        self.assertEqual(plan["desired"]["images"], self.value["images"])
        self.assertEqual(plan["desired"]["volumes"]["models"], self.value["volumes"]["models"])
        for key, name in plan["targets"].items():
            self.assertNotEqual(self.value["volumes"][key], name)
            self.assertEqual(plan["desired"]["volumes"][key], name)
        self.host.create_volume.assert_not_called()
        self.host.inhibit.assert_not_called()
        self.host.names.return_value = set(plan["targets"].values())
        with self.assertRaisesRegex(HostError, "already exists"):
            d.restore_plan(self.host, NAME, TOKEN)

    def test_dormant_workspace_restore(self):
        self.value = c.upgrade(self.value)
        self.value["retained_workspace"] = "ai-contained-retained-workspace"
        self.fixture_backup(True)
        plan = d.restore_plan(self.host, NAME, TOKEN)
        self.assertEqual(plan["desired"]["retained_workspace"], plan["targets"]["workspace"])
        self.assertNotIn("workspace", plan["desired"]["volumes"])
        self.assertIn("models", plan["targets"])

    def test_corrupt_archive_and_wrong_namespace_refused(self):
        path = self.fixture_backup()
        self.host.podman.return_value = "0 2000 1"
        with self.assertRaisesRegex(HostError, "namespace"):
            d.restore_plan(self.host, NAME, TOKEN)
        self.host.podman.return_value = "0 1000 1"
        with (path/"ui.tar").open("ab") as stream:
            stream.write(b"changed")
        with self.assertRaisesRegex(HostError, "Backup archive ui: Archive receipt digest or size mismatch"):
            d.restore_plan(self.host, NAME, TOKEN)
        self.host.create_volume.assert_not_called()

    def test_missing_archive_diagnostic(self):
        path = self.fixture_backup()
        (path/"cache.tar").unlink()
        with self.assertRaisesRegex(HostError, "Missing backup archive: cache"):
            d.restore_plan(self.host, NAME, TOKEN)
        self.host.create_volume.assert_not_called()

    def test_incompatible_images_refused(self):
        self.fixture_backup()
        self.value["images"]["webui"] = "e"*64
        with self.assertRaisesRegex(HostError, "image selections"):
            d.restore_plan(self.host, NAME, TOKEN)

    def test_incomplete_backup_and_traversal_refused(self):
        path = d.backup_path(self.host, NAME)
        path.mkdir(mode=0o700, parents=True)
        path.parent.chmod(0o700)
        with self.assertRaises(OSError):
            d.restore_plan(self.host, NAME, TOKEN)
        with self.assertRaises(HostError):
            d.backup_path(self.host, "../other")

    def test_successful_restore_extracts_fresh_data(self):
        self.fixture_backup()
        plan = d.restore_plan(self.host, NAME, TOKEN)
        self.host.podman.side_effect = lambda *a, **kw: (
            str(self.root) if a[0] == "info" else "0 1000 1")
        def create(value, key):
            path = self.root/plan["targets"][key]
            path.mkdir()
            return path
        def extract(host, action, path, tar, receipt):
            self.assertEqual(action, "restore")
            archive.restore_empty(path, tar, receipt)
            return {"inventory_sha256": receipt["inventory_sha256"]}
        self.host.create_volume.side_effect = create
        with patch.object(d, "freeze"), patch.object(d, "quiescent"), patch.object(d, "capacity"), \
                patch.object(d, "worker", side_effect=extract), \
                patch.object(d, "publish_mapping") as publish:
            result = d.apply_restore(self.host, plan, lambda _: True, lock=nullcontext)
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(result["original_volumes"], self.value["volumes"])
        self.assertEqual(result["restored_volumes"], plan["targets"])
        for name in plan["targets"].values():
            self.assertEqual((self.root/name/"proof").read_text(), "backup proof")
        publish.assert_called_once_with(self.host, self.value, plan["desired"])

    def test_failed_archive_cannot_publish_mapping(self):
        self.fixture_backup()
        plan = d.restore_plan(self.host, NAME, TOKEN)
        self.host.podman.side_effect = lambda *a, **kw: (
            str(self.root) if a[0] == "info" else "0 1000 1")
        self.host.create_volume.return_value = self.root/"fresh"
        with patch.object(d, "freeze"), patch.object(d, "quiescent"), patch.object(d, "capacity"), \
                patch.object(d, "worker", side_effect=core_build.BuildError("injected")), \
                patch.object(d, "publish_mapping") as publish:
            with self.assertRaises(core_build.BuildError):
                d.apply_restore(self.host, plan, lambda _: True, lock=nullcontext)
        publish.assert_not_called()

    def publication_fixture(self):
        for rel, text in c.render(self.value, self.host.config).items():
            write_new(self.host.config/rel, text.encode(), 0o700 if rel.endswith(".sh") else 0o600)
        write_new(self.host.manifest, encode(self.value))
        self.host.read.side_effect = lambda: decode(self.host.manifest.read_bytes())
        after = c.upgrade(self.value)
        after["volumes"]["ui"] = "ai-contained-fresh-ui"
        after["volumes"]["ollama-state"] = "ai-contained-fresh-ollama-state"
        return after

    def test_publication_requires_fence_and_updates_manifest(self):
        after = self.publication_fixture()
        permit = self.host.config/c.PERMIT
        write_new(permit, b"")
        with self.assertRaisesRegex(HostError, "inhibited"):
            d.publish_mapping(self.host, self.value, after)
        permit.unlink()
        d.publish_mapping(self.host, self.value, after)
        self.assertEqual(self.host.manifest.read_bytes(), encode(after))
        self.assertFalse(permit.exists())
        self.host.system.assert_called_once_with("daemon-reload")

    def test_publication_failure_keeps_manifest_and_fence(self):
        after = self.publication_fixture()
        def fail_manifest(path, before, new, **kwargs):
            if path == self.host.manifest:
                raise OSError("injected")
            return replace_owned(path, before, new, **kwargs)
        with patch.object(d, "replace_owned", side_effect=fail_manifest):
            with self.assertRaises(OSError):
                d.publish_mapping(self.host, self.value, after)
        self.assertEqual(self.host.manifest.read_bytes(), encode(self.value))
        self.assertFalse((self.host.config/c.PERMIT).exists())
        self.host.system.assert_not_called()


if __name__ == "__main__":
    unittest.main()
