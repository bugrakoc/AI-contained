# SPDX-License-Identifier: GPL-3.0-only
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import cache_cleanup as clean, cache_ownership as own
from lifecycle import cache_inventory as inventory, package_operations as ops
from test_package_operations import plan, lock, WHEEL, NAME

CID = "a" * 64


class CleanupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "ai-contained" / "packages-v1"
        self.legacy = Path(tmp.name) / "historical"
        self.plan = plan()
        self.show = Mock()
        self.containers = {}
        self.removed = []
        self.images = set()
        self.volumes = {}
        self.query = Mock(side_effect=self.podman)
        self.exists = Mock(side_effect=lambda kind, ref:
                           ref in self.images if kind == "image" else
                           ref in self.containers or any(d["Name"] == ref for d in self.containers.values()))

    def podman(self, *args):
        if args[0] == "ps":
            return "\n".join(sorted(self.containers))
        if args[0] == "unshare":
            return json.dumps([str(Path(p).resolve()) for p in json.loads(args[-1])])
        if args[:2] == ("volume", "inspect"):
            return json.dumps(self.volumes[args[-1]])
        if args[:2] == ("container", "inspect"):
            data = self.containers[args[-1]]
            fmt = args[-2]
            if fmt == "{{json .Mounts}}":
                return json.dumps(data["Mounts"])
            if fmt.startswith('{"id":'):
                state = data["State"]
                return json.dumps({"id": data["Id"], "status": state["Status"], "pid": state["Pid"],
                                   "running": state["Running"], "paused": state["Paused"],
                                   "restarting": state["Restarting"], "restart_policy": data["RestartPolicy"]})
            if fmt.startswith('{"name":'):
                labels = data.get("Config", {}).get("Labels", {})
                return json.dumps({"name": data["Name"],
                                   "operation_label": labels.get(own.LABEL),
                                   "component_label": labels.get("io.ai-contained.component")})
            return json.dumps(data)
        if args[:2] == ("container", "rm"):
            self.removed.append(args[-1])
            del self.containers[args[-1]]
            return args[-1]
        raise AssertionError(args)

    def operation(self, phase="staged"):
        ops.private_root(self.root, create=True)
        op = own.Operation(self.root, "python-acquire", self.plan)
        (op.stage / "bundle").mkdir()
        (op.stage / "bundle" / "part").write_bytes(b"partial")
        if phase != "staged":
            op.advance("running")
            if phase != "running":
                op.advance(phase)
        return op

    def stopped(self, op):
        op.cidfile.write_text(CID)
        data = {"Id": CID, "Name": op.record["container"], "RestartPolicy": "no",
                "Config": {"Labels": {own.LABEL: op.record["id"]}},
                "State": {"Status": "exited", "Running": False, "Paused": False,
                          "Restarting": False, "Pid": 0},
                "Mounts": [{"Type": "bind", "Source": str(op.stage / "bundle"),
                            "Destination": "/bundle"}]}
        self.containers[CID] = data
        return data

    def run_clean(self, *, dry=False, ask=lambda p: p, interactive=True, allow_stopped=()):
        return clean.run(self.root, self.query, self.exists, Mock(), ask, self.show,
                         dry_run=dry, interactive=interactive, lock=lock, allow_stopped=allow_stopped)

    def actions(self, allow_stopped=()):
        return clean.plan(self.root, self.query, self.exists, allow_stopped)["actions"]

    def test_preview_and_cleanup_staged_without_resumption(self):
        op = self.operation()
        self.run_clean(dry=True, interactive=False)
        self.assertEqual(self.show.call_args.args[0]["actions"][0]["action"], "remove-stage")
        self.assertTrue(op.stage.exists())
        self.run_clean()
        self.assertFalse(op.stage.exists())
        row = own.records(self.root)[0][0]
        self.assertEqual(row["phase"], "staged")
        self.assertEqual(row["stage_cleanup"], "done")
        self.assertEqual(inventory.inventory(self.root, self.legacy)["blockers"], [])
        self.assertEqual(self.actions(), [])

    def test_failed_container_and_stage_cleanup_preserves_unrelated(self):
        op = self.operation("failed")
        self.stopped(op)
        self.containers["b" * 64] = {"Name": "unrelated", "Mounts": []}
        unrelated = self.root / "stage-12345678"
        unrelated.mkdir()
        self.run_clean()
        self.assertEqual(self.removed, [CID])
        self.assertFalse(op.stage.exists())
        self.assertTrue(unrelated.exists())
        self.assertIn("b" * 64, self.containers)

    def test_same_boot_interrupted_runner_stage_retained(self):
        op = self.operation("running")
        self.stopped(op)
        self.assertEqual(self.run_clean(), 1)
        self.assertFalse(self.show.call_args.args[0]["cleanup_complete"])
        self.assertEqual(self.removed, [CID])
        self.assertTrue(op.stage.exists())
        self.assertEqual(self.actions(), [])
        with patch.object(own, "boot_id", return_value="f" * 8 + "-ffff-ffff-ffff-" + "f" * 12):
            self.run_clean()
        self.assertFalse(op.stage.exists())

    def test_noninteractive_rejection_and_stale_approval(self):
        op = self.operation()
        with self.assertRaises(clean.Error):
            self.run_clean(interactive=False)
        self.query.assert_not_called()
        with self.assertRaises(clean.Error):
            self.run_clean(ask=lambda _: "wrong")
        def changed(phrase):
            (op.stage / "new").write_text("changed")
            return phrase
        with self.assertRaises(clean.Error):
            self.run_clean(ask=changed)
        self.assertTrue(op.stage.exists())

    def test_symlink_hardlink_and_foreign_consumer_block(self):
        op = self.operation()
        outside = self.root.parent / "outside"
        outside.write_text("preserve")
        link = op.stage / "link"
        for make in (lambda: link.symlink_to(outside), lambda: os.link(outside, link)):
            make()
            self.assertEqual(self.actions(), [])
            link.unlink()
        self.containers["b" * 64] = {"Name": "external", "Mounts": [
            {"Type": "bind", "Source": str(self.root), "Destination": "/data"}]}
        self.assertEqual(self.actions(), [])
        self.assertEqual(outside.read_text(), "preserve")

    def test_active_changed_or_unrelated_container_not_removed(self):
        op = self.operation("failed")
        data = self.stopped(op)
        for key, value in (("Id", "b" * 64), ("Name", "other"), ("RestartPolicy", "always"),
                           ("State", dict(data["State"], Running=True)),
                           ("Mounts", data["Mounts"] + [{"Type":"volume","Source":"user-data"}])):
            original = self.containers[CID]
            self.containers[CID] = dict(data, **{key:value})
            self.assertEqual(self.actions(), [])
            self.containers[CID] = original
        self.assertEqual(self.removed, [])

    def test_no_publication_reconciliation_or_historical_slot_deletion(self):
        def runner(*args):
            bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
            (bundle / "wheels" / NAME).write_bytes(WHEEL)
        with patch.object(own.Operation, "published", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ops.acquire(self.root, lambda:self.plan, lambda p:p, Mock(),
                            interactive=True, runner=runner, lock=lock)
        row = own.records(self.root)[0][0]
        self.assertEqual(row["observation"], "publication-pending")
        self.assertEqual(self.actions(), [])
        self.assertEqual(row["phase"], "returned")
        self.assertTrue((self.root / row["slot"] / "acquisition.json").exists())

    def test_interrupted_cleanup_can_only_finish_cleanup(self):
        op = self.operation()
        row = own.records(self.root)[0][0]
        own.mark_stage_cleanup(self.root, row, "started")
        import shutil
        shutil.rmtree(op.stage)
        self.assertEqual(self.actions()[0]["action"], "finish-stage-cleanup")
        self.run_clean()
        row = own.records(self.root)[0][0]
        self.assertEqual((row["phase"], row["stage_cleanup"]), ("staged", "done"))

    def test_corrupt_record_and_changed_inode_retained(self):
        op = self.operation()
        op.stage.rename(op.stage.with_name("unrelated"))
        op.stage.mkdir()
        self.assertEqual(self.actions(), [])
        op.path.write_text("{}")
        self.assertEqual(self.actions(), [])

    def test_known_failure_recorded_without_publishing(self):
        with self.assertRaises(own.RunnerFailed):
            ops.acquire(self.root, lambda:self.plan, lambda p:p, Mock(), interactive=True,
                        runner=Mock(side_effect=own.RunnerFailed("failure")), lock=lock)
        row = own.records(self.root)[0][0]
        self.assertEqual(row["phase"], "failed")
        self.run_clean()
        self.assertFalse((self.root / row["stage"]).exists())
        self.assertFalse((self.root / row["slot"]).exists())

    def test_published_build_context_only(self):
        def acquire_runner(*args):
            bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
            (bundle / "wheels" / NAME).write_bytes(WHEEL)
        ops.acquire(self.root, lambda:self.plan, lambda p:p, Mock(),
                    interactive=True, runner=acquire_runner, lock=lock)
        build = ops.build_plan(self.root, self.plan)
        base = self.plan["review"]["base"]["image_id"]
        state = {}
        image = "c" * 64
        def query(*args):
            if args[-2] == "{{json .Config}}":
                config = {"User": "1001:0"}
                if args[-1] != base:
                    config["Labels"] = {"io.ai-contained.component": "execution",
                                        "io.ai-contained.package-plan": build["plan_sha256"],
                                        own.LABEL: state["label"]}
                return json.dumps(config)
            return image + " linux amd64 []"
        def runner(*args):
            state["label"] = args[args.index("--label") + 1].split("=", 1)[1]
            Path(args[args.index("--iidfile") + 1]).write_text(image)
        ops.build(self.root, lambda:self.plan, lambda p:p, Mock(), query, lambda _:False,
                  interactive=True, runner=runner, lock=lock)
        slot = self.root / self.plan["plan_sha256"]
        before = (slot / "build.json").read_bytes()
        (slot / "build.json").write_text("{}")
        self.assertEqual(self.actions(), [])
        self.assertEqual(self.run_clean(), 1)
        (slot / "build.json").write_bytes(before)
        self.run_clean()
        self.assertEqual((slot / "build.json").read_bytes(), before)
        self.assertTrue((slot / "bundle").is_dir())
        self.assertEqual(inventory.inventory(self.root, self.legacy)["blockers"], [])
        row = next(r for r in own.records(self.root)[0] if r["kind"] == "python-build")
        self.assertEqual(row["phase"], "published")
        self.assertEqual(row["stage_cleanup"], "done")
        self.assertFalse((self.root / row["stage"]).exists())
        self.assertEqual(self.removed, [])


    def test_bind_backed_named_volume_consumer_blocks_stage_cleanup(self):
        op = self.operation()
        volume_name = "external-cache"
        self.volumes[volume_name] = {"name": volume_name, "driver": "local",
                                     "options": {"type": "none", "o": "bind", "device": str(op.stage)}}
        self.containers["b" * 64] = {"Name": "unrelated", "Mounts": [
            {"Type": "volume", "Name": volume_name, "Source": str(self.root.parent / "volume-storage"),
             "Destination": "/data"}]}
        self.assertEqual(self.actions(), [])
        self.assertEqual(self.run_clean(), 1)
        self.assertTrue(op.stage.exists())
        self.volumes[volume_name]["options"] = {}
        self.assertEqual(self.run_clean(), 0)
        self.assertFalse(op.stage.exists())
        self.assertIn("b" * 64, self.containers)

    def test_unbound_or_early_cid_is_not_deletion_authority(self):
        op = self.operation()
        self.stopped(op)
        self.assertEqual(self.actions(), [])
        self.assertEqual(self.run_clean(), 1)
        self.assertTrue(op.stage.exists())
        self.assertIn(CID, self.containers)

    def test_cleanup_lock_contention_refuses_before_host_observation(self):
        from contextlib import contextmanager
        @contextmanager
        def busy():
            raise clean.Error("lock busy")
            yield
        host = Mock()
        with self.assertRaises(clean.Error):
            clean.run(self.root, self.query, self.exists, host, Mock(), Mock(),
                      dry_run=True, interactive=False, lock=busy)
        host.assert_not_called()
        self.query.assert_not_called()


    def external(self, name="davincibox", cid="b" * 64):
        data = {"Id": cid, "Name": name, "RestartPolicy": "no",
                "Config": {"Labels": {}},
                "State": {"Status": "exited", "Pid": 0, "Running": False,
                          "Paused": False, "Restarting": False},
                "Mounts": [{"Type": "bind", "Source": "/", "Destination": "/run/host"},
                           {"Type": "bind", "Source": str(self.root.parent), "Destination": "/tmp"}]}
        self.containers[cid] = data
        return data

    def test_stopped_external_exception_allows_only_owned_removal(self):
        op = self.operation("failed")
        self.stopped(op)
        external = self.external()
        cid = external["Id"]
        self.assertEqual([a["action"] for a in self.actions()], ["remove-stopped-container"])
        actions = self.actions([cid])
        self.assertEqual([a["action"] for a in actions], ["remove-stopped-container", "remove-stage"])
        item = actions[1]["approved_stopped_consumers"][0]
        self.assertEqual(item["container_id"], cid)
        self.assertEqual(item["container_name"], "davincibox")
        self.assertEqual(len(item["overlapping_sources"]), 2)
        self.assertEqual(self.run_clean(allow_stopped=[cid]), 0)
        self.assertEqual(self.removed, [CID])
        self.assertFalse(op.stage.exists())
        self.assertEqual(self.containers[cid], external)
        self.assertEqual(self.actions([cid]), [])

    def test_external_exception_rejects_active_restart_and_project(self):
        op = self.operation()
        ext = self.external()
        cid = ext["Id"]
        for key, value in (("Running", True), ("Paused", True), ("Restarting", True),
                           ("Pid", 42), ("Status", "running")):
            state = ext["State"].copy()
            ext["State"][key] = value
            self.assertEqual(self.actions([cid]), [])
            ext["State"] = state
        ext["RestartPolicy"] = "always"
        self.assertEqual(self.actions([cid]), [])
        ext["RestartPolicy"] = "no"
        ext["Name"] = "ai-contained-foreign"
        self.assertEqual(self.actions([cid]), [])
        ext["Name"] = "renamed"
        ext["Config"]["Labels"][own.LABEL] = "owner"
        self.assertEqual(self.actions([cid]), [])
        self.assertTrue(op.stage.exists())
        self.assertEqual(self.removed, [])

    def test_exception_is_exact_and_does_not_exempt_other_consumers(self):
        op = self.operation()
        ext = self.external()
        cid = ext["Id"]
        self.assertEqual(self.actions(["c" * 64]), [])
        for invalid in ([cid[:12]], [cid, cid], ["davincibox"]):
            with self.assertRaises(clean.Error):
                self.actions(invalid)
        self.external(name="other", cid="c" * 64)
        self.assertEqual(self.actions([cid]), [])
        self.assertEqual(len(self.actions([cid, "c" * 64])), 1)
        self.assertTrue(op.stage.exists())

    def test_stopped_consumer_changes_after_approval(self):
        op = self.operation()
        ext = self.external()
        def restart(phrase):
            ext["State"]["Running"] = True
            return phrase
        with self.assertRaises(clean.Error):
            self.run_clean(allow_stopped=[ext["Id"]], ask=restart)
        self.assertTrue(op.stage.exists())
        self.assertEqual(self.removed, [])

    def test_stopped_consumer_changes_after_cleanup_intent(self):
        op = self.operation()
        ext = self.external()
        original = own.mark_stage_cleanup
        def change(*args):
            result = original(*args)
            ext["RestartPolicy"] = "always"
            return result
        with patch.object(own, "mark_stage_cleanup", side_effect=change):
            with self.assertRaises(clean.Error):
                self.run_clean(allow_stopped=[ext["Id"]])
        self.assertTrue(op.stage.exists())
        self.assertEqual(self.removed, [])

    def test_exception_cannot_override_tree_safety(self):
        op = self.operation()
        ext = self.external()
        (op.stage / "link").symlink_to("/")
        self.assertEqual(self.actions([ext["Id"]]), [])
        self.assertTrue(op.stage.exists())


if __name__ == "__main__":
    unittest.main()
