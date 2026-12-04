# SPDX-License-Identifier: GPL-3.0-only
import copy
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lifecycle import candidate_qualification as q, package_operations as ops
from lifecycle import migration_registry as registry

CID = "a" * 64
IMAGE = "b" * 64
ID = "c" * 32
NAME = q.PREFIX + ID


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "qualifications"
        self.calls = []
        self.messages = []
        self.present = False
        self.started = False
        self.code = 0
        self.value = ops.seal({
            "candidate": {"image_id": IMAGE, "ecosystem": "python",
                          "build_plan_sha256": "d" * 64},
            "sources": q.source_hashes(), "lock": [],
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
            self.assertTrue((self.root / ID / "intent.json").exists())
            self.assertIn(IMAGE, args)
            self.assertNotIn("--volume", args)
            self.assertIn("--network=none", args)
            self.assertIn("--image-volume=ignore", args)
            self.assertIn("--pull=never", args)
            self.present = True
            return CID
        if args == ("container", "inspect", CID):
            return json.dumps([self.item()])
        if args == ("rm", CID):
            self.present = False
            return CID
        self.fail("Unexpected Podman command")

    def runner(self, cid):
        self.assertEqual(cid, CID)
        self.assertTrue((self.root / ID / "container.json").exists())
        self.started = True
        return self.code

    def run_q(self, *, apply=True, ask=lambda phrase: phrase, interactive=True,
              current=None, runner=None):
        return q.run(current or self.current, self.root, self.podman,
                     lambda name: self.present, ask, self.messages.append,
                     apply=apply, interactive=interactive, lock=nullcontext,
                     runner=runner or self.runner, nonce=lambda _: ID)

    def terminal(self):
        return registry.read(self.root / ID / "terminal.json")

    def test_preview_has_no_side_effects(self):
        self.assertEqual(self.run_q(apply=False), 0)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.root.exists())

    def test_cancel_and_noninteractive_no_side_effects(self):
        for interactive, ask in ((True, lambda _: "no"), (False, lambda p: p)):
            with self.assertRaises(q.Error):
                self.run_q(interactive=interactive, ask=ask)
            self.assertFalse(self.root.exists())
            self.assertEqual(self.calls, [])

    def test_plan_drift_after_approval(self):
        def change(phrase):
            self.value = ops.seal({"changed": True})
            return phrase
        with self.assertRaises(q.Error):
            self.run_q(ask=change)
        self.assertFalse(self.root.exists())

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
        self.assertEqual(receipt["plan_sha256"], self.value["plan_sha256"])

    def test_failed_probe_records_failure_not_pass(self):
        self.code = 7
        self.assertEqual(self.run_q(), 1)
        self.assertEqual(self.terminal()["outcome"], "failed")
        self.assertFalse(self.present)

    def test_interrupted_probe_retains_attempt_without_forced_removal(self):
        def interrupt(_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_q(runner=interrupt)
        self.assertTrue(self.present)
        self.assertFalse((self.root / ID / "terminal.json").exists())
        self.assertNotIn(("rm", CID), self.calls)

    def test_unverified_exit_no_cleanup_or_receipt(self):
        def mismatch(cid):
            self.started = True
            return 3
        with self.assertRaises(q.Error):
            self.run_q(runner=mismatch)
        self.assertTrue(self.present)
        self.assertFalse((self.root / ID / "terminal.json").exists())

    def test_drift_before_start_retains_container(self):
        def changed():
            if self.present:
                return ops.seal({"changed": True})
            return self.current()
        with self.assertRaises(q.Error):
            self.run_q(current=changed)
        self.assertFalse(self.started)
        self.assertTrue(self.present)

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

    def test_unresolved_previous_attempt_blocks_new_attempt(self):
        self.root.mkdir(mode=0o700)
        (self.root / ("e" * 32)).mkdir(mode=0o700)
        with self.assertRaises(q.Error):
            self.run_q()
        self.assertEqual(self.calls, [])

    def test_terminal_history_checks_identity_and_digest(self):
        self.assertEqual(self.run_q(), 0)
        q.verify_history(self.root, lambda _: False)
        with self.assertRaises(q.Error):
            q.verify_history(self.root, lambda _: True)
        path = self.root / ID / "terminal.json"
        old = self.terminal()
        registry.replace(path, old, dict(old, outcome="failed"))
        with self.assertRaises(q.Error):
            q.verify_history(self.root, lambda _: False)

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
        self.assertFalse((self.root / ID / "terminal.json").exists())


if __name__ == "__main__":
    unittest.main()
