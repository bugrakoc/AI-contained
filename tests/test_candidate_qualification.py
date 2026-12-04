# SPDX-License-Identifier: GPL-3.0-only
import copy
from contextlib import nullcontext
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from lifecycle import candidate_qualification as q, package_operations as ops

CID = "a" * 64
IMAGE = "b" * 64
ID = "c" * 32
NAME = q.PREFIX + ID


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.messages = []
        self.present = False
        self.started = False
        self.code = 0
        self.value = ops.seal({
            "candidate": {"image_id": IMAGE, "ecosystem": "python",
                          "build_plan_sha256": "d" * 64},
            "probe_sha256": q.probe_hash(), "lock": [],
            "scope": "fixture", "activation_authorized": False})

    def current(self):
        return copy.deepcopy(self.value)

    def item(self):
        return {"Id": CID, "Name": NAME, "Image": IMAGE,
                "Config": {"Labels": {q.LABEL: ID}, "User": "1001:0"},
                "Mounts": [{"Type": "tmpfs", "Destination": "/home/user"}],
                "HostConfig": {"NetworkMode": "none", "Privileged": False,
                               "ReadonlyRootfs": True, "SecurityOpt": ["no-new-privileges"],
                               "Memory": 2 * 1024**3, "MemorySwap": 2 * 1024**3,
                               "PidsLimit": 128, "RestartPolicy": {"Name": "no"}},
                "ProcessLabel": "system_u:system_r:container_t:s0:c1,c2",
                "EffectiveCaps": [], "BoundingCaps": [],
                "State": {"Status": "exited" if self.started else "configured",
                          "Running": False, "ExitCode": self.code}}

    def podman(self, *args):
        self.calls.append(args)
        if args[0] == "create":
            self.assertIn(IMAGE, args)
            self.assertNotIn("--volume", args)
            self.assertIn("--network=none", args)
            self.assertIn("--image-volume=ignore", args)
            self.assertIn("--pull=never", args)
            self.present = True
            return CID
        if args == ("container", "inspect", CID):
            return json.dumps([self.item()])
        if args in (("rm", CID), ("rm", "--force", CID)):
            self.present = False
            return CID
        self.fail("Unexpected Podman command")

    def runner(self, cid):
        self.assertEqual(cid, CID)
        self.started = True
        return self.code

    def run_q(self, *, apply=True, ask=lambda phrase: phrase, interactive=True,
              current=None, runner=None):
        return q.run(current or self.current, self.podman,
                     lambda name: self.present, ask, self.messages.append,
                     apply=apply, interactive=interactive, lock=nullcontext,
                     runner=runner or self.runner, nonce=lambda _: ID)

    def terminal(self):
        return self.messages[-1]

    def test_plan_checks_only_selected_candidate(self):
        request = {"schema": 1, "ecosystem": "python",
                   "packages": [{"name": "humanize", "version": "4.17.0"}]}
        locked = [{"name": "humanize", "version": "4.17.0", "sha256": "a" * 64}]
        acquisition = ops.seal({"review": {"request": request, "lock": locked}})
        slot = acquisition["plan_sha256"]
        build = ops.seal({"acquisition": acquisition})
        summary = {"id": slot, "kind": "python", "image_id": IMAGE, "candidate": "fixture",
                   "build_plan_sha256": build["plan_sha256"], "build_record": "verified",
                   "bundle_integrity": "disposed-verified-receipt"}
        root = Path("/fixture")
        with patch.object(ops, "private_root"), \
             patch.object(q.cache_inventory, "acquisition", return_value=summary) as selected, \
             patch.object(q.cache_inventory, "inventory", side_effect=AssertionError("whole cache scan")), \
             patch.object(q.cache_ownership, "records", return_value=([], ["Unresolved owned operation: unrelated"])), \
             patch.object(q.candidate_review, "reviewed_base", return_value=("base", {})), \
             patch.object(q.candidate_review, "inspect_candidate", return_value="published-journal"), \
             patch.object(q.cache_inventory, "record", side_effect=[
                 {"output_image_id": IMAGE, "plan": build}, {"plan": acquisition}]):
            result = q.plan(slot, root, self.podman)
            selected.assert_called_once_with(root / slot)
            self.assertEqual(result["lock"], locked)
            self.assertEqual(result["candidate"]["image_id"], IMAGE)
            self.assertNotIn("transaction", result)
            self.assertFalse(result["activation_authorized"])

    def test_preview_has_no_side_effects(self):
        self.assertEqual(self.run_q(apply=False), 0)
        self.assertEqual(self.calls, [])

    def test_cancel_and_noninteractive_no_side_effects(self):
        for interactive, ask in ((True, lambda _: "no"), (False, lambda p: p)):
            with self.assertRaises(q.Error):
                self.run_q(interactive=interactive, ask=ask)
            self.assertEqual(self.calls, [])

    def test_plan_drift_after_approval(self):
        def change(phrase):
            self.value = ops.seal({"changed": True})
            return phrase
        with self.assertRaises(q.Error):
            self.run_q(ask=change)

    def test_success_exact_cleanup_and_receipt(self):
        self.assertEqual(self.run_q(), 0)
        self.assertEqual(self.calls[-1], ("rm", CID))
        self.assertFalse(self.present)
        receipt = self.terminal()
        self.assertEqual(receipt["outcome"], "passed")
        self.assertEqual(receipt["image_id"], IMAGE)
        self.assertIs(receipt["activation_authorized"], False)
        self.assertIs(receipt["runtime_validated"], False)
        self.assertIs(receipt["independent_attestation"], False)
        self.assertNotIn("receipt_sha256", receipt)
        self.assertNotIn("attempt", receipt)

    def test_failed_probe_records_failure_not_pass(self):
        self.code = 7
        self.assertEqual(self.run_q(), 1)
        self.assertEqual(self.terminal()["outcome"], "failed")
        self.assertFalse(self.present)

    def test_interrupted_probe_cleans_exact_disposable_and_retry_works(self):
        def interrupt(_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_q(runner=interrupt)
        self.assertFalse(self.present)
        self.assertIn(("rm", CID), self.calls)
        self.assertEqual(self.run_q(), 0)

    def test_unverified_exit_cleans_exact_disposable_without_pass(self):
        def mismatch(cid):
            self.started = True
            return 3
        with self.assertRaises(q.Error):
            self.run_q(runner=mismatch)
        self.assertFalse(self.present)
        self.assertNotIn("outcome", self.messages[-1])

    def test_running_interrupted_container_removed_by_exact_id(self):
        original = self.item
        def active():
            row = original()
            if self.started:
                row["State"] = {"Status": "running", "Running": True}
            return row
        def interrupt(_):
            self.started = True
            raise KeyboardInterrupt()
        with patch.object(self, "item", side_effect=active):
            with self.assertRaises(KeyboardInterrupt):
                self.run_q(runner=interrupt)
        self.assertIn(("rm", "--force", CID), self.calls)
        self.assertFalse(self.present)

    def test_unknown_mount_or_network_prevents_start(self):
        original = self.item
        for field, value in (("Mounts", [{"Type": "bind", "Destination": "/home/user"}]),
                             ("HostConfig", {"NetworkMode": "host", "Privileged": False,
                                             "ReadonlyRootfs": True, "SecurityOpt": ["no-new-privileges"]}),
                             ("ProcessLabel", "")):
            with self.subTest(field=field):
                with patch.object(self, "item", side_effect=lambda: dict(original(), **{field: value})):
                    with self.assertRaises(q.Error):
                        q.inspect(self.podman, CID, NAME, IMAGE, ID)

    def test_foreign_container_not_removed_after_policy_failure(self):
        original = self.item
        with patch.object(self, "item", side_effect=lambda: dict(original(), Name="foreign")):
            with self.assertRaises(q.Error):
                self.run_q()
        self.assertTrue(self.present)
        self.assertFalse(self.started)
        self.assertFalse(any(call[0] == "rm" for call in self.calls))

    def test_short_confirmation_expiry(self):
        self.assertEqual(self.run_q(), 0)
        self.assertEqual(self.messages[0]["approval_phrase"], "QUALIFY")
        self.calls.clear()
        with self.assertRaises(q.Error):
            q.run(self.current, self.podman, lambda _: False,
                  lambda p: p, self.messages.append, apply=True,
                  interactive=True, lock=nullcontext, clock=iter((0, 601)).__next__)
        self.assertEqual(self.calls, [])

    def test_failed_removal_does_not_publish_receipt(self):
        original = self.podman
        def failed(*args):
            if args == ("rm", CID):
                raise q.Error("rm failed")
            return original(*args)
        with patch.object(self, "podman", side_effect=failed):
            with self.assertRaises(q.Error):
                self.run_q()
        self.assertTrue(self.present)
        self.assertNotIn("outcome", self.messages[-1])


if __name__ == "__main__":
    unittest.main()
