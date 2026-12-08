# SPDX-License-Identifier: GPL-3.0-only
"""Read-only package maintenance for a verified stopped deployment."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import package_state as state, package_cli
from lifecycle import maintenance
from lifecycle import package_operations as python_ops, package_apt_operations as apt
from test_package_operations import observed, evidence, locked
from test_package_apt_operations import value


def stopped():
    result=observed()
    result.update(single_healthy_deployment=False,detected_healthy_role=None,
                  services_by_role={role:{name:{"unit_state":"inactive","container_health":None}
                                         for name in ("inference","webui","execution")}
                                    for role in ("legacy","new")})
    return result


def query(*args):
    return "" if args[0]=="list-jobs" else "inactive"


class StoppedMaintenanceTests(unittest.TestCase):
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

    def test_stopped_all_backends_and_distinct_digest(self):
        before=observed()
        after=stopped()
        for factory,data in ((python_ops.acquisition_plan,locked()),
                             (apt.acquisition_plan,value()),
                             (apt.resolution_plan,value()["request"])):
            a=factory(data,evidence(),before)
            b=factory(data,evidence(),after)
            self.assertEqual(a["deployment_state"],"active")
            self.assertEqual(b["deployment_state"],"stopped")
            self.assertNotEqual(a["plan_sha256"],b["plan_sha256"])
            self.assertFalse(b["activation_authorized"])

    def test_bad_transaction_rejected(self):
        for changes in ({"completed":[]},{"pending":"validate_new"},
                        {"activated":False},{"rolled_back":True},{"rollback":{}}):
            x=stopped()
            x["transaction"].update(changes)
            with self.subTest(changes=changes),self.assertRaises(state.Error):
                state.mode(x)

    def test_partial_health_or_errors_rejected(self):
        for field,val in (("unit_state","active"),("container_health","exited unhealthy")):
            x=stopped()
            x["services_by_role"]["new"]["execution"][field]=val
            with self.assertRaises(state.Error):
                state.mode(x)
        for field,val in (("guard_integrity","failed"),("permitted_role","legacy"),
                          ("transaction_integrity","failed"),("observation_errors",[{}])):
            with self.assertRaises(state.Error):
                state.mode(dict(stopped(),**{field:val}))

    def test_stopped_no_active_image_inspection(self):
        podman=Mock(return_value="unrelated-container")
        self.assertEqual(state.verify(stopped(),query,podman,"a"*64),"stopped")
        self.assertEqual(podman.call_count,2)
        for call in podman.call_args_list:
            self.assertEqual(call.args,("ps","--all","--format","{{.Names}}"))

    def test_stopped_job_target_ipc_or_container_blocks(self):
        for unit in ("ai-contained.target","ai-contained-ipc.service","ai-contained-m2.target"):
            def bad(*args):
                return "active" if args[0]=="show" and args[1]==unit else query(*args)
            with self.subTest(unit=unit),self.assertRaises(state.Error):
                state.verify(stopped(),bad,Mock(return_value=""),"a"*64)
        with self.assertRaises(state.Error):
            state.verify(stopped(),lambda *args:"42 ai-contained.target start waiting"
                         if args[0]=="list-jobs" else query(*args),Mock(return_value=""),"a"*64)
        for name in ("ai-contained-execution","ai-contained-m1-core","ai-contained-m2-webui"):
            with self.assertRaises(state.Error):
                state.verify(stopped(),query,Mock(return_value=name),"a"*64)

    def test_stopped_snapshot_drift_blocks(self):
        podman=Mock(side_effect=["","ai-contained-execution"])
        with self.assertRaises(state.Error):
            state.verify(stopped(),query,podman,"a"*64)

    def test_stopped_resolution_cli_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"request.json"
            path.write_text(json.dumps(value()["request"]))
            show=Mock()
            with patch.object(maintenance, "package_context", return_value=(stopped(), evidence(),
                      evidence()["components"]["execution"]["image_id"])), \
                 patch.object(package_cli.migration_status,"report",return_value=stopped()):
                package_cli.run("resolve-plan",path,Path(tmp),host_check=Mock(),
                    query=query,podman=Mock(return_value=""),exists=Mock(),
                    interactive=False,ask=Mock(),show=show)
            result=show.call_args.args[0]
            self.assertEqual(result["deployment_state"],"stopped")
            self.assertFalse(result["package_archives_authorized"])
