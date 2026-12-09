# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import artifacts, provision as p
from lifecycle.host import HostError


class ProvisionTests(unittest.TestCase):
    def test_selection(self):
        self.assertEqual(p.select(), p.COMPONENTS)
        self.assertEqual(p.select(without_execution=True), ("inference", "webui"))
        self.assertEqual(p.select("execution"), ("execution",))
        with self.assertRaises(HostError):
            p.select("execution", True)

    def test_preview_only_selected_pins(self):
        host = Mock()
        host.data = Path('/nonexistent-ai-contained-test')
        exists = Mock(return_value=False)
        show = Mock()
        result = p.provision(host, p.select(without_execution=True), apply=False,
                             ask=Mock(side_effect=AssertionError), show=show,
                             exists=exists, lock=Mock(side_effect=AssertionError))
        self.assertEqual([x["reference"] for x in result["bases"]],
                         list(artifacts.base_references("inference")+artifacts.base_references("webui")))
        host.podman.assert_not_called()
        self.assertFalse(result["downloads"])
        self.assertTrue(result["acquisition_requires_approval"])

    def test_declined_pull_no_mutation(self):
        host = Mock()
        host.data = Path('/nonexistent-ai-contained-test')
        with self.assertRaisesRegex(HostError, "not authorized"):
            p.provision(host, ("execution",), apply=True, ask=lambda _: False,
                        show=Mock(), exists=lambda _: False,
                        lock=Mock(side_effect=AssertionError))
        host.podman.assert_not_called()

    def test_changed_base_plan_refused(self):
        host = Mock()
        host.data = Path('/nonexistent-ai-contained-test')
        with patch.object(p, "inspect_base_plan", side_effect=[
            {"bases": [{"local": None}]}, {"bases": []}]):
            with self.assertRaisesRegex(HostError, "changed"):
                p.provision(host, ("execution",), apply=True, ask=lambda _: True,
                            show=Mock(), lock=nullcontext)
        host.podman.assert_not_called()


    def test_verified_reuse_does_not_inspect_or_acquire_base(self):
        host = Mock()
        record = {"output_image_id":"a"*64}
        with patch.object(artifacts,"eligible",return_value=record), \
             patch.object(p,"prepare",side_effect=AssertionError):
            result = p.provision(host, ("execution",), apply=True,
                                 ask=Mock(side_effect=AssertionError), show=Mock(),
                                 exists=Mock(side_effect=AssertionError), lock=nullcontext,
                                 staging=Mock(side_effect=AssertionError))
        self.assertEqual(result["images"],{"execution":"a"*64})
        self.assertEqual(result["built"],[])
        host.podman.assert_not_called()

    def test_execution_acquisition_has_only_bundle_mount(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)/"bundle"
            files = {k:b"fixture" for k in ("apt.lock","requirements.lock","acquire.sh")}
            execute = Mock()
            with patch.object(p.execution, "verify_bundle", return_value={"archives":{}}):
                p.acquire_execution(bundle, {"base":{"id":"a"*64}}, files, execute)
            args = execute.call_args.args
            for flag in ("--pull=never","--network=pasta","--env-host=false",
                         "--image-volume=ignore","--security-opt=no-new-privileges"):
                self.assertIn(flag,args)
            self.assertEqual(args.count("--volume"),1)
            self.assertIn(str(bundle)+":/bundle:rw,Z",args)

    def test_build_refuses_changed_inputs_before_execute(self):
        execute = Mock()
        with patch.object(p.execution,"prepare",return_value=({}, {}, {})):
            with self.assertRaisesRegex(HostError,"changed"):
                p.build_standard(Path("/unused"),{"component":"execution"},
                                 ({"x":1},{},{}),Mock(),Mock(),execute)
        execute.assert_not_called()

    def test_failed_core_build_retains_context(self):
        def inspect(ref):
            if ref in (p.core.PYTHON,"a"*64):
                return {"id":"a"*64,"os":"linux","arch":"amd64","repo_digests":[p.core.PYTHON]}
            return {"id":"b"*64,"os":"linux","arch":"amd64","repo_digests":[p.core.OLLAMA]}
        prepared=p.prepare("inference",inspect)
        with tempfile.TemporaryDirectory() as tmp, patch.object(p.core,"verify_bundle"):
            stage=Path(tmp)
            (stage/"inference").mkdir()
            with self.assertRaisesRegex(HostError,"failed"):
                p.build_standard(stage,prepared[0],prepared,inspect,lambda _:False,
                                 Mock(side_effect=HostError("build failed")))
            self.assertTrue((stage/"inference-context"/"Containerfile").is_file())

    def test_standard_build_detects_changed_output_and_context(self):
        def base(ref):
            for pin,image in ((p.core.PYTHON,"a"*64),(p.core.OLLAMA,"b"*64)):
                if ref in (pin,image):
                    return {"id":image,"os":"linux","arch":"amd64","repo_digests":[pin]}
            raise AssertionError(ref)
        prepared=p.prepare("inference",base)
        plan=prepared[0]
        for tamper in (False,True):
            with self.subTest(tamper=tamper), tempfile.TemporaryDirectory() as tmp, \
                 patch.object(p.core,"verify_bundle"):
                root=Path(tmp)
                (root/"inference").mkdir()
                def inspect(ref):
                    if ref==plan["candidate"] or ref=="c"*64:
                        return {"id":("c" if tamper else "d")*64,"os":"linux","arch":"amd64","repo_digests":[]}
                    return base(ref)
                def execute(*args):
                    Path(args[args.index("--iidfile")+1]).write_text("c"*64)
                    if tamper:
                        (Path(args[-1])/"Containerfile").write_text("altered")
                with self.assertRaisesRegex((p.Error,HostError),"identity differs|context changed"):
                    p.build_standard(root,plan,prepared,inspect,lambda _:False,execute)

    def test_reuse_requires_exact_receipt(self):
        host = Mock()
        host.data = Path('/nonexistent-ai-contained-test')
        plan = {"component":"webui","candidate":"local"}
        with patch.object(p.artifacts,"read",return_value={"plan":{"different":True}}):
            with self.assertRaisesRegex(HostError,"does not match"):
                p.existing(host,plan,lambda _:{"id":"a"*64},lambda _:True)

    def test_failed_acquisition_retains_only_new_stage(self):
        host = Mock()
        host.data = Path('/nonexistent-ai-contained-test')
        plan = {"component":"inference","candidate":"local"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root/"unknown"
            old.mkdir()
            with patch.object(p,"inspect_base_plan",return_value={"bases":[]}), \
                 patch.object(p,"prepare",return_value=(plan,None,{})), \
                 patch.object(p,"existing",return_value=None), \
                 patch.object(p,"containers",return_value=set()), \
                 patch.object(p.core,"acquire_bundle",side_effect=HostError("failed")):
                with self.assertRaisesRegex(HostError,"failed"):
                    p.provision(host,("inference",),apply=True,ask=lambda _:True,
                                show=Mock(),lock=nullcontext,staging=lambda:root)
            self.assertTrue(old.is_dir())
            self.assertEqual(len(list(root.glob("stage-*"))),1)

    def test_cleanup_only_current_verified_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            old = root/"unknown"
            old.mkdir()
            (old/"proof").write_text("keep")
            stage = root/"stage-current"
            stage.mkdir(mode=0o700)
            (stage/"inference").mkdir()
            plan = {"component":"inference"}
            with patch.object(p,"containers",return_value=set()), \
                 patch.object(p,"stage_unmounted",return_value=True), \
                 patch.object(p.core,"verify_bundle"):
                residue, reason = p.dispose(Mock(),stage,stage.stat(),set(),
                    ["inference"],{"inference":plan},{},[],0)
            self.assertEqual((residue,reason),([],None))
            self.assertFalse(stage.exists())
            self.assertEqual((old/"proof").read_text(),"keep")

    def test_cleanup_keeps_unknown_and_mounted_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp).resolve()/"stage-current"
            stage.mkdir()
            (stage/"unknown").write_text("keep")
            with patch.object(p,"containers",return_value=set()):
                for mounted in (True,False):
                    with patch.object(p,"stage_unmounted",return_value=not mounted):
                        residue, reason = p.dispose(Mock(),stage,stage.stat(),set(),
                            [],{},{},[],0)
                    self.assertIsNotNone(reason)
                    self.assertEqual((stage/"unknown").read_text(),"keep")

    def test_parent_mount_blocks_disposal(self):
        host = Mock()
        host.data = Path('/nonexistent-ai-contained-test')
        host.podman.return_value = '[{"Type":"bind","Source":"/home"}]'
        self.assertFalse(p.stage_unmounted(host,Path("/home/user/stage"),{"id"}))

    def test_receipt_io_preserves_strict_private_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root/"receipt.json"
            artifacts.write_exclusive(path,b'{"schema":1}')
            self.assertEqual(artifacts.read_receipt(path),{"schema":1})
            path.chmod(0o644)
            with self.assertRaises(artifacts.Error):
                artifacts.read_receipt(path)
            path.chmod(0o600)
            path.write_text('{"schema":1,"schema":2}')
            with self.assertRaises(artifacts.Error):
                artifacts.read_receipt(path)


if __name__ == "__main__":
    unittest.main()
