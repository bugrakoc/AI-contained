# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lifecycle import migration_host_preflight as p, migration_status as status
from lifecycle import migration_registry as r, migration_mapping as m


class PreflightTests(unittest.TestCase):
    def test_historical_lineage_is_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaises((p.Error,OSError)):
                p.baseline(r.Registry(root/"registry"),root/"missing-history")
            self.assertFalse((root/"registry").exists())

    def test_empty_registry_uses_historical_mapping_not_original_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            volumes={**m.adoption.VOLUMES,**{k:"ai-contained-m3-rollback-"+"a"*24+"-"+k for k in m.WRITABLE}}
            historical={"volumes":volumes}
            with patch.object(p,"read_historical",return_value=historical):
                result,ref=p.baseline(r.Registry(root/"registry"),root/"history")
            self.assertEqual(result,historical)
            self.assertIsNone(ref)
            self.assertFalse((root/"registry").exists())

    def test_unfinished_registry_refuses_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            registry=r.Registry(root/"registry")
            registry.initialize()
            plan=r.plan("a"*32,None,m.adoption.VOLUMES,{k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
            registry.begin(plan,"MIGRATE "+plan["plan_sha256"],plan["source_volumes"])
            with patch.object(p,"read_historical",return_value={}):
                with self.assertRaises(p.Error):
                    p.baseline(registry,root/"history")

    def test_live_assertion_must_match_actual_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            config=Path(tmp)
            root=p.guard.selector_path(config)
            (root/"legacy").mkdir(parents=True)
            (root/"legacy/legacy.permit").touch()
            (root/"active").symlink_to("legacy")
            def bus(*args):
                if args[0]=="call":
                    return 'o "/org/freedesktop/systemd1/unit/x"'
                return 'a(sbbsi) 1 "AssertPathExists" false false "'+str(root/"active/legacy.permit")+'" 1'
            self.assertTrue(p.live_assert(config,"x","legacy",bus))
            with self.assertRaises(p.Error):
                p.live_assert(config,"x","new",bus)

    def test_live_assertion_supports_new_permission_and_both_fenced(self):
        with tempfile.TemporaryDirectory() as tmp:
            config=Path(tmp)
            root=p.guard.selector_path(config)
            (root/"new").mkdir(parents=True)
            (root/"new/new.permit").touch()
            (root/"active").symlink_to("new")
            def bus(*args):
                if args[0]=="call":
                    return 'o "/org/freedesktop/systemd1/unit/x"'
                return 'a(sbbsi) 1 "AssertPathExists" false false "'+str(root/"active/new.permit")+'" 1'
            self.assertTrue(p.live_assert(config,"x","new",bus,permitted="new"))
            with self.assertRaises(p.Error):
                p.live_assert(config,"x","new",bus,permitted=None)
            (root/"active").unlink()
            self.assertTrue(p.live_assert(config,"x","new",bus,permitted=None))

    def test_live_network_rejects_foreign_consumer(self):
        def podman(*args):
            if args[:2]==("ps","--all"):
                return "foreign"
            return {"{{json .Subnets}}":'[{"subnet":"10.203.71.0/29","gateway":"10.203.71.1"}]',
                    "{{.Internal}}":"true","{{.DNSEnabled}}":"false","{{.IPv6Enabled}}":"false"}[args[3]]
        with self.assertRaises(p.Error):
            p.verify_live_network(podman)


class StatusTests(unittest.TestCase):
    def test_healthy_new_role_is_reported_without_legacy_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            names=set(status.runtime.names_for("new").values())
            def query(*args):
                return "active" if args[1].removesuffix(".service") in names else "inactive"
            def podman(*args):
                return "\n".join(sorted(names)) if args[0]=="ps" else "running healthy"
            with patch.object(status.os.path,"lexists",side_effect=[True,False]), \
                 patch.object(status.guard,"verify",return_value="new"):
                data=status.report(root,r.Registry(root/"registry"),query,podman)
            self.assertEqual(data["detected_healthy_role"],"new")
            self.assertTrue(data["single_healthy_deployment"])

    def test_both_roles_never_report_single_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            names=set(status.runtime.names_for("new").values())|set(status.runtime.names_for("legacy").values())
            def podman(*args):
                return "\n".join(sorted(names)) if args[0]=="ps" else "running healthy"
            data=status.report(root,r.Registry(root/"registry"),lambda *a:"active",podman)
            self.assertFalse(data["single_healthy_deployment"])

    def test_permitted_role_mismatch_is_unhealthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            names=set(status.runtime.names_for("legacy").values())
            def query(*args):
                return "active" if args[1].removesuffix(".service") in names else "inactive"
            def podman(*args):
                return "\n".join(sorted(names)) if args[0]=="ps" else "running healthy"
            with patch.object(status.os.path,"lexists",side_effect=[True,False]), \
                 patch.object(status.guard,"verify",return_value="new"):
                data=status.report(root,r.Registry(root/"registry"),query,podman)
            self.assertFalse(data["single_healthy_deployment"])
