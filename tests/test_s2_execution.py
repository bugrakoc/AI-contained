# SPDX-License-Identifier: GPL-3.0-only
import copy
from contextlib import nullcontext
import json
import socket
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch, call

from lifecycle import config as c, s2_execution as e
from lifecycle.host import HostError, MANIFEST, decode, encode, write_new
from lifecycle.s1 import parser

IMAGES = dict(inference="a"*64, webui="b"*64, execution="c"*64)
KEY_ID = "s"*25


class TransitionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.host = Mock()
        self.host.config = self.root/"config"
        self.host.data = self.root/"data"
        self.host.runtime = self.root/"runtime"
        self.host.manifest = self.host.config/MANIFEST
        for path in (self.host.config, self.host.data, self.host.runtime):
            path.mkdir(mode=0o700)
        self.value = c.fresh("core","cpu", {k:IMAGES[k] for k in c.PROFILES["core"]},"d"*32)
        self.host.read.side_effect = lambda: copy.deepcopy(self.value)
        self.host.snapshot.side_effect = lambda v: {
            k: {"unit":"inactive","container":None} for k in v["images"]}
        self.host.prop.return_value = "inactive"
        self.host.names.return_value = set()
        self.host.podman.return_value = KEY_ID
        review = patch.object(e.s2_images,"review_artifact",side_effect=lambda h,k,i:i)
        self.review = review.start()
        self.addCleanup(review.stop)

    def full(self):
        self.value = e.selection(self.value,"add",IMAGES["execution"])

    def test_roundtrip_preserves_workspace_core_images_and_other_rollback(self):
        self.value = c.upgrade(self.value)
        self.value["previous"]["webui"] = "f"*64
        full = e.selection(self.value,"add",IMAGES["execution"])
        full["volumes"]["workspace"] = "ai-contained-restored-workspace"
        removed = e.selection(full,"remove")
        self.assertEqual(removed["retained_workspace"],full["volumes"]["workspace"])
        self.assertEqual(removed["images"],self.value["images"])
        self.assertEqual(removed["previous"],self.value["previous"])
        self.assertEqual(removed["volumes"],self.value["volumes"])
        self.assertEqual(removed["identity"],full["identity"])
        self.assertEqual(e.selection(removed,"add",IMAGES["execution"]),full)
        sources = c.render(removed,self.host.config)
        self.assertNotIn(c.IPC,sources)
        self.assertNotIn(c.HELPER,sources)
        self.assertNotIn(c.container_path("execution"),sources)
        self.assertNotIn("OPEN_TERMINAL_API_KEY",sources[c.container_path("webui")])
        self.assertIn("AI_CONTAINED_EXECUTION=disabled",sources[c.container_path("webui")])

    def test_invalid_selection(self):
        for args in (("remove",None),("add","latest"),("add",None)):
            with self.subTest(args=args), self.assertRaises(HostError):
                e.selection(self.value,*args)
        self.full()
        with self.assertRaises(HostError):
            e.selection(self.value,"add",IMAGES["execution"])

    def test_preview_and_cli(self):
        plan = e.transition_plan(self.host,"add",IMAGES["execution"])
        self.assertFalse(plan["reuse_workspace"])
        self.assertFalse(plan["deletes_data"])
        self.host.inhibit.assert_not_called()
        self.host.create_secret.assert_not_called()
        self.host.create_volume.assert_not_called()
        self.assertFalse(parser().parse_args(["add","execution","--image",IMAGES["execution"]]).apply)
        self.assertTrue(parser().parse_args(["remove","execution","--apply"]).apply)

    def test_collision_and_ipc_refused(self):
        self.host.names.side_effect = lambda k: {"ai-contained-workspace"} if k=="volume" else set()
        with self.assertRaisesRegex(HostError,"already exists"):
            e.transition_plan(self.host,"add",IMAGES["execution"])
        self.host.names.side_effect = None
        (self.host.runtime/e.IPC_PATH).symlink_to(self.root/"absent")
        with self.assertRaisesRegex(HostError,"IPC path"):
            e.transition_plan(self.host,"add",IMAGES["execution"])
        self.host.inhibit.assert_not_called()

    def test_dormant_workspace_reuse(self):
        self.full()
        self.value = e.selection(self.value,"remove")
        plan = e.transition_plan(self.host,"add",IMAGES["execution"])
        self.assertTrue(plan["reuse_workspace"])
        self.host.volume.assert_called_with(self.value,"workspace")
        self.assertEqual(plan["workspace"],self.value["retained_workspace"])

    def test_denial_and_stale_plan(self):
        plan = e.transition_plan(self.host,"add",IMAGES["execution"])
        with self.assertRaisesRegex(HostError,"not authorized"):
            e.apply_transition(self.host,plan,lambda _:False,lock=nullcontext)
        self.value["volumes"]["ui"] = "ai-contained-changed-ui"
        with self.assertRaisesRegex(HostError,"plan changed"):
            e.apply_transition(self.host,plan,lambda _:True,lock=nullcontext)
        self.host.inhibit.assert_not_called()

    def test_add_creates_workspace_and_fresh_key_after_stop(self):
        plan = e.transition_plan(self.host,"add",IMAGES["execution"])
        trace = Mock()
        trace.resume.return_value = "stopped"
        self.host.create_volume = trace.volume
        self.host.create_secret = trace.secret
        with patch.object(e.data,"freeze",trace.freeze), patch.object(e.data,"quiescent"), \
                patch.object(e,"publish_transition",trace.publish), \
                patch.object(e.data,"resume",trace.resume), \
                patch.object(e.secrets,"token_urlsafe",return_value="x"*64):
            result = e.apply_transition(self.host,plan,lambda x:x=="ADD-EXECUTION",lock=nullcontext)
        self.assertEqual(trace.mock_calls,[call.freeze(self.host,plan["configuration"]),
            call.volume(plan["desired"],"workspace"),call.secret(e.KEY,"x"*64),
            call.publish(self.host,plan["configuration"],plan["desired"]),
            call.resume(self.host,plan["desired"],plan["observed"],changed=True)])
        self.assertFalse(result["runtime_validated"])

    def test_readd_does_not_create_workspace(self):
        self.full()
        self.value = e.selection(self.value,"remove")
        plan = e.transition_plan(self.host,"add",IMAGES["execution"])
        with patch.object(e.data,"freeze"), patch.object(e.data,"quiescent"), \
                patch.object(e,"publish_transition"), patch.object(e.data,"resume",return_value="stopped"):
            e.apply_transition(self.host,plan,lambda _:True,lock=nullcontext)
        self.host.create_volume.assert_not_called()
        self.host.create_secret.assert_called_once()
        self.host.volume.assert_called_with(self.value,"workspace")

    def test_remove_only_exact_credential_and_retains_workspace(self):
        self.full()
        plan = e.transition_plan(self.host,"remove")
        self.assertEqual(plan["execution_secret_id"],KEY_ID)
        with patch.object(e.data,"freeze"), patch.object(e.data,"quiescent"), \
                patch.object(e,"publish_transition") as publish, \
                patch.object(e.data,"resume",return_value="stopped"):
            result = e.apply_transition(self.host,plan,lambda x:x=="REMOVE-EXECUTION",lock=nullcontext)
        self.host.podman.assert_called_with("secret","rm",KEY_ID)
        publish.assert_called_once_with(self.host,self.value,plan["desired"])
        self.assertEqual(result["workspace"],self.value["volumes"]["workspace"])
        self.host.create_volume.assert_not_called()

    def test_changed_credential_blocks_removal(self):
        self.full()
        plan = e.transition_plan(self.host,"remove")
        with patch.object(e.data,"freeze"), patch.object(e.data,"quiescent"), \
                patch.object(e,"credential_id",side_effect=[KEY_ID,"t"*25]), \
                patch.object(e,"publish_transition") as publish:
            with self.assertRaisesRegex(HostError,"identity changed"):
                e.apply_transition(self.host,plan,lambda _:True,lock=nullcontext)
        publish.assert_not_called()
        self.assertNotIn(call("secret","rm",KEY_ID),self.host.podman.call_args_list)

    def test_failed_runtime_probe_inhibits_new_profile(self):
        self.full()
        plan = e.transition_plan(self.host,"remove")
        with patch.object(e.data,"freeze") as freeze, patch.object(e.data,"quiescent"), \
                patch.object(e,"publish_transition"), patch.object(e.data,"resume",return_value="running"), \
                patch.object(e,"verify_profile",side_effect=HostError("denial failed")):
            with self.assertRaises(HostError):
                e.apply_transition(self.host,plan,lambda _:True,lock=nullcontext)
        self.assertEqual(freeze.call_args_list,[call(self.host,plan["configuration"]),
                                                call(self.host,plan["desired"])])

    def test_publish_add_remove_exact_sources(self):
        old = self.value
        for rel,text in c.render(old,self.host.config).items():
            write_new(self.host.config/rel,text.encode(),0o700 if rel.endswith(".sh") else 0o600)
        write_new(self.host.manifest,encode(old))
        self.host.read.side_effect = lambda: decode(self.host.manifest.read_bytes())
        full = e.selection(old,"add",IMAGES["execution"])
        e.publish_transition(self.host,old,full)
        for rel,text in c.render(full,self.host.config).items():
            self.assertEqual((self.host.config/rel).read_bytes(),text.encode())
        self.assertEqual(self.host.read(),full)
        removed = e.selection(full,"remove")
        e.publish_transition(self.host,full,removed)
        for rel in (c.IPC,c.HELPER,c.container_path("execution")):
            self.assertFalse((self.host.config/rel).exists())
        self.assertEqual(self.host.read(),removed)
        self.assertFalse((self.host.config/c.PERMIT).exists())

    def test_existing_new_source_not_overwritten(self):
        old = self.value
        for rel,text in c.render(old,self.host.config).items():
            write_new(self.host.config/rel,text.encode())
        write_new(self.host.manifest,encode(old))
        path = self.host.config/c.HELPER
        write_new(path,b"foreign")
        full = e.selection(old,"add",IMAGES["execution"])
        with self.assertRaises(FileExistsError):
            e.publish_transition(self.host,old,full)
        self.assertEqual(path.read_bytes(),b"foreign")
        self.assertEqual(self.host.manifest.read_bytes(),encode(old))
        self.assertFalse((self.host.config/c.PERMIT).exists())

    def test_foreign_secret_and_ipc_consumers_fail_closed(self):
        self.host.names.return_value = {"unrelated"}
        for args,mounts,mounted in (
            (["podman","run","--secret",e.KEY,"image"],[],[]),
            (["podman","run","image"],[],[{"Name":e.KEY}]),
            ([],[],[]),
            (["podman","run","image"],[{"Type":"bind","Source":str(self.host.runtime)}],[])):
            with self.subTest(args=args,mounts=mounts):
                self.host.podman.side_effect = [json.dumps(v) for v in (args,mounts,mounted)]
                with self.assertRaises(HostError):
                    e.foreign_consumers(self.host,self.value)
        self.host.podman.side_effect = [json.dumps(v) for v in (
            ["podman","run","image"],[{"Type":"volume","Source":"/unrelated"}],[])]
        e.foreign_consumers(self.host,self.value)

    def test_active_ipc_directory_refuses_unknown_content(self):
        self.full()
        path = self.host.runtime/e.IPC_PATH
        path.mkdir()
        path.chmod(0o770)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(path/"terminal.sock"))
            e.check_ipc(self.host,self.value,{"state":"running"})
            (path/"unexpected").write_text("keep")
            with self.assertRaisesRegex(HostError,"IPC contents"):
                e.check_ipc(self.host,self.value,{"state":"running"})
            self.assertEqual((path/"unexpected").read_text(),"keep")
        with self.assertRaisesRegex(HostError,"IPC path"):
            e.check_ipc(self.host,self.value,{"state":"stopped"})

    def test_core_runtime_denial(self):
        self.host.podman.return_value = "denied"
        e.verify_profile(self.host,self.value)
        self.host.podman.return_value = "unexpected"
        with self.assertRaisesRegex(HostError,"denial"):
            e.verify_profile(self.host,self.value)


if __name__ == "__main__":
    unittest.main()
