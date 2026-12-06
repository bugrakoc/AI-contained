# SPDX-License-Identifier: GPL-3.0-only
import tempfile
from contextlib import nullcontext
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from lifecycle import manual_restore as r, maintenance as m, migration_publication as pub
from lifecycle import adoption_preview as adoption, migration_volume_backup as vol

TOKEN = "a"*24
PLAN = {"id": "b"*32, "plan_sha256": "c"*64, "source_volumes": dict(adoption.VOLUMES)}
CONTEXT = {"namespace": "d"*64, "approved_ids": []}
TARGETS = {k: "ai-contained-m3-restore-"+TOKEN+"-"+k for k in vol.KEYS}
MAPPING = dict(PLAN["source_volumes"], **TARGETS)


class RestoreTests(unittest.TestCase):
    def record(self):
        return {"schema": 1, "backup": "manual-backup-abcdefgh", "backup_sha256": "e"*64,
                "transaction": r.reg.reference(PLAN), "namespace": CONTEXT["namespace"],
                "restored_volumes": TARGETS, "active_mapping_changed": False}

    def test_mapping_requires_complete_receipt_and_rejects_mixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            r.reg.write(root / ("manual-restore-"+TOKEN+".json"), self.record())
            self.assertIsNone(r.validate_mapping(root, PLAN, CONTEXT, PLAN["source_volumes"]))
            self.assertEqual(r.validate_mapping(root, PLAN, CONTEXT, MAPPING), self.record())
            mixed = dict(MAPPING, ui=PLAN["source_volumes"]["ui"])
            with self.assertRaisesRegex(r.Error, "Mixed restore"):
                r.validate_mapping(root, PLAN, CONTEXT, mixed)
            with self.assertRaises(r.Error):
                r.validate_mapping(root, PLAN, dict(CONTEXT, namespace="f"*64), MAPPING)

    def test_exact_mapping_roundtrip_preserves_policy(self):
        images = {k: {"id": "a"*64} for k in adoption.NAMES}
        files = adoption.mapped_files(images, "cpu", Path("/fixture/config"))
        self.assertEqual(m.effective_volumes(PLAN, files), PLAN["source_volumes"])
        switched = m.remapped_sources(files, PLAN["source_volumes"], MAPPING)
        self.assertEqual(m.effective_volumes(PLAN, switched), MAPPING)
        self.assertEqual(m.remapped_sources(switched, MAPPING, PLAN["source_volumes"]), files)

    def test_restore_creates_and_verifies_only_fresh_volumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = "manual-backup-abcdefgh"
            (root/name).mkdir(mode=0o700)
            manifest = {"volumes": PLAN["source_volumes"], "namespace": CONTEXT["namespace"],
                        "transaction": r.reg.reference(PLAN), "archives": {
                            key: {"logical_bytes": 1, "inventory_sha256": "f"*64} for key in vol.KEYS}}
            def query(*args):
                if args[:2] == ("volume", "ls"):
                    return "\n".join(PLAN["source_volumes"].values())
                if args[:2] == ("volume", "inspect"):
                    return TOKEN
                raise AssertionError(args)
            runner = Mock(side_effect=lambda args,*rest: args[-1])
            with patch.object(vol, "namespace_digest", return_value=CONTEXT["namespace"]), \
                 patch.object(vol, "path_for", side_effect=lambda _,n: (root/n, {"available_bytes": 10**12})), \
                 patch.object(vol, "worker", return_value={"inventory_sha256": "f"*64}) as worker, \
                 patch.object(r.rollback, "no_target_consumers", return_value=True):
                result = r.restore(root, name, manifest, query, run=runner, nonce=lambda _: TOKEN)
            self.assertEqual(result["restored_volumes"], TARGETS)
            self.assertFalse(result["active_mapping_changed"])
            self.assertEqual(runner.call_count, len(vol.KEYS))
            self.assertTrue(all(c.args[0][-1] in TARGETS.values() for c in runner.call_args_list))
            self.assertEqual(worker.call_count, 2*len(vol.KEYS))
            self.assertTrue(all(c.args[2].name in TARGETS.values() for c in worker.call_args_list))
            self.assertEqual(r.reg.read(root/("manual-restore-"+TOKEN+".json")), result)

    def test_failed_extraction_never_publishes_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = "manual-backup-abcdefgh"
            (root/name).mkdir(mode=0o700)
            manifest = {"volumes": PLAN["source_volumes"], "namespace": CONTEXT["namespace"],
                        "transaction": r.reg.reference(PLAN), "archives": {
                            key: {"logical_bytes": 1, "inventory_sha256": "f"*64} for key in vol.KEYS}}
            def query(*args):
                return TOKEN if args[:2] == ("volume", "inspect") else ""
            runner = Mock(side_effect=lambda args,*rest: args[-1])
            with patch.object(vol, "namespace_digest", return_value=CONTEXT["namespace"]), \
                 patch.object(vol, "path_for", side_effect=lambda _,n: (root/n, {"available_bytes": 10**12})), \
                 patch.object(vol, "worker", side_effect=r.Error("bad archive")), \
                 patch.object(r.rollback, "no_target_consumers", return_value=True):
                with self.assertRaises(r.Error):
                    r.restore(root, name, manifest, query, run=runner, nonce=lambda _: TOKEN)
            self.assertFalse((root/("manual-restore-"+TOKEN+".json")).exists())
            self.assertEqual(runner.call_count, 1)

    def test_selection_switches_all_sources_and_validates_live_mapping(self):
        config = Path("/fixture/config")
        images = {k: {"id": "a"*64} for k in adoption.NAMES}
        original = adoption.mapped_files(images, "cpu", config)
        actual = dict(original)
        plan = dict(PLAN, candidate_images={k: v["id"] for k,v in images.items()})
        context = dict(CONTEXT, mode="cpu", manifest={"after": original})
        reviewed = {"target_image": "a"*64, "next_previous_image": None,
                    "target_volumes": MAPPING, "restore_record": self.record(),
                    "candidate_smoke": None, "deployment_state": "active",
                    "component": "execution", "images": plan["candidate_images"],
                    "target_images": plan["candidate_images"],
                    "target_previous_images": dict.fromkeys(plan["candidate_images"]),
                    "backup_before_switch": False}
        registry = Mock(root=Path("/fixture/backups/migration-transactions"))
        manager = Mock()
        manager.permit.return_value = True
        runtime = Mock(return_value={"passed": True})

        def replace(path, before, mode, after):
            rel = str(path.relative_to(config))
            self.assertEqual(pub.unpack(actual[rel]), (before, mode))
            actual[rel] = pub.record(after, mode)

        with patch.object(m, "review", return_value=reviewed), \
             patch.object(m, "baseline", return_value=(plan, context, original, "a"*64, None)), \
             patch.object(pub, "inspect", side_effect=lambda _: dict(actual)), \
             patch.object(m.storage, "stopped", return_value=True), \
             patch.object(m.storage, "protected_names", return_value=set(MAPPING.values())), \
             patch.object(m.migration_switchback, "replace_exact", side_effect=replace), \
             patch.object(r, "verify_selection") as verify:
            args = (config, registry, "select-restore", TOKEN, Path("/fixture/cache"),
                    Mock(return_value="inactive"), Mock(), Mock(), Mock(), Mock(),
                    lambda _: "SELECT-RESTORE", Mock())
            kw = dict(apply=True, interactive=True, lock=nullcontext,
                      manager_factory=lambda *_: manager,
                      verify_policy=Mock(return_value={"passed": True}), validate_runtime=runtime)
            self.assertEqual(m.run(*args, **kw), 0)
            self.assertEqual(m.effective_volumes(plan, actual), MAPPING)
            self.assertEqual(runtime.call_args.args[4], MAPPING)
            verify.assert_called_once()
            # A failed activation restores the exact preceding configuration.
            actual.clear()
            actual.update(original)
            runtime.side_effect = m.Error("failed startup")
            with self.assertRaises(m.Error):
                m.run(*args, **kw)
            self.assertEqual(actual, original)
