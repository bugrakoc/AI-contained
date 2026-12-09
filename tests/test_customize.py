# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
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

    def test_apt_request_rejects_special_selectors(self):
        for spec in ("tree+","tree-","tree:amd64","tree/unstable","tree=1+","tree=1-","https://example.org/a.deb"):
            with self.subTest(spec=spec), self.assertRaises(c.Error):
                c.apt_request([spec])

    def test_apt_and_combined_plan(self):
        base={"image_id":"b"*64,"build_plan":"c"*64}
        for combined in (False,True):
            req={"apt":c.apt_request(["tree"])}
            rows={"apt":[{"name":"tree","version":"2.2.1-1","sha256":"a"*64}]}
            if combined:
                req["python"]=c.request(["humanize"])
                rows["python"]=[{"name":"humanize","version":"4.17.0","sha256":"d"*64}]
            plan=c.plan_for(base,req,rows,c.source_inputs(req))
            c.validate_plan(plan)
            self.assertIn(b"package-apt-v1.py install",c.recipe(req))
            self.assertEqual(b"package-install-v1.py" in c.recipe(req),combined)
            with self.assertRaises(c.Error):
                c.validate_plan(dict(plan,lock={}))

    def test_apt_acquisition_scoped(self):
        execute=Mock()
        c.apt_run(Path("/tmp/bundle"),Path("/tmp/apt.py"),{"image_id":"b"*64},"resolve",execute)
        args=execute.call_args.args
        self.assertEqual(args.count("--volume"),2)
        self.assertIn("--cap-drop=all",args)
        self.assertIn("--image-volume=ignore",args)
        self.assertIn("--network=pasta",args)
        self.assertEqual(args[-1],"resolve")

    def test_apt_declined_resolution_never_downloads_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            req=c.apt_request(["tree"])
            rows=[{"name":"tree","version":"2.2.1-1","sha256":"a"*64}]
            with patch.object(c,"apt_review",return_value=rows), patch.object(c,"apt_run") as run:
                with self.assertRaises(c.HostError):
                    c.acquire_apt(Path(tmp)/"bundle",Path(tmp)/"apt.py",{},req,Mock(),
                                  lambda _:False,Mock(),Mock())
                self.assertEqual(run.call_count,1)
                self.assertEqual(run.call_args.args[3],"resolve")

    def test_unversioned_request_reuses_exact_reviewed_artifact(self):
        base={"image_id":"b"*64,"build_plan":"c"*64}
        req=c.request(["humanize==4.17.0"])
        rows=[{"name":"humanize","version":"4.17.0","sha256":"a"*64}]
        plan=c.plan_for(base,req,rows,c.source_inputs(req))
        record={"output_image_id":"d"*64,"plan":plan}
        def find(root, component, podman, exists, matches, **kwargs):
            self.assertTrue(matches(plan, component))
            return record
        with patch.object(c,"standard_base",return_value=base), \
             patch.object(c,"image_config",return_value={}), \
             patch.object(c.artifacts,"eligible",side_effect=find):
            result=c.customize(Mock(),base["image_id"],["humanize"],apply=True,
                               ask=Mock(side_effect=AssertionError),show=Mock(),
                               lock=nullcontext,staging=Mock(side_effect=AssertionError))
        self.assertEqual(result["image_id"],record["output_image_id"])
        self.assertFalse(result["built"])

    def test_qualified_python_plan_unchanged(self):
        base={"image_id":"0eb6aff0fa8038e5cd4c697a9401562d17eee7f26f158c2e8778d384467e3503",
              "build_plan":"b72adc7f9af10888d9dc4bcd838488f888f89461612785763807f396a408b0b9"}
        req=c.request(["humanize==4.17.0"])
        rows=[{"name":"humanize","version":"4.17.0",
               "sha256":"02d0899527760efe18011944f882df4970943b4cdff7b5a0ba7fed43a576ef98"}]
        self.assertEqual(c.plan_for(base,req,rows,c.source_inputs(req))["plan_sha256"],
                         "cc76c281d400908156fd728243159ffb12af8761c4bc69e46d366d7a212705d4")


if __name__=="__main__":
    unittest.main()
