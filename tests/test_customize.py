# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import customize as c


class CustomizeTests(unittest.TestCase):
    def test_request_rejects_url_extras_and_options(self):
        for spec in ("https://example.org/a.whl","foo[extra]","--index-url","foo>=1","foo=="):
            with self.subTest(spec=spec), self.assertRaises(c.Error):
                c.request([spec])

    def test_exact_wheel_rows_and_no_extra_downloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"humanize-4.17.0-py3-none-any.whl").write_bytes(b"fixture")
            req=c.request(["humanize==4.17.0"])
            self.assertEqual(c.wheel_rows(root,req)[0]["version"],"4.17.0")
            (root/"extra-1.0-py3-none-any.whl").write_bytes(b"extra")
            with self.assertRaises(c.Error):
                c.wheel_rows(root,req)

    def test_plan_bound_to_standard_base_and_sources(self):
        req=c.request(["humanize"])
        rows=[{"name":"humanize","version":"4.17.0","sha256":"a"*64}]
        base={"image_id":"b"*64,"build_plan":"c"*64}
        plan=c.plan_for(base,req,rows,c.source_inputs())
        c.validate_plan(plan)
        with self.assertRaises(c.Error):
            c.validate_plan(dict(plan,network="pasta"))

    def test_acquisition_only_explicit_binary_wheels(self):
        with tempfile.TemporaryDirectory() as tmp:
            execute=Mock()
            req=c.request(["humanize==4.17.0"])
            rows=[{"name":"humanize","version":"4.17.0","sha256":"a"*64}]
            with patch.object(c,"wheel_rows",return_value=rows):
                c.acquire(Path(tmp)/"bundle",{"image_id":"b"*64},req,execute)
            args=execute.call_args.args
            for arg in ("--no-deps","--only-binary=:all:","--pull=never","--network=pasta",
                        "--read-only","--cap-drop=all","https://pypi.org/simple","humanize==4.17.0"):
                self.assertIn(arg,args)

    def test_smoke_is_offline_without_host_mounts(self):
        execute=Mock()
        c.smoke("a"*64,[{"name":"humanize","version":"4.17.0"}],execute)
        args=execute.call_args.args
        self.assertIn("--network=none",args)
        self.assertIn("--read-only",args)
        self.assertNotIn("--volume",args)


if __name__=="__main__":
    unittest.main()
