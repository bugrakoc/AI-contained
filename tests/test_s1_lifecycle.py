# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import config as c, s1
from lifecycle.host import HostError, scope, write_new, decode, unit_for, unit_paths

IMAGES={"inference":"a"*64,"webui":"b"*64,"execution":"c"*64}


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.value=c.fresh("local","cpu",IMAGES,"d"*32)
        self.host=Mock()
        self.host.config=self.root
        self.host.manifest=self.root/"installation.json"
        self.host.preflight.return_value={"passed":True}
        self.host.read.return_value=self.value
        self.host.snapshot.return_value={
            k:{"unit":"inactive","container":None} for k in IMAGES}

    def test_plan_no_mutation(self):
        plan=s1.install_plan(self.host,self.value)
        self.assertEqual(plan["configuration"],self.value)
        self.host.create_volume.assert_not_called()
        self.host.create_secret.assert_not_called()
        self.host.system.assert_not_called()
        self.assertFalse(self.host.manifest.exists())

    def test_install_denial_and_changed_plan(self):
        plan=s1.install_plan(self.host,self.value)
        secret_input=Mock(return_value=("admin@example.test","long-password"))
        with self.assertRaises(HostError):
            s1.apply_install(self.host,self.value,plan,lambda _:False,secret_input,lock=nullcontext)
        secret_input.assert_not_called()
        self.host.preflight.return_value={"passed":False}
        with self.assertRaises(HostError):
            s1.apply_install(self.host,self.value,plan,lambda _:True,secret_input,lock=nullcontext)
        self.host.create_volume.assert_not_called()

    def test_scope_and_webui_dependencies(self):
        plan=s1.operation_plan(self.host,"start","webui")
        self.assertEqual(plan["units"],("ai-contained-webui.service",))
        self.assertEqual(set(plan["verify_components"]),set(IMAGES))
        repair=s1.operation_plan(self.host,"repair","inference")
        self.assertEqual(repair["units"],("ai-contained-inference.service",))
        self.host.system.assert_not_called()

    def test_stop_does_not_need_image_or_provision(self):
        plan=s1.operation_plan(self.host,"stop","execution")
        self.host.images.assert_not_called()
        with patch.object(s1,"stop_checked") as stop:
            s1.routine(self.host,plan,lock=nullcontext)
            stop.assert_called_once_with(self.host,self.value,("ai-contained-execution.service",))
        self.host.create_volume.assert_not_called()

    def test_stale_operation_rejected(self):
        plan=s1.operation_plan(self.host,"repair","webui")
        self.host.snapshot.return_value={}
        with self.assertRaises(HostError):
            s1.routine(self.host,plan,lock=nullcontext)
        self.host.system.assert_not_called()

    def test_core_rejects_execution_scope(self):
        v=c.fresh("core","cpu",{k:v for k,v in IMAGES.items() if k!="execution"},"e"*32)
        with self.assertRaises(HostError):
            scope(v,"execution")

    def test_exclusive_publication_and_duplicate_keys(self):
        path=self.root/"state"
        write_new(path,b"approved")
        with self.assertRaises(FileExistsError):
            write_new(path,b"replacement")
        self.assertEqual(path.read_bytes(),b"approved")
        with self.assertRaises(HostError):
            decode(b'{"schema":1,"schema":2}')

    def test_quadlet_network_service_name(self):
        self.assertEqual(unit_for(c.NETWORK),"ai-contained-network.service")
        files=c.render(self.value,self.root)
        self.assertEqual(set(unit_paths(files)), {
            "ai-contained-network.service","ai-contained.target","ai-contained-ipc.service",
            "ai-contained-inference.service","ai-contained-webui.service","ai-contained-execution.service",
        })

    def test_stop_checks_actual_container_state(self):
        self.host.prop.return_value="inactive"
        self.host.snapshot.side_effect=[
            self.host.snapshot.return_value,
            dict(self.host.snapshot.return_value,execution={
                "unit":"inactive","container":{"state":"running","health":"healthy"}}),
        ]
        with self.assertRaisesRegex(HostError,"Container stop not established"):
            s1.stop_checked(self.host,self.value,("ai-contained-execution.service",))
        self.host.resources.assert_not_called()

    def test_start_refuses_running_orphan_container(self):
        self.host.snapshot.return_value["execution"]={
            "unit":"inactive","container":{"state":"running","health":"healthy"}}
        plan=s1.operation_plan(self.host,"start","execution")
        with self.assertRaisesRegex(HostError,"Container and unit state differ"):
            s1.routine(self.host,plan,lock=nullcontext)
        self.host.system.assert_not_called()
