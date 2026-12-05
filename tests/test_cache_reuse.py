# SPDX-License-Identifier: GPL-3.0-only
"""Current-plan retry and new-operation-only automatic cleanup."""
import copy
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from lifecycle import cache_cleanup, cache_ownership as own, cache_reuse
from lifecycle import package_operations as python, package_apt_operations as apt
import test_package_operations as py_fixture
import test_package_apt_operations as apt_fixture


class ReuseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "ai-contained" / "packages-v1"
        self.show = Mock()
        self.calls = []
        self.inside_lock = False
        self.scope = {"scope": "newly-owned-disposable-resources-of-this-operation-only",
                      "stopped_external_container_ids": [],
                      "archive_deletion_authorized": False, "image_deletion_authorized": False}

    @contextmanager
    def lock(self):
        self.assertFalse(self.inside_lock, "recursive lifecycle lock")
        self.inside_lock = True
        try:
            yield
        finally:
            self.inside_lock = False

    def setup_backend(self, backend):
        self.backend = backend
        if backend is python:
            self.plan = py_fixture.plan()
            self.rel = Path("wheels") / py_fixture.NAME
            self.data = py_fixture.WHEEL
        else:
            self.plan = apt.acquisition_plan(apt_fixture.value(), py_fixture.evidence(),
                                             py_fixture.observed())
            self.rel = Path("debs") / apt_fixture.NAME
            self.data = apt_fixture.DATA

    def runner(self, *args):
        self.assertTrue(self.inside_lock)
        self.calls.append(args)
        bundle = Path(args[args.index("--volume") + 1].split(":/bundle:")[0])
        (bundle / self.rel).write_bytes(self.data)

    def cleanup(self, operation):
        self.assertTrue(self.inside_lock)
        cache_cleanup.finish_new(self.root, operation, self.podman,
                                 lambda kind, ref: False, self.show)

    def podman(self, *args):
        if args[0] == "ps":
            return ""
        raise AssertionError(args)

    def acquire(self, **kwargs):
        opts = dict(interactive=True, runner=self.runner, lock=self.lock, reuse=True,
                    cleanup=self.cleanup, cleanup_scope=self.scope)
        ask = kwargs.pop("ask", lambda p:p)
        opts.update(kwargs)
        self.backend.acquire(self.root, lambda:copy.deepcopy(self.plan), ask, self.show, **opts)

    def test_python_exact_hit_skips_download_and_approval(self):
        self.setup_backend(python)
        self.acquire()
        before = len(self.calls)
        ask = Mock(side_effect=AssertionError("cache hit should not prompt"))
        self.acquire(ask=ask, runner=Mock(side_effect=AssertionError("no download")))
        self.assertEqual(len(self.calls), before)
        ask.assert_not_called()
        self.assertTrue(self.show.call_args.args[0]["cache_hit"])
        self.assertFalse(self.show.call_args.args[0]["build_authorized"])

    def test_apt_exact_hit_skips_download(self):
        self.setup_backend(apt)
        self.acquire()
        self.acquire(runner=Mock(side_effect=AssertionError("no download")))
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.show.call_args.args[0]["cache_hit"])

    def test_corrupt_and_expired_cache_refuse_without_download(self):
        self.setup_backend(python)
        self.acquire()
        slot = python.slot_path(self.root, self.plan)
        receipt = slot / "acquisition.json"
        data = receipt.read_bytes()
        runner = Mock()
        ask = Mock()
        # A duplicate key must be rejected even if its last value matches.
        receipt.write_bytes(data.replace(b"{", b'{"schema":1,', 1))
        with self.assertRaises(python.Error):
            self.acquire(ask=ask, runner=runner)
        receipt.write_bytes(data)
        os.utime(receipt, (time.time()-8*86400,)*2)
        with self.assertRaises(python.Error):
            self.acquire(ask=ask, runner=runner)
        os.utime(receipt, None)
        (slot / "bundle" / self.rel).write_bytes(b"changed")
        with self.assertRaises(python.Error):
            self.acquire(ask=ask, runner=runner)
        runner.assert_not_called()
        ask.assert_not_called()

    def test_missing_ownership_and_unresolved_build_not_reused(self):
        self.setup_backend(python)
        self.acquire()
        rows, _ = own.records(self.root)
        owner = rows[0]
        path = self.root / own.DIRECTORY / (owner["id"] + ".json")
        original = path.read_bytes()
        path.unlink()
        with self.assertRaises(python.Error):
            cache_reuse.verified(self.root, self.plan, python)
        path.write_bytes(original)
        op = own.Operation(self.root, "python-build", python.build_plan(self.root, self.plan))
        op.advance("running")
        with self.assertRaises(python.Error):
            cache_reuse.verified(self.root, self.plan, python)

    def test_unrelated_missing_stage_does_not_block_exact_cache(self):
        for backend in (python, apt):
            with self.subTest(backend=backend.__name__):
                self.setup_backend(backend)
                self.acquire()
                unrelated = dict(self.plan, plan_sha256="f" * 64)
                kind = "python-acquire" if backend is python else "apt-acquire"
                operation = own.Operation(self.root, kind, unrelated)
                operation.stage.rmdir()
                before = operation.path.read_bytes()
                self.assertTrue(own.records(self.root)[1])
                self.assertTrue(cache_reuse.verified(self.root, self.plan, backend)["cache_hit"])
                self.assertEqual(operation.path.read_bytes(), before)
                self.assertFalse(operation.stage.exists())
                # Broken historical record remains a diagnostic, not a
                # target or authority for any cleanup action.
                clean = cache_cleanup.plan(self.root, self.podman, lambda *args:False)
                self.assertFalse(any(a["operation_id"] == operation.record["id"]
                                     for a in clean["actions"]))

    def test_verified_archive_reuse_survives_device_identity_change(self):
        self.setup_backend(python)
        self.acquire()
        slot = python.slot_path(self.root,self.plan)
        original_identity = own.identity
        def remounted(path):
            device,inode = original_identity(path)
            return [device+1000,inode]
        with patch.object(own,"identity",side_effect=remounted):
            self.assertTrue(own.records(self.root)[1])
            self.assertTrue(cache_reuse.verified(self.root,self.plan,python)["cache_hit"])
            (slot/"bundle"/self.rel).write_bytes(b"tampered")
            with self.assertRaises(python.Error):
                cache_reuse.verified(self.root,self.plan,python)

    def test_related_missing_stage_still_blocks_exact_cache(self):
        self.setup_backend(python)
        self.acquire()
        operation = own.Operation(self.root, "python-build", python.build_plan(self.root, self.plan))
        operation.stage.rmdir()
        with self.assertRaises(python.Error):
            cache_reuse.verified(self.root, self.plan, python)

    def test_unclassifiable_header_blocks_reuse_but_not_exact_cleanup(self):
        self.setup_backend(python)
        self.acquire()
        older = own.Operation(self.root, "python-acquire", self.plan)
        older.path.write_text("{")
        before = older.path.read_bytes()
        with self.assertRaises(python.Error):
            cache_reuse.verified(self.root, self.plan, python)
        # Exact new operation can remove its own safely observed stage,
        # without ever interpreting the damaged record as deletion authority.
        current = own.Operation(self.root, "python-acquire", self.plan)
        self.assertTrue(cache_cleanup.finish_new(
            self.root, current, self.podman, lambda *args:False, self.show))
        self.assertFalse(current.stage.exists())
        self.assertTrue(older.stage.exists())
        self.assertEqual(older.path.read_bytes(), before)

    def test_different_plan_cannot_use_existing_slot(self):
        self.setup_backend(python)
        self.acquire()
        other = py_fixture.observed()
        other["transaction"]["reference"] = "different"
        new_plan = python.acquisition_plan(py_fixture.locked(), py_fixture.evidence(), other)
        self.assertIsNone(cache_reuse.existing(self.root, new_plan, python))
        self.assertTrue(python.slot_path(self.root, self.plan).exists())

    def test_automatic_failed_acquisition_only_removes_new_stage(self):
        self.setup_backend(python)
        python.private_root(self.root, create=True)
        older = own.Operation(self.root, "python-acquire", self.plan)
        (older.stage / "untouched").write_text("keep")
        def fail(*args):
            raise own.RunnerFailed("synthetic nonzero exit")
        with self.assertRaises(own.RunnerFailed):
            self.acquire(runner=fail)
        rows, _ = own.records(self.root)
        fresh = next(row for row in rows if row["id"] != older.record["id"])
        self.assertEqual((fresh["phase"], fresh["stage_cleanup"]), ("failed", "done"))
        self.assertFalse((self.root / fresh["stage"]).exists())
        self.assertTrue((older.stage / "untouched").exists())

    def test_unknown_interruption_remains_protected(self):
        self.setup_backend(apt)
        with self.assertRaises(KeyboardInterrupt):
            self.acquire(runner=Mock(side_effect=KeyboardInterrupt))
        row = own.records(self.root)[0][0]
        self.assertEqual(row["phase"], "running")
        self.assertEqual(row["stage_cleanup"], "none")
        self.assertTrue((self.root / row["stage"]).exists())
        self.assertFalse(self.show.call_args.args[0]["cleanup_complete"])

    def test_build_retry_fresh_approval_and_context_cleanup(self):
        self.setup_backend(python)
        self.acquire()
        base = self.plan["review"]["base"]["image_id"]
        build = python.build_plan(self.root, self.plan)
        image = "c" * 64
        state = {}
        def query(*args):
            if args[-2] == "{{json .Config}}":
                result = {"User": "1001:0"}
                if args[-1] != base:
                    result["Labels"] = {"io.ai-contained.component": "execution",
                                        "io.ai-contained.package-plan": build["plan_sha256"],
                                        own.LABEL: state["label"]}
                return json.dumps(result)
            return image + " linux amd64 []"
        def run_build(runner, ask=lambda p:p):
            python.build(self.root, lambda:self.plan, ask, self.show, query,
                         lambda _:False, interactive=True, runner=runner, lock=self.lock,
                         reuse=True, cleanup=self.cleanup, cleanup_scope=self.scope)
        denied = Mock()
        with self.assertRaises(python.Error):
            run_build(denied, ask=lambda _:"no")
        denied.assert_not_called()
        with self.assertRaises(own.RunnerFailed):
            run_build(Mock(side_effect=own.RunnerFailed("failed")))
        self.assertTrue(cache_reuse.verified(self.root, self.plan, python)["cache_hit"])
        def runner(*args):
            self.assertTrue(self.inside_lock)
            self.assertIn("--network=none", args)
            state["label"] = args[args.index("--label") + 1].split("=",1)[1]
            Path(args[args.index("--iidfile") + 1]).write_text(image)
        def approve(phrase):
            envelope = self.show.call_args.args[0]["plan"]
            self.assertEqual(envelope["package_plan"], build)
            self.assertTrue(envelope["verified_bundle"]["cache_hit"])
            self.assertEqual(envelope["automatic_cleanup"], self.scope)
            return phrase
        run_build(runner, ask=approve)
        slot = python.slot_path(self.root, self.plan)
        self.assertTrue((slot / "build.json").exists())
        self.assertTrue((slot / "bundle").exists())
        rows, _ = own.records(self.root)
        self.assertTrue(all(row["stage_cleanup"] == "done"
                            for row in rows if row["kind"] == "python-build"))
        self.assertTrue(self.show.call_args.args[0]["cleanup_complete"])
        with self.assertRaises(python.Error):
            cache_reuse.verified(self.root, self.plan, python)

    def test_cleanup_error_does_not_mask_original(self):
        self.setup_backend(python)
        cleanup = Mock(side_effect=python.Error("cleanup unavailable"))
        with self.assertRaisesRegex(own.RunnerFailed, "original failure"):
            self.acquire(cleanup=cleanup, runner=Mock(side_effect=own.RunnerFailed("original failure")))
        self.assertFalse(self.show.call_args.args[0]["cleanup_complete"])


if __name__ == "__main__":
    unittest.main()
