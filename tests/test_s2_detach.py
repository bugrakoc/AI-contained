# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import config as c, s1, s2_detach as d
from lifecycle.host import HostError, MANIFEST, NETWORK, NETWORK_UNIT, decode, encode, unit_paths, write_new

IMAGES = dict(inference="a"*64, webui="b"*64, execution="c"*64)


class DetachTests(unittest.TestCase):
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
        self.host.read.side_effect = lambda: decode(self.host.manifest.read_bytes())
        self.host.prop.return_value = "inactive"
        self.host.snapshot.side_effect = lambda v: {
            k: {"unit":"inactive","container":None} for k in v["images"]}
        self.host.project_sources.side_effect = lambda: {
            rel for rel in self.files if not rel.endswith(".sh") and
            (self.host.config/rel).exists()}
        self.host.project_units.side_effect = lambda: set(unit_paths({
            rel: text for rel, text in self.files.items()
            if (self.host.config/rel).exists()}))
        self.host.names.side_effect = lambda k: {NETWORK} if k=="network" else set()
        self.host.podman.side_effect = lambda *a, **kw: "f"*64 if a[0]=="network" else "s"*25
        self.host.volume.side_effect = lambda v,k: self.root/"volumes"/d.data.mappings(v)[k]
        self.host.verify_sources.side_effect = lambda v: c.render(v,self.host.config)
        review = patch.object(d.s2_images,"review_artifact",side_effect=lambda h,k,i:i)
        self.review = review.start()
        self.addCleanup(review.stop)

    def fixture(self, profile="local", detached=False):
        value = c.fresh(profile,"cpu",{k:IMAGES[k] for k in c.PROFILES[profile]},"d"*32)
        value = c.upgrade(value)
        value["previous"]["webui"] = "e"*64
        value["volumes"]["ui"] = "ai-contained-restored-ui"
        if profile=="core":
            value["retained_workspace"] = "ai-contained-retained-workspace"
        self.files = c.render(value,self.host.config)
        if detached:
            value = d.selection(value,"uninstall")
        else:
            for rel, text in self.files.items():
                write_new(self.host.config/rel,text.encode(),0o700 if rel.endswith(".sh") else 0o600)
        write_new(self.host.manifest,encode(value))
        return value

    def test_state_selection_preserves_every_other_field(self):
        for profile in c.PROFILES:
            value = c.fresh(profile,"cpu",{k:IMAGES[k] for k in c.PROFILES[profile]},"d"*32)
            expected = c.upgrade(value)
            detached = d.selection(value,"uninstall")
            self.assertEqual(d.selection(detached,"reinstall"),expected)
            with self.assertRaises(HostError):
                d.selection(detached,"uninstall")
            with self.assertRaises(HostError):
                d.selection(expected,"reinstall")

    def test_preview_never_mutates(self):
        value = self.fixture()
        plan = d.detach_plan(self.host,"uninstall")
        self.assertEqual(plan["configuration"],value)
        self.assertFalse(plan["starts_deployment"])
        self.assertFalse(plan["deletes_data"])
        self.assertEqual(plan["retained"]["network_id"],"f"*64)
        self.host.system.assert_not_called()
        self.host.inhibit.assert_not_called()
        self.assertFalse(getattr(s1.parser().parse_args(["uninstall"]),"dry_run",False))
        self.assertTrue(s1.parser().parse_args(["install","--dry-run"]).dry_run)

    def test_rejected_and_stale_plan(self):
        self.fixture()
        plan = d.detach_plan(self.host,"uninstall")
        with self.assertRaisesRegex(HostError,"not authorized"):
            d.apply_detach(self.host,plan,lambda _:False,lock=nullcontext)
        self.host.podman.side_effect = lambda *a, **kw: "e"*64 if a[0]=="network" else "s"*25
        with self.assertRaisesRegex(HostError,"plan changed"):
            d.apply_detach(self.host,plan,lambda _:True,lock=nullcontext)
        self.host.inhibit.assert_not_called()

    def test_roundtrip_full_exact_sources_and_retained_state(self):
        self.roundtrip("local")

    def test_roundtrip_core_retained_workspace(self):
        self.roundtrip("core")

    def roundtrip(self, profile):
        value = self.fixture(profile)
        plan = d.detach_plan(self.host,"uninstall")
        with patch.object(d.data,"freeze"):
            result = d.apply_detach(self.host,plan,lambda x:x=="UNINSTALL",lock=nullcontext)
        self.assertEqual(result["state"],"detached")
        self.assertEqual(self.host.read(),d.selection(value,"uninstall"))
        self.assertTrue(result["network_retained"])
        for rel in self.files:
            self.assertFalse((self.host.config/rel).exists())
        self.host.system.assert_any_call("stop",NETWORK_UNIT,timeout=180)
        self.host.system.assert_any_call("daemon-reload")
        restore = d.detach_plan(self.host,"reinstall")
        result = d.apply_detach(self.host,restore,lambda x:x=="REINSTALL",lock=nullcontext)
        self.assertEqual(result["state"],"installed")
        self.assertEqual(self.host.read(),value)
        for rel, text in self.files.items():
            self.assertEqual((self.host.config/rel).read_bytes(),text.encode())
        self.assertFalse((self.host.config/c.PERMIT).exists())
        self.host.permit.assert_not_called()
        self.host.create_volume.assert_not_called()
        self.host.create_secret.assert_not_called()
        self.assertFalse(any(call.args and call.args[0]=="start" for call in self.host.system.call_args_list))
        self.assertFalse(any("rm" in call.args for call in self.host.podman.call_args_list))

    def test_detached_status_and_doctor(self):
        value = self.fixture("core",detached=True)
        result = d.inspect_detached(self.host,value)
        self.assertEqual(result["state"],"detached")
        self.assertEqual(result["retained_workspace"],value["retained_workspace"])
        with patch("sys.stdout",new_callable=io.StringIO) as output:
            self.assertEqual(s1.main(["--json","status"],host=self.host),0)
        self.assertEqual(decode(output.getvalue())["state"],"detached")
        with patch("sys.stdout",new_callable=io.StringIO) as output:
            self.assertEqual(s1.main(["--json","doctor"],host=self.host),0)
        self.assertFalse(decode(output.getvalue())["runtime_validated"])

    def test_detached_refuses_permit_sources_units_containers_and_ipc(self):
        value = self.fixture(detached=True)
        permit = self.host.config/c.PERMIT
        write_new(permit,b"")
        with self.assertRaisesRegex(HostError,"inhibited"):
            d.inspect_detached(self.host,value)
        permit.unlink()
        rel = c.HELPER
        write_new(self.host.config/rel,b"foreign")
        with self.assertRaisesRegex(HostError,"source"):
            d.inspect_detached(self.host,value)
        (self.host.config/rel).unlink()
        with patch.object(self.host,"project_units",return_value={"ai-contained-webui.service"}):
            with self.assertRaisesRegex(HostError,"loaded"):
                d.inspect_detached(self.host,value)
        with patch.object(self.host,"names",return_value={"ai-contained-execution"}):
            with self.assertRaisesRegex(HostError,"container"):
                d.inspect_detached(self.host,value)
        (self.host.runtime/d.execution.IPC_PATH).mkdir()
        with self.assertRaisesRegex(HostError,"IPC"):
            d.inspect_detached(self.host,value)

    def test_uninstall_refuses_foreign_file_bytes(self):
        self.fixture()
        plan = d.detach_plan(self.host,"uninstall")
        path = self.host.config/c.HELPER
        path.write_bytes(b"foreign")
        with patch.object(d.data,"freeze"):
            with self.assertRaises(HostError):
                d.uninstall(self.host,plan)
        self.assertEqual(path.read_bytes(),b"foreign")
        self.assertEqual(self.host.read()["state"],"installed")

    def test_bad_mode_refused_in_preview(self):
        self.fixture()
        path = self.host.config/c.HELPER
        path.chmod(0o600)
        with self.assertRaisesRegex(HostError,"bytes or mode"):
            d.detach_plan(self.host,"uninstall")
        self.host.inhibit.assert_not_called()
        self.host.system.assert_not_called()

    def test_reinstall_refuses_missing_artifact(self):
        self.fixture(detached=True)
        self.review.side_effect = HostError("missing reviewed artifact")
        with self.assertRaisesRegex(HostError,"missing"):
            d.detach_plan(self.host,"reinstall")
        self.host.system.assert_not_called()

    def test_reinstall_failure_does_not_publish_installed_manifest(self):
        value = self.fixture(detached=True)
        plan = d.detach_plan(self.host,"reinstall")
        self.host.effective.side_effect = HostError("unverified generated units")
        with self.assertRaises(HostError):
            d.apply_detach(self.host,plan,lambda _:True,lock=nullcontext)
        self.assertEqual(self.host.read(),value)
        self.assertFalse((self.host.config/c.PERMIT).exists())
        self.host.permit.assert_not_called()

    def test_network_disappearance_blocks_detachment(self):
        self.fixture()
        plan = d.detach_plan(self.host,"uninstall")
        self.host.names.side_effect = lambda _: set()
        with patch.object(d.data,"freeze"):
            with self.assertRaisesRegex(HostError,"identity changed"):
                d.uninstall(self.host,plan)
        self.assertEqual(self.host.read()["state"],"installed")
        self.assertTrue((self.host.config/c.NETWORK).exists())

    def test_ipc_only_foreign_check_does_not_read_secret_metadata(self):
        self.fixture()
        self.host.names.side_effect = None
        self.host.names.return_value = {"foreign"}
        self.host.podman.side_effect = None
        self.host.podman.return_value = "[]"
        d.execution.foreign_consumers(self.host,self.host.read(),check_secrets=False)
        self.host.podman.assert_called_once_with("container","inspect","--format","{{json .Mounts}}","foreign")


if __name__ == "__main__":
    unittest.main()
