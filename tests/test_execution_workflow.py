# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lifecycle import core_build, execution_build as m


class ExecutionWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "cache"
        self.acquisition = {"plan_sha256": "a"*64, "base": {"id": "b"*64}}
        self.files = {"apt.lock": b"example=1\n", "requirements.lock": b"example", "acquire.sh": b"script"}
        self.context = {"Containerfile": b"recipe", "install.sh": b"script"}
        self.evidence = {"archives": {"debs/example.deb": "d"*64}, "archive_bytes": 10}
        self.reports = []
        for target, result in (("prepare", (self.acquisition, self.files, self.context)),
                               ("base", self.acquisition["base"]), ("verify_bundle", self.evidence)):
            p = patch.object(m, target, return_value=result)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(core_build, "lock_runtime", side_effect=nullcontext)
        p.start()
        self.addCleanup(p.stop)

    def answer(self):
        return self.reports[-1]["approval_phrase"]

    def acquire(self):
        def execute(log, *args):
            self.assertIn("--network=pasta", args)
            self.assertIn("--pull=never", args)
            self.assertIn(self.acquisition["base"]["id"], args)
            self.assertFalse((self.root / "verified").exists())
        m.acquire(self.root, None, execute, self.answer, self.reports.append)

    def test_reject_acquire_no_cache_write(self):
        with self.assertRaises(core_build.BuildError):
            m.acquire(self.root, None, self.fail, lambda: "no", self.reports.append)
        self.assertFalse(self.root.exists())

    def test_acquire_publish_and_reuse(self):
        self.acquire()
        self.assertTrue((self.root / "verified/acquisition.json").is_file())
        self.assertEqual(m.cached_plan(self.root, self.acquisition, self.files)["bundle"], self.evidence)
        with self.assertRaises(core_build.BuildError):
            self.acquire()

    def test_unknown_cache_contents_refused(self):
        self.root.mkdir(mode=0o700)
        (self.root / "stage-old").mkdir()
        with self.assertRaises(core_build.BuildError):
            m.cache_root(self.root)

    def test_changed_cache_evidence_refused(self):
        self.acquire()
        with patch.object(m, "verify_bundle", return_value={"archives": {}, "archive_bytes": 0}):
            with self.assertRaises(core_build.BuildError):
                m.cached_plan(self.root, self.acquisition, self.files)

    def test_rejected_and_failed_build_retain_cache(self):
        self.acquire()
        with self.assertRaises(core_build.BuildError):
            m.build_cached(self.root, None, lambda n: False, self.fail,
                           lambda: "no", self.reports.append)
        def fail(log, *args):
            self.assertIn("--network=none", args)
            raise core_build.BuildError("synthetic")
        with self.assertRaises(core_build.BuildError):
            m.build_cached(self.root, None, lambda n: False, fail,
                           self.answer, self.reports.append)
        self.assertTrue((self.root / "verified/acquisition.json").is_file())
        self.assertFalse((self.root / "verified/build-record.json").exists())

    def test_successful_build_receipt(self):
        self.acquire()
        image = "c"*64
        def execute(log, *args):
            self.assertIn("--network=none", args)
            self.assertIn("--pull=never", args)
            self.assertIn(str(self.root / "verified/bundle") + ":/bundle:ro,Z", args)
            Path(args[args.index("--iidfile")+1]).write_text(image)
        inspect = lambda ref: {"id": image, "os": "linux", "arch": "amd64"}
        m.build_cached(self.root, inspect, lambda n: False, execute, self.answer, self.reports.append)
        record = m.read_json(self.root / "verified/build-record.json")
        self.assertEqual(record["output_image_id"], image)
        self.assertFalse(record["deployment_authorized"])
