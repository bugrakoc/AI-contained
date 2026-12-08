# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual CLI dispatcher with mocked host boundaries."""
from contextlib import nullcontext, redirect_stdout, redirect_stderr
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lifecycle import candidate_review, candidate_qualification, migration_status
from lifecycle import migration_diagnostics, package_operations, execution_build, maintenance

loader = importlib.machinery.SourceFileLoader("candidate_cli_entry", str(Path(__file__).resolve().parents[1] / "ai-contained"))
spec = importlib.util.spec_from_loader(loader.name, loader)
cli = importlib.util.module_from_spec(spec)
loader.exec_module(cli)


class CandidateDispatcherTests(unittest.TestCase):
    def setUp(self):
        # Never discover a real user's installation or package cache in a mocked CLI test.
        xdg = tempfile.TemporaryDirectory()
        self.addCleanup(xdg.cleanup)
        root = Path(xdg.name)
        env = patch.dict("os.environ", {
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_CACHE_HOME": str(root / "cache"),
        })
        env.start()
        self.addCleanup(env.stop)

    def test_candidates_dispatches_and_propagates_blockers(self):
        for blockers in ([], ["fixture blocker"]):
            with self.subTest(blockers=blockers), patch.object(cli, "host"), \
                 patch.object(migration_diagnostics, "lock_runtime", side_effect=nullcontext), \
                 patch.object(migration_status, "report", return_value={"fixture": True}), \
                 patch.object(maintenance, "package_context", return_value=(
                     {"fixture": True}, {"components":{"execution":{"image_id":"b"*64}}}, "b"*64)), \
                 patch.object(package_operations, "cache_path", return_value=Path("/fixture/package")), \
                 patch.object(execution_build, "cache_path", return_value=Path("/fixture/legacy")), \
                 patch.object(candidate_review, "report", return_value={"blockers": blockers}) as review, \
                 redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(["candidates"]), bool(blockers), err.getvalue())
                self.assertEqual(review.call_args.args[:3],
                                 (Path("/fixture/package"), Path("/fixture/legacy"), {"fixture": True}))
                self.assertEqual(json.loads(out.getvalue()), {"blockers": blockers})

    def test_qualify_dispatcher_invokes_current_plan(self):
        slot = "a" * 64
        def preview(current, *args, **kwargs):
            self.assertFalse(kwargs["apply"])
            self.assertEqual(current(), {"fixture_plan": True})
            return 0
        with patch.object(cli, "host"), \
             patch.object(migration_status, "report", return_value={"fixture": True}), \
             patch.object(maintenance, "package_context", return_value=(
                 {"installation":{"identity":"c"*32,"base":{"image_id":"b"*64,
                   "plan_sha256":"d"*64,"platform":"linux/amd64"}}}, {}, "b"*64)), \
             patch.object(package_operations, "cache_path", return_value=Path("/fixture/package")), \
             patch.object(candidate_qualification, "plan", return_value={"fixture_plan": True}) as plan, \
             patch.object(candidate_qualification, "run", side_effect=preview), \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["qualify", slot]), 0, err.getvalue())
            self.assertEqual(plan.call_args.args[:2], (slot, Path("/fixture/package")))
            self.assertEqual(len(plan.call_args.args), 3)
            self.assertEqual(plan.call_args.kwargs["installation"]["base"]["image_id"], "b"*64)


if __name__ == "__main__":
    unittest.main()
