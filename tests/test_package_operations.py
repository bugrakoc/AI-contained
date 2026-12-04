# SPDX-License-Identifier: GPL-3.0-only
"""Adversarial M3.4 tests using disposable files and injected Podman adapters."""
import copy
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import adoption_preview, migration_transaction as tx, package_review as review
from lifecycle import package_operations as ops, package_cli

WHEEL = b"synthetic wheel bytes; not a real package"
DIGEST = hashlib.sha256(WHEEL).hexdigest()
NAME = "example_addon-1.0-py3-none-any.whl"
IMAGE = "a" * 64


def request():
    return {"schema": 1, "ecosystem": "python",
            "packages": [{"name": "example_addon", "version": "1.0"}]}


def locked():
    return {"schema": 1, "request": request(),
            "lock": [{"name": "example-addon", "version": "1.0", "sha256": DIGEST}]}


def evidence():
    image, digest = adoption_preview.REVIEWED["execution"]
    return {"local_execution_identity_matches": True, "components": {
        "execution": {"image_id": image, "plan_sha256": digest, "platform": "linux/amd64"}}}


def observed():
    return {"single_healthy_deployment": True, "permitted_role": "new",
            "transaction_integrity": "verified", "guard_integrity": "verified",
            "detected_healthy_role": "new", "observation_errors": [],
            "transaction": {"reference": "fixture", "completed": list(tx.STEPS),
                            "activated": True, "rolled_back": False, "pending": None}}


def plan():
    return ops.acquisition_plan(locked(), evidence(), observed())


@contextmanager
def lock():
    yield


class RequestTests(unittest.TestCase):
    def test_normalization_and_digest(self):
        result = review.request_report(request())
        self.assertEqual(result["request"]["packages"][0]["name"], "example-addon")
        self.assertFalse(result["acquisition_authorized"])
        self.assertFalse(result["build_authorized"])
        self.assertFalse(result["activation_authorized"])
        value = request()
        value["packages"][0]["name"] = "example-addon"
        self.assertEqual(result, review.request_report(value))

    def test_invalid_requests(self):
        for bad in ("--index-url", "https://example.org/p", "../package", "a/b",
                    "a;id", "a\nb", "a[extra]", "a@host", "a==1", "a b"):
            with self.subTest(bad=bad):
                value = request()
                value["packages"][0]["name"] = bad
                with self.assertRaises(ops.Error):
                    review.request_report(value)

    def test_invalid_schema_and_options(self):
        for value in (dict(request(), schema=True), dict(request(), ecosystem="npm"),
                      dict(request(), packages=[]), dict(request(), args=["--user"]),
                      dict(request(), packages=request()["packages"] * 33),
                      dict(request(), packages=[{"name": "x", "version": "1;id"}]),
                      dict(request(), packages=[{"name": "x", "version": ">=1"}])):
            with self.subTest(value=value), self.assertRaises(ops.Error):
                review.request_report(value)

    def test_duplicate_normalized_name(self):
        value = request()
        value["packages"].append({"name": "example-addon", "version": None})
        with self.assertRaises(ops.Error):
            review.request_report(value)

    def test_strict_json(self):
        for raw in (b'{"schema":1,"schema":1}', b'{"x":NaN}', b'\xff',
                    b' ' * (review.MAX_INPUT + 1), b'[' * 2000 + b']' * 2000):
            with self.subTest(raw=raw[:30]), self.assertRaises(ops.Error):
                review.decode(io.BytesIO(raw))

    def test_lock_drift(self):
        for key, val in (("name", "other"), ("version", "1.1"), ("sha256", "not-a-hash")):
            value = locked()
            value["lock"][0][key] = val
            with self.subTest(key=key), self.assertRaises(ops.Error):
                review.parse_review(value)
        value = locked()
        value["lock"].append(dict(value["lock"][0], name="another"))
        with self.assertRaises(ops.Error):
            review.parse_review(value)

    def test_plan_identity_changes(self):
        initial = plan()
        value = locked()
        value["lock"][0]["sha256"] = "b" * 64
        self.assertNotEqual(initial, ops.acquisition_plan(value, evidence(), observed()))
        other = observed()
        other["transaction"]["reference"] = "other"
        self.assertNotEqual(initial, ops.acquisition_plan(locked(), evidence(), other))
        self.assertFalse(initial["activation_authorized"])

    def test_unhealthy_or_unverified_base(self):
        for key, val in (("guard_integrity", "failed"), ("permitted_role", "legacy"),
                         ("single_healthy_deployment", False), ("transaction_integrity", "failed")):
            with self.subTest(key=key), self.assertRaises(ops.Error):
                ops.acquisition_plan(locked(), evidence(), dict(observed(), **{key: val}))
        bad = evidence()
        bad["components"]["execution"]["image_id"] = IMAGE
        with self.assertRaises(ops.Error):
            ops.acquisition_plan(locked(), bad, observed())

    def test_apt_review_only(self):
        value = locked()
        value["request"]["ecosystem"] = "apt"
        value["request"]["packages"][0]["name"] = "example-addon"
        self.assertFalse(review.plan_report(value, evidence())["acquisition_authorized"])
        with self.assertRaises(ops.Error):
            ops.acquisition_plan(value, evidence(), observed())

    def test_cli_noninteractive_refusal_before_observation(self):
        unexpected = Mock(side_effect=AssertionError("must not query"))
        for operation in ("acquire", "build"):
            with self.assertRaises(ops.Error):
                package_cli.run(operation, Path("/nonexistent"), Path("/nonexistent"),
                                host_check=unexpected, query=unexpected, podman=unexpected,
                                exists=unexpected, interactive=False, ask=unexpected, show=unexpected)
        unexpected.assert_not_called()


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "ai-contained" / "packages-v1"
        self.plan = plan()
        self.show = Mock()
        self.calls = []

    def acquire_runner(self, *args):
        self.calls.append(args)
        volume = args[args.index("--volume") + 1]
        bundle = Path(volume.split(":/bundle:")[0])
        (bundle / "wheels" / NAME).write_bytes(WHEEL)

    def acquire(self, **kwargs):
        opts = dict(interactive=True, runner=self.acquire_runner, lock=lock)
        opts.update(kwargs)
        ops.acquire(self.root, lambda: copy.deepcopy(self.plan), lambda phrase: phrase, self.show, **opts)

    def test_request_file_link_and_permissions(self):
        path = Path(self.tmp.name) / "request.json"
        path.write_text(json.dumps(request()))
        self.assertEqual(ops.read_review(path), request())
        link = path.with_name("link")
        link.symlink_to(path)
        with self.assertRaises(ops.Error):
            ops.read_review(link)
        path.chmod(0o666)
        with self.assertRaises(ops.Error):
            ops.read_review(path)

    def test_no_approval_no_files_or_commands(self):
        runner = Mock()
        for interactive in (False, True):
            with self.assertRaises(ops.Error):
                ops.acquire(self.root, lambda: self.plan, lambda _: "wrong", self.show,
                            interactive=interactive, runner=runner, lock=lock)
        runner.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_expiry_and_cancelled_confirmation(self):
        with self.assertRaises(ops.Error):
            ops.approve(self.plan, "ACQUIRE-PACKAGES", lambda p: p, self.show,
                        interactive=True, clock=Mock(side_effect=[0, 601]))
        old_phrase = "ACQUIRE-PACKAGES " + self.plan["plan_sha256"] + " first"
        with self.assertRaises(ops.Error):
            ops.approve(self.plan, "ACQUIRE-PACKAGES", lambda _: old_phrase, self.show,
                        interactive=True)
        ops.approve(self.plan, "ACQUIRE-PACKAGES", lambda p: p, self.show, interactive=True)
        self.assertEqual(self.show.call_args.args[0]["approval_phrase"], "ACQUIRE-PACKAGES")
        self.assertEqual(self.show.call_args.args[0]["plan"], self.plan)

    def test_drift_under_lock(self):
        runner = Mock()
        changed = dict(self.plan, transaction={"reference": "different"})
        with self.assertRaises(ops.Error):
            ops.acquire(self.root, Mock(side_effect=[self.plan, changed]), lambda p: p, self.show,
                        interactive=True, runner=runner, lock=lock)
        runner.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_lock_contention(self):
        @contextmanager
        def busy():
            raise ops.Error("busy")
            yield
        runner = Mock()
        with self.assertRaises(ops.Error):
            self.acquire(runner=runner, lock=busy)
        runner.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_acquisition_and_replay_no_overwrite(self):
        self.acquire()
        self.assertEqual(len(self.calls), 1)
        args = self.calls[0]
        for token in ("--pull=never", "--read-only", "--cap-drop=all",
                      "--security-opt=no-new-privileges", "--no-deps",
                      "--only-binary=:all:", "--require-hashes"):
            self.assertIn(token, args)
        self.assertEqual(args.count("--volume"), 1)
        slot, inventory = ops.cached(self.root, self.plan)
        self.assertEqual(inventory["wheels"][NAME]["sha256"], DIGEST)
        self.assertTrue((slot / "acquisition.json").is_file())
        with self.assertRaises(ops.Error):
            self.acquire()
        self.assertEqual(len(self.calls), 1)

    def test_interruption_no_publication(self):
        with self.assertRaises(KeyboardInterrupt):
            self.acquire(runner=Mock(side_effect=KeyboardInterrupt))
        self.assertFalse(ops.slot_path(self.root, self.plan).exists())

    def test_tamper_and_incomplete_bundle(self):
        self.acquire()
        slot, _ = ops.cached(self.root, self.plan)
        path = slot / "bundle/wheels" / NAME
        path.write_bytes(b"changed")
        with self.assertRaises(ops.Error):
            ops.cached(self.root, self.plan)
        path.unlink()
        with self.assertRaises(ops.Error):
            ops.cached(self.root, self.plan)
        path.symlink_to("/etc/passwd")
        with self.assertRaises((ops.Error, OSError)):
            ops.cached(self.root, self.plan)

    def test_changed_receipt(self):
        self.acquire()
        slot, _ = ops.cached(self.root, self.plan)
        (slot / "acquisition.json").write_text("{}")
        with self.assertRaises(ops.Error):
            ops.build_plan(self.root, self.plan)

    def test_failed_acquisition_keeps_unpublished_stage(self):
        def bad(*args):
            self.acquire_runner(*args)
            volume = args[args.index("--volume") + 1]
            (Path(volume.split(":/bundle:")[0]) / "wheels" / NAME).write_bytes(b"wrong")
        with self.assertRaises(ops.Error):
            self.acquire(runner=bad)
        self.assertFalse(ops.slot_path(self.root, self.plan).exists())

    def build(self, runner, query, **kwargs):
        opts = dict(interactive=True, runner=runner, lock=lock)
        opts.update(kwargs)
        ops.build(self.root, lambda: copy.deepcopy(self.plan), lambda p: p,
                  self.show, query, lambda _: False, **opts)

    def test_build_approval_then_offline_failure_retains_bundle(self):
        self.acquire()
        original = ops.build_plan(self.root, self.plan)
        def runner(*args):
            self.calls.append(args)
            raise ops.Error("synthetic failure")
        query = Mock(return_value=json.dumps({"User": "1001:0"}))
        with self.assertRaises(ops.Error):
            self.build(runner, query)
        args = self.calls[-1]
        self.assertEqual(args[0], "build")
        self.assertIn("--network=none", args)
        self.assertIn("--pull=never", args)
        self.assertTrue(args[args.index("--volume") + 1].endswith(":/bundle:ro,Z"))
        self.assertEqual(ops.build_plan(self.root, self.plan), original)
        self.assertFalse((ops.slot_path(self.root, self.plan) / "build.json").exists())

    def test_candidate_identity_and_config_drift(self):
        self.acquire()
        build = ops.build_plan(self.root, self.plan)
        base = self.plan["review"]["base"]["image_id"]
        state = {"drift": True, "operation": None}
        def query(*args):
            ref = args[-1]
            if args[-2] == "{{json .Config}}":
                cfg = {"User": "1001:0", "Cmd": ["run"]}
                if ref != base:
                    cfg["Labels"] = {"io.ai-contained.component": "execution",
                                     "io.ai-contained.package-plan": build["plan_sha256"],
                                     "io.ai-contained.cache-operation": state["operation"]}
                    if state["drift"]:
                        cfg["Cmd"] = ["unexpected"]
                return json.dumps(cfg)
            return IMAGE + " linux amd64 []"
        def runner(*args):
            state["operation"] = args[args.index("--label") + 1].split("=", 1)[1]
            Path(args[args.index("--iidfile") + 1]).write_text(IMAGE)
        with self.assertRaises(ops.Error):
            self.build(runner, query)
        slot = ops.slot_path(self.root, self.plan)
        self.assertFalse((slot / "build.json").exists())
        state["drift"] = False
        self.build(runner, query)
        record = json.loads((slot / "build.json").read_text())
        self.assertEqual(record["output_image_id"], IMAGE)
        self.assertFalse(record["runtime_validated"])
        self.assertFalse(record["activation_authorized"])
        with self.assertRaises(ops.Error):
            self.build(runner, query)


if __name__ == "__main__":
    unittest.main()
