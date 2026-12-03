# SPDX-License-Identifier: GPL-3.0-only
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import cache_ownership as own, cache_recovery as recovery
from lifecycle import cache_inventory as inventory, package_operations as ops
from lifecycle import package_apt_operations as apt
from test_package_operations import plan, lock, WHEEL, NAME, evidence, observed
from test_package_apt_operations import value

CID = "a" * 64


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "ai-contained" / "packages-v1"
        self.legacy = Path(tmp.name) / "historical"
        self.plan = plan()
        self.show = Mock()
        self.query = Mock(side_effect=AssertionError("unexpected Podman call"))
        self.exists = Mock(side_effect=AssertionError("unexpected Podman existence query"))

    def acquire(self, runner):
        ops.acquire(self.root, lambda: self.plan, lambda p: p, Mock(),
                    interactive=True, runner=runner, lock=lock)

    def operation(self):
        rows, _ = own.records(self.root)
        return rows[0]

    def run_recovery(self, operation_id, *, ask=lambda p: p, interactive=True, apply=True):
        return recovery.run(self.root, operation_id, self.query, self.exists, Mock(),
                            ask, self.show, interactive=interactive, apply=apply, lock=lock)

    def renamed(self):
        def runner(*args):
            bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
            (bundle / "wheels" / NAME).write_bytes(WHEEL)
        with patch.object(own.Operation, "published", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.acquire(runner)
        return self.operation()

    def interrupted(self):
        def runner(*args):
            Path(args[args.index("--cidfile") + 1]).write_text(CID)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.acquire(runner)
        row = self.operation()
        stage = self.root / row["stage"]
        data = {"Id": CID, "Name": row["container"],
                "Config": {"Labels": {own.LABEL: row["id"]}},
                "State": {"Status": "exited", "Running": False, "Paused": False,
                          "Restarting": False, "Pid": 0},
                "Mounts": [{"Type": "bind", "Source": str(stage / "bundle"),
                            "Destination": "/bundle"}]}
        self.query = Mock(return_value=json.dumps(data))
        self.exists = Mock(return_value=True)
        return row, data

    def test_readonly_preview_and_reconcile_rename_window(self):
        row = self.renamed()
        slot = self.root / row["slot"]
        before = {p.relative_to(slot): p.read_bytes() for p in slot.rglob("*") if p.is_file()}
        self.run_recovery(row["id"], interactive=False, apply=False)
        reviewed = self.show.call_args.args[0]
        self.assertEqual(reviewed["action"], "reconcile-publication")
        self.assertEqual(self.operation()["phase"], "returned")
        self.run_recovery(row["id"])
        self.assertEqual(self.operation()["phase"], "published")
        self.assertEqual(inventory.inventory(self.root, self.legacy)["blockers"], [])
        self.assertEqual(before, {p.relative_to(slot): p.read_bytes() for p in slot.rglob("*") if p.is_file()})
        self.query.assert_not_called()

    def test_approval_required_and_noninteractive_does_not_observe(self):
        row = self.renamed()
        with self.assertRaises(recovery.Error):
            self.run_recovery(row["id"], interactive=False)
        with self.assertRaises(recovery.Error):
            self.run_recovery(row["id"], ask=lambda _: "wrong")
        self.assertEqual(self.operation()["phase"], "returned")

    def test_corrupted_publication_never_reconciled(self):
        row = self.renamed()
        (self.root / row["slot"] / "bundle" / "wheels" / NAME).write_bytes(b"wrong")
        with self.assertRaises(recovery.Error):
            self.run_recovery(row["id"])
        self.assertEqual(self.operation()["phase"], "returned")

    def test_exact_stopped_container_removal_only(self):
        row, data = self.interrupted()
        removed = []
        def query(*args):
            if args == ("container", "inspect", "--format", "{{json .}}", CID):
                return json.dumps(data)
            self.assertEqual(args, ("container", "rm", CID))
            removed.append(CID)
            return CID
        self.query = Mock(side_effect=query)
        self.exists = Mock(side_effect=lambda kind, name: not removed)
        self.run_recovery(row["id"])
        self.assertEqual(removed, [CID])
        self.assertTrue((self.root / row["stage"]).is_dir())
        self.assertEqual(self.operation()["phase"], "running")
        self.assertTrue(self.show.call_args.args[0]["further_recovery_required"])

    def test_active_or_changed_identity_or_mount_refused(self):
        row, data = self.interrupted()
        for changed in (
            dict(data, Id="b" * 64),
            dict(data, Name="unrelated"),
            dict(data, Config={"Labels": {own.LABEL: "b" * 32}}),
            dict(data, State=dict(data["State"], Running=True, Status="running")),
            dict(data, Mounts=data["Mounts"] + [{"Type": "volume", "Source": "user-data",
                                                "Destination": "/data"}]),
        ):
            with self.subTest(changed=changed):
                self.query.return_value = json.dumps(changed)
                self.assertIsNone(recovery.plan(self.root, row["id"], self.query, self.exists)["action"])
        self.assertTrue(all(call.args[1] == "inspect" for call in self.query.call_args_list))

    def test_stale_approval_refused(self):
        row, data = self.interrupted()
        def ask(phrase):
            data["State"]["Status"] = "running"
            data["State"]["Running"] = True
            self.query.return_value = json.dumps(data)
            return phrase
        with self.assertRaises(recovery.Error):
            self.run_recovery(row["id"], ask=ask)
        self.assertTrue(all(call.args[1] == "inspect" for call in self.query.call_args_list))

    def test_absent_container_not_proof_of_quiescence(self):
        row, _ = self.interrupted()
        self.exists.return_value = False
        reviewed = recovery.plan(self.root, row["id"], self.query, self.exists)
        self.assertIsNone(reviewed["action"])
        self.query.assert_not_called()

    def test_unrecorded_stage_and_traversal_refused(self):
        ops.private_root(self.root, create=True)
        (self.root / "stage-12345678").mkdir(mode=0o700)
        for operation_id in ("../outside", "a" * 32):
            with self.assertRaises(recovery.Error):
                self.run_recovery(operation_id)
        self.query.assert_not_called()

    def test_resolution_publication_reconciled(self):
        proposal = apt.resolution_plan(value()["request"], evidence(), observed())
        def runner(*args):
            bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
            (bundle / "review.json").write_text(json.dumps(value()))
        with patch.object(own.Operation, "published", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                apt.resolve(self.root, lambda: proposal, lambda p: p, Mock(),
                            interactive=True, runner=runner, lock=lock)
        row = self.operation()
        self.run_recovery(row["id"])
        self.assertEqual(self.operation()["phase"], "published")
        self.assertEqual(inventory.inventory(self.root, self.legacy)["blockers"], [])

    def interrupted_build(self):
        def acquire_runner(*args):
            bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
            (bundle / "wheels" / NAME).write_bytes(WHEEL)
        self.acquire(acquire_runner)
        build = ops.build_plan(self.root, self.plan)
        base = self.plan["review"]["base"]["image_id"]
        state = {"label": None}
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
        self.query = Mock(side_effect=query)
        with patch.object(own.Operation, "published", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ops.build(self.root, lambda: self.plan, lambda p: p, Mock(),
                          self.query, lambda _: False, interactive=True, runner=runner, lock=lock)
        rows, _ = own.records(self.root)
        row = next(x for x in rows if x["kind"] == "python-build")
        return row, state

    def test_build_publication_requires_immutable_label_and_receipt(self):
        row, state = self.interrupted_build()
        correct = state["label"]
        state["label"] = "d" * 32
        with self.assertRaises(recovery.Error):
            self.run_recovery(row["id"])
        self.assertEqual(recovery.find(self.root, row["id"])["phase"], "returned")
        state["label"] = correct
        self.run_recovery(row["id"])
        self.assertEqual(recovery.find(self.root, row["id"])["phase"], "published")
        self.assertEqual(inventory.inventory(self.root, self.legacy)["blockers"], [])

    def test_published_operation_and_receipt_must_agree(self):
        row, _ = self.interrupted_build()
        self.run_recovery(row["id"])
        path = self.root / row["slot"] / "build.json"
        receipt = json.loads(path.read_text())
        receipt["output_image_id"] = "d" * 64
        path.write_text(json.dumps(receipt))
        report = inventory.inventory(self.root, self.legacy)
        self.assertEqual(report["slots"][0]["build_record"], "verified")
        self.assertIn("Published operation and receipt differ: " + row["id"], report["blockers"])


if __name__ == "__main__":
    unittest.main()
