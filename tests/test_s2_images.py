# SPDX-License-Identifier: GPL-3.0-only
import copy
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch, call

from lifecycle import config as c, core_build, s2_images as images
from lifecycle.host import HostError, MANIFEST
from lifecycle.s1 import parser

IMAGES = dict(inference="a"*64, webui="b"*64, execution="c"*64)
NEXT = "e"*64
BACKUP = "s2-backup-"+"f"*16


class ImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.host = Mock()
        self.host.config = root/"config"
        self.host.data = root/"data"
        self.host.manifest = self.host.config/MANIFEST
        self.host.config.mkdir(mode=0o700)
        self.host.data.mkdir(mode=0o700)
        self.value = c.fresh("local", "cpu", IMAGES, "d"*32)
        self.host.read.side_effect = lambda: copy.deepcopy(self.value)
        self.host.prop.return_value = "inactive"
        self.host.snapshot.side_effect = lambda v: {
            k: {"unit": "inactive", "container": None} for k in v["images"]}
        self.host.podman.return_value = "0 1000 1"
        self.host.names.return_value = set()
        self.review = patch.object(images, "review_artifact", side_effect=lambda h,k,i:i)
        self.review_mock = self.review.start()
        self.addCleanup(self.review.stop)

    def plan(self):
        return images.image_plan(self.host, "update", "webui", NEXT, BACKUP)

    def test_selection_and_rollback_all_components(self):
        for component in IMAGES:
            with self.subTest(component=component):
                after = images.selection(self.value, "update", component, NEXT)
                self.assertEqual(after["images"], dict(IMAGES, **{component:NEXT}))
                self.assertEqual(after["previous"][component], IMAGES[component])
                self.assertEqual(after["volumes"], self.value["volumes"])
                self.assertEqual(after["identity"], self.value["identity"])
                self.assertEqual(c.secret_names(after), c.secret_names(self.value))
                old_files = c.render(self.value, "/fixture/config")
                new_files = c.render(after, "/fixture/config")
                self.assertEqual({k for k in old_files if old_files[k] != new_files[k]},
                                 {c.container_path(component)})
                back = images.selection(after, "rollback-image", component)
                self.assertEqual(back["images"], IMAGES)
                self.assertEqual(back["previous"][component], NEXT)
        self.assertEqual(self.value["schema"], 1)
        self.assertEqual(self.value["images"], IMAGES)

    def test_invalid_selection(self):
        for op, component, image in (("update","webui","latest"),
                ("update","webui",IMAGES["webui"]), ("update","other",NEXT),
                ("rollback-image","webui",None), ("rollback-image","webui",NEXT)):
            with self.subTest(op=op,component=component,image=image), self.assertRaises(HostError):
                images.selection(self.value, op, component, image)
        core = c.fresh("core","cpu", {k:IMAGES[k] for k in c.PROFILES["core"]},"d"*32)
        with self.assertRaises(HostError):
            images.selection(core,"update","execution",NEXT)
        with self.assertRaises(c.ConfigError):
            images.selection(self.value,"update","webui",IMAGES["inference"])

    def test_no_previous_image_diagnostic(self):
        with self.assertRaisesRegex(HostError, "No previous image recorded for webui"):
            images.selection(self.value, "rollback-image", "webui")

    def test_proposed_image_inspection_diagnostic(self):
        self.host.images.side_effect = [None, HostError("Local command failed: podman")]
        with self.assertRaisesRegex(HostError, "Proposed local image could not be verified for webui"):
            self.plan()
        self.host.inhibit.assert_not_called()

    def test_preview_and_cli(self):
        plan = self.plan()
        self.assertFalse(plan["downloads"])
        self.assertEqual(plan["backup"]["keys"], ["cache","ollama-state","ui","workspace"])
        self.assertEqual(plan["backup"]["backup"], BACKUP)
        self.host.inhibit.assert_not_called()
        self.host.system.assert_not_called()
        self.assertFalse(getattr(parser().parse_args(["update","webui"]),"dry_run",False))
        self.assertTrue(parser().parse_args(["rollback","execution","--dry-run"]).dry_run)

    def test_missing_or_unreviewed_image_refused_before_mutation(self):
        self.host.images.side_effect = HostError("missing")
        with self.assertRaises(HostError):
            self.plan()
        self.host.images.side_effect = None
        self.review_mock.side_effect = core_build.BuildError("invalid receipt")
        with self.assertRaises(core_build.BuildError):
            self.plan()
        self.host.inhibit.assert_not_called()

    def test_rejected_and_stale_plan(self):
        plan = self.plan()
        with self.assertRaisesRegex(HostError,"not authorized"):
            images.apply_image(self.host,plan,lambda _:False,lock=nullcontext)
        self.value["volumes"]["ui"] = "ai-contained-other-ui"
        with self.assertRaisesRegex(HostError,"changed"):
            images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        self.host.inhibit.assert_not_called()

    def test_backup_before_publication_and_stopped_result(self):
        plan = self.plan()
        trace = Mock()
        trace.resume.return_value = "stopped"
        with patch.object(images.data,"freeze",trace.freeze), \
                patch.object(images.data,"create_archives",trace.backup), \
                patch.object(images.data,"quiescent",trace.quiet), \
                patch.object(images.data,"publish_same_profile",trace.publish), \
                patch.object(images.data,"resume",trace.resume):
            result = images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        self.assertEqual(trace.mock_calls,[call.freeze(self.host,plan["configuration"]),
            call.backup(self.host,plan["backup"]), call.quiet(self.host,plan["configuration"]),
            call.publish(self.host,plan["configuration"],plan["desired"]),
            call.resume(self.host,plan["desired"],plan["observed"],changed=True)])
        self.assertFalse(result["runtime_validated"])
        self.assertEqual(result["previous"],IMAGES["webui"])

    def test_coordinated_update_uses_one_backup_and_publication(self):
        chosen={"webui":"e"*64,"execution":"f"*64}
        plan=images.image_plan(self.host,"update",tuple(chosen),chosen,BACKUP)
        self.assertEqual(plan["desired"]["previous"]["execution"],IMAGES["execution"])
        with patch.object(images.data,"freeze") as freeze, \
             patch.object(images.data,"create_archives") as backup, \
             patch.object(images.data,"quiescent"), \
             patch.object(images.data,"publish_same_profile") as publish, \
             patch.object(images.data,"resume",return_value="stopped"):
            result=images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        freeze.assert_called_once()
        backup.assert_called_once()
        publish.assert_called_once()
        self.assertEqual(result["image"],chosen)

    def test_backup_failure_prevents_switch(self):
        plan = self.plan()
        with patch.object(images.data,"freeze"), \
                patch.object(images.data,"create_archives",side_effect=HostError("disk full")), \
                patch.object(images.data,"publish_same_profile") as publish, \
                patch.object(images.data,"resume") as resume:
            with self.assertRaises(HostError):
                images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        publish.assert_not_called()
        resume.assert_not_called()

    def test_changed_receipt_after_backup_prevents_switch(self):
        plan = self.plan()
        self.review_mock.side_effect = [IMAGES["webui"], NEXT, IMAGES["webui"], "0"*64]
        with patch.object(images.data,"freeze"), patch.object(images.data,"create_archives"), \
                patch.object(images.data,"quiescent"), \
                patch.object(images.data,"publish_same_profile") as publish:
            with self.assertRaisesRegex(HostError,"evidence changed"):
                images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        publish.assert_not_called()

    def test_partial_publication_not_replayed(self):
        plan = self.plan()
        with patch.object(images.data,"freeze"), patch.object(images.data,"create_archives"), \
                patch.object(images.data,"quiescent"), \
                patch.object(images.data,"publish_same_profile",side_effect=OSError("partial")) as publish, \
                patch.object(images.data,"resume") as resume:
            with self.assertRaises(OSError):
                images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        publish.assert_called_once()
        resume.assert_not_called()

    def test_failed_activation_reverts_only_configuration(self):
        plan = self.plan()
        with patch.object(images.data,"freeze"), patch.object(images.data,"create_archives"), \
                patch.object(images.data,"quiescent") as quiet, \
                patch.object(images.data,"publish_same_profile") as publish, \
                patch.object(images.data,"resume",side_effect=HostError("health")) as resume:
            with self.assertRaises(HostError):
                images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        self.assertEqual(publish.call_args_list,[call(self.host,plan["configuration"],plan["desired"]),
                                               call(self.host,plan["desired"],plan["configuration"])])
        self.assertEqual(quiet.call_args_list,[call(self.host,plan["configuration"]),
                                             call(self.host,plan["desired"])])
        resume.assert_called_once()

    def test_unverified_containment_blocks_reversal(self):
        plan = self.plan()
        with patch.object(images.data,"freeze"), patch.object(images.data,"create_archives"), \
                patch.object(images.data,"quiescent",side_effect=[None,HostError("still running")]), \
                patch.object(images.data,"publish_same_profile") as publish, \
                patch.object(images.data,"resume",side_effect=HostError("health")) as resume:
            with self.assertRaises(HostError):
                images.apply_image(self.host,plan,lambda _:True,lock=nullcontext)
        publish.assert_called_once()
        resume.assert_called_once()


class ArtifactPolicyTests(unittest.TestCase):
    def test_matching_runtime_policy_both_core_components_and_execution(self):
        host = Mock()
        for component in IMAGES:
            with self.subTest(component=component):
                if component == "execution":
                    paths = ("execution/Containerfile","execution/install.sh")
                else:
                    paths = tuple("core/"+n for n in (
                        "Containerfile."+component, "Containerfile."+component+"-m2",
                        *core_build.INPUTS[component]))
                inputs = {p: core_build.preview.digest((core_build.ROOT/p).read_bytes()) for p in paths}
                plan = {"plan_sha256": "f"*64, "inputs": inputs,
                        "acquisition": {"inputs":inputs}, "ollama_source": {}}
                with patch.object(images.artifacts,"read",return_value={"plan":plan}) as read:
                    self.assertEqual(images.review_artifact(host,component,NEXT),"f"*64)
                    read.assert_called_once_with(host.data,NEXT,component,host.podman)
                    inputs[paths[0]] = "0"*64
                    with self.assertRaisesRegex(HostError,"policy differs"):
                        images.review_artifact(host,component,NEXT)

    def test_legacy_inference_and_experimental_candidate_refused(self):
        host = Mock()
        for plan in ({"experimental":True}, {"inputs":{}}):
            with patch.object(images.artifacts,"read",return_value={"plan":plan}):
                with self.assertRaises(HostError):
                    images.review_artifact(host,"inference",NEXT)


class ImageReceiptDiagnosticTests(unittest.TestCase):
    def test_missing_receipt_diagnostic(self):
        with patch.object(images.artifacts, "read", side_effect=FileNotFoundError("private path")):
            with self.assertRaisesRegex(HostError, "No local build receipt for inference"):
                images.review_artifact(Mock(), "inference", NEXT)

    def test_wrong_component_diagnostic(self):
        with patch.object(images.artifacts, "read", side_effect=core_build.BuildError(
                "Artifact receipt component or image differs")):
            with self.assertRaisesRegex(HostError, "Artifact receipt component or image differs: inference"):
                images.review_artifact(Mock(), "inference", NEXT)

    def test_untrusted_error_text_not_exposed(self):
        with patch.object(images.artifacts, "read", side_effect=core_build.BuildError("private detail")):
            with self.assertRaises(HostError) as ctx:
                images.review_artifact(Mock(), "inference", NEXT)
            self.assertEqual(str(ctx.exception), "Local build receipt validation failed: inference")


if __name__ == "__main__":
    unittest.main()
