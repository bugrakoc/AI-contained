# SPDX-License-Identifier: GPL-3.0-only
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import config as c, s2_data as data
from lifecycle.host import Host, HostError, directory

IMAGES = dict(inference="a"*64, webui="b"*64, execution="c"*64)


class IntegratedGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.host = Host(config_root=self.root/"config", data_root=self.root/"data")
        self.host.runtime = self.root/"runtime"
        self.host.runtime.mkdir()
        self.value = c.fresh("local","cpu",IMAGES,"d"*32)
        self.host.names = Mock(return_value={"unrelated","ai-contained-webui"})
        self.host.volume = Mock(side_effect=lambda v,k:self.root/"volumes"/k/"_data")
        self.host.podman = Mock()

    def mount(self, source, kind="bind"):
        self.host.podman.return_value = json.dumps([{"Type":kind,"Source":str(source)}])

    def test_foreign_parent_child_and_exact_mounts_refused(self):
        path = self.root/"volumes"/"ui"/"_data"
        for source in (path, path.parent, path/"sub", self.root, self.host.runtime):
            with self.subTest(source=source):
                self.mount(source)
                with self.assertRaisesRegex(HostError,"overlaps"):
                    self.host.maintenance_mounts(self.value)

    def test_unrelated_mount_allowed_and_only_metadata_read(self):
        self.mount(self.root/"unrelated","volume")
        self.host.maintenance_mounts(self.value)
        self.host.podman.assert_called_once_with("container","inspect","--format",
                                                "{{json .Mounts}}","unrelated")

    def test_dormant_workspace_overlap_refused(self):
        core = c.upgrade(c.fresh("core","cpu",{k:IMAGES[k] for k in c.PROFILES["core"]},"d"*32))
        core["retained_workspace"] = "ai-contained-retained-workspace"
        self.mount(self.root/"volumes"/"workspace")
        with self.assertRaisesRegex(HostError,"overlaps"):
            self.host.maintenance_mounts(core)

    def test_no_foreign_containers_skips_mount_inspection(self):
        self.host.names.return_value = {"ai-contained-webui"}
        self.host.maintenance_mounts(self.value)
        self.host.volume.assert_not_called()
        self.host.podman.assert_not_called()

    def test_unknown_mount_metadata_refused(self):
        self.host.podman.return_value = json.dumps([{"Type":"bind","Source":"relative"}])
        with self.assertRaisesRegex(HostError,"Unverified"):
            self.host.maintenance_mounts(self.value)

    def test_ipc_guard_refuses_unexpected_objects_and_stopped_residue(self):
        path = self.host.runtime/"ai-contained-ipc"
        path.mkdir()
        path.chmod(0o770)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(path/"terminal.sock"))
            self.host.maintenance_ipc(self.value)
            with self.assertRaisesRegex(HostError,"inactive"):
                self.host.maintenance_ipc(self.value,stopped=True)
            (path/"unexpected").write_text("retain")
            with self.assertRaisesRegex(HostError,"Unexpected IPC contents"):
                self.host.maintenance_ipc(self.value)
            self.assertEqual((path/"unexpected").read_text(),"retain")

    def test_freeze_inhibits_but_does_not_stop_unknown_ipc(self):
        host = Mock()
        host.maintenance_ipc.side_effect = HostError("unexpected file")
        with patch("lifecycle.s1.stop_checked") as stop:
            with self.assertRaises(HostError):
                data.freeze(host,self.value)
        host.inhibit.assert_called_once()
        stop.assert_not_called()

    def test_created_directory_syncs_parent(self):
        path = self.root/"new"/"nested"
        with patch("lifecycle.host.sync_directory") as sync:
            directory(path,create=True,private=True)
        self.assertEqual([call.args[0] for call in sync.call_args_list],
                         [self.root,self.root/"new"])


if __name__ == "__main__":
    unittest.main()
