# SPDX-License-Identifier: GPL-3.0-only
"""Exact failed image cleanup and structured diagnostic boundaries."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock

from lifecycle import cache_cleanup as clean, cache_images as images
from lifecycle import cache_diagnostics as diag, cache_inventory as inv
from lifecycle import cache_ownership as own, package_operations as ops
from test_package_operations import plan, lock

IMAGE="c"*64
CID="d"*64


class CandidateTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"ai-contained"/"packages-v1"
        ops.private_root(self.root,create=True)
        self.op=own.Operation(self.root,"python-build",{
            "plan_sha256":"e"*64,"acquisition":{"plan_sha256":"f"*64},
            "candidate":"localhost/ai-contained-execution:pkg-v1-"+"a"*24})
        self.op.advance("running")
        self.op.advance("failed")
        (self.op.stage/"image-id").write_text(IMAGE)
        self.data={"id":"sha256:"+IMAGE,"tags":[self.op.record["candidate"]],"digests":[],
                   "labels":{own.LABEL:self.op.record["id"],
                             "io.ai-contained.package-plan":self.op.record["plan_sha256"],
                             "io.ai-contained.component":"execution"}}
        self.present={IMAGE,self.op.record["candidate"]}
        self.containers={}
        self.removed=[]
        self.show=Mock()

    def exists(self,kind,ref):
        return ref in (self.present if kind=="image" else self.containers)

    def query(self,*args):
        if args[:2]==("image","inspect"):
            self.assertEqual(args[2:-1], ("--format",
                '{"id":{{json .ID}},"tags":{{json .RepoTags}},'
                '"digests":{{json .RepoDigests}},"labels":{{json .Config.Labels}}}'))
            return json.dumps(self.data)
        if args[0]=="ps":
            return "\n".join(sorted(self.containers))
        if args[:2]==("container","inspect"):
            if args[-2]=="{{.Image}}":
                return self.containers[args[-1]]
            return "[]"
        if args[:2]==("image","rm"):
            self.removed.append(args)
            self.present.clear()
            return IMAGE
        raise AssertionError(args)

    def preview(self):
        return clean.plan(self.root,self.query,self.exists)

    def run_clean(self,ask=lambda p:p):
        return clean.run(self.root,self.query,self.exists,Mock(),ask,self.show,
                         interactive=True,lock=lock)

    def test_native_image_inspection_template_and_identity(self):
        query = Mock(return_value=json.dumps(self.data))
        self.assertEqual(images.inspect(query,IMAGE)["id"], IMAGE)
        query.assert_called_once_with("image","inspect","--format",
            '{"id":{{json .ID}},"tags":{{json .RepoTags}},'
            '"digests":{{json .RepoDigests}},"labels":{{json .Config.Labels}}}',IMAGE)

    def test_manual_exact_candidate_then_separate_stage_approval(self):
        self.assertEqual([a["action"] for a in self.preview()["actions"]],["remove-failed-candidate"])
        self.assertTrue(self.preview()["image_deletion_authorized"])
        with self.assertRaises(ops.Error):
            self.run_clean(ask=lambda _:"wrong")
        self.assertEqual(self.removed,[])
        self.assertEqual(self.run_clean(),1)
        self.assertEqual(self.removed,[("image","rm","--no-prune",IMAGE)])
        self.assertTrue(self.op.stage.exists())
        self.assertEqual([a["action"] for a in self.preview()["actions"]],["remove-stage"])
        self.assertEqual(self.run_clean(),0)
        self.assertFalse(self.op.stage.exists())

    def test_native_local_manifest_digest_allows_exact_cleanup(self):
        # Native Podman FROM-only probe returned a manifest digest distinct
        # from the immutable image ID, with the same sole local repository.
        self.data["digests"]=["localhost/ai-contained-execution@sha256:"+"5"*64]
        self.assertEqual([a["action"] for a in self.preview()["actions"]],["remove-failed-candidate"])
        self.assertEqual(self.run_clean(),1)
        self.assertEqual(self.removed,[("image","rm","--no-prune",IMAGE)])
        self.assertTrue(self.op.stage.exists())
        self.assertEqual(self.run_clean(),0)

    def test_foreign_malformed_or_multiple_digests_preserve_candidate(self):
        local="localhost/ai-contained-execution@sha256:"+"5"*64
        foreign="example.org/ai-contained-execution@sha256:"+"5"*64
        for digests in ([foreign],[local,foreign],[local,local],
                        [local,"localhost/ai-contained-execution@sha256:"+"6"*64],
                        [local[:-1]], [local+"x"], [local.replace("@sha256:","@sha512:")],
                        [local.replace("execution@","execution-other@")],
                        local, {}, [None], [5]):
            with self.subTest(digests=digests):
                self.data["digests"]=digests
                self.assertEqual(self.preview()["actions"],[])
                self.assertTrue(self.op.stage.exists())
        self.assertEqual(self.removed,[])

    def test_local_manifest_digest_change_invalidates_approval(self):
        self.data["digests"]=["localhost/ai-contained-execution@sha256:"+"5"*64]
        def drift(phrase):
            self.data["digests"]=["localhost/ai-contained-execution@sha256:"+"6"*64]
            return phrase
        with self.assertRaises(ops.Error):
            self.run_clean(ask=drift)
        self.assertEqual(self.removed,[])
        self.assertTrue(self.op.stage.exists())

    def test_candidate_consumer_tag_label_or_unknown_builder_blocks(self):
        self.containers[CID]=IMAGE
        self.assertEqual(self.preview()["actions"],[])
        self.containers[CID]="uninspectable-builder"
        self.assertEqual(self.preview()["actions"],[])
        self.containers.clear()
        self.data["tags"].append("localhost/unrelated:latest")
        self.assertEqual(self.preview()["actions"],[])
        self.data["tags"].pop()
        self.data["labels"][own.LABEL]="wrong"
        self.assertEqual(self.preview()["actions"],[])
        self.assertEqual(self.removed,[])

    def test_candidate_drift_refused_and_no_automatic_image_removal(self):
        clean.finish_new(self.root,self.op,self.query,self.exists,self.show)
        self.assertFalse(self.show.call_args.args[0]["cleanup_complete"])
        self.assertEqual(self.removed,[])
        def drift(phrase):
            self.data["tags"].append("other:latest")
            return phrase
        with self.assertRaises(ops.Error):
            self.run_clean(ask=drift)
        self.assertEqual(self.removed,[])

    def test_untagged_image_preserves_iidfile(self):
        self.present.remove(self.op.record["candidate"])
        self.assertEqual(self.preview()["actions"],[])
        self.assertTrue((self.op.stage/"image-id").exists())

    def test_missing_iidfile_never_authorizes_candidate_removal(self):
        (self.op.stage/"image-id").unlink()
        self.assertEqual(self.preview()["actions"],[])
        self.assertEqual(self.removed,[])


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"ai-contained"/"packages-v1"
        ops.private_root(self.root,create=True)

    def operation(self):
        op=own.Operation(self.root,"python-acquire",plan())
        op.advance("running")
        op.advance("failed")
        return op

    def test_bounded_structured_logs_preserve_journal(self):
        ops_list=[]
        for _ in range(4):
            op=self.operation()
            ops_list.append(op)
            diag.write(self.root,op,False)
        report=diag.report(self.root)
        self.assertEqual(report["count"],3)
        self.assertFalse(report["raw_output_retained"])
        self.assertNotIn(ops_list[0].record["id"],[r["operation_id"] for r in report["records"]])
        self.assertTrue(all(op.path.exists() for op in ops_list))
        self.assertLess(report["bytes"],diag.MAX_BYTES)
        self.assertEqual(set(report["records"][0]),{"schema","operation_id","kind","phase",
                         "plan_sha256","cleanup_complete","record_sha256"})
        self.assertEqual(inv.inventory(self.root,self.root.parent/"legacy")["diagnostics"],report)

    def test_expired_log_rotates_only_on_write(self):
        op=self.operation()
        diag.write(self.root,op,False)
        path=self.root/diag.DIRECTORY/(op.record["id"]+".json")
        os.utime(path,(time.time()-31*86400,)*2)
        self.assertEqual(diag.report(self.root)["expired_count"],1)
        self.assertTrue(path.exists())
        diag.write(self.root,self.operation(),True)
        self.assertFalse(path.exists())
        self.assertTrue(op.path.exists())

    def test_unknown_and_linked_logs_fail_closed(self):
        op=self.operation()
        diag.write(self.root,op,False)
        path=self.root/diag.DIRECTORY/"foreign"
        path.write_text("keep")
        with self.assertRaises(ops.Error):
            diag.write(self.root,self.operation(),False)
        self.assertEqual(path.read_text(),"keep")
        path.unlink()
        log=self.root/diag.DIRECTORY/(op.record["id"]+".json")
        log.unlink()
        log.symlink_to(op.path)
        with self.assertRaises(ops.Error):
            diag.write(self.root,self.operation(),False)
        self.assertTrue(op.path.exists())


if __name__=="__main__":
    unittest.main()
