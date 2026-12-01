# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from lifecycle import migration_runtime as r, migration_switchback as s


class RuntimeTests(unittest.TestCase):
    def test_only_exact_loopback_port_allowed(self):
        self.assertTrue(r.port_policy("execution", {"8080/tcp": None}))
        good = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18080"}]}
        self.assertTrue(r.port_policy("webui", good))
        self.assertFalse(r.port_policy("inference", good))
        self.assertFalse(r.port_policy("webui", {"8080/tcp": [{"HostIp": "0.0.0.0", "HostPort": "18080"}]}))
        self.assertFalse(r.port_policy("webui", dict(good, **{"123/tcp": [{"HostIp":"127.0.0.1","HostPort":"123"}]})))

    def test_exact_mounts_and_ipc_permissions(self):
        volumes = r.adoption.VOLUMES
        rows = [{"Type":"volume","Name":volumes["workspace"],"Destination":"/home/user/workspace","RW":True},
                {"Type":"bind","Source":"/tmp/ipc","Destination":"/ipc","RW":True}]
        self.assertTrue(r.mount_policy("execution",rows,volumes,Path("/tmp/ipc")))
        rows[1]["RW"] = False
        self.assertFalse(r.mount_policy("execution",rows,volumes,Path("/tmp/ipc")))
        rows[1]["RW"] = True
        rows.append({"Type":"bind","Source":"/home","Destination":"/host","RW":True})
        self.assertFalse(r.mount_policy("execution",rows,volumes,Path("/tmp/ipc")))

    def test_reserve_legacy_mapping_does_not_accept_original_mount(self):
        volumes = dict(r.adoption.VOLUMES, workspace="reserve-workspace")
        rows = [{"Type":"volume","Name":r.adoption.VOLUMES["workspace"],"Destination":"/home/user/workspace","RW":True},
                {"Type":"bind","Source":"/tmp/ipc","Destination":"/ipc","RW":True}]
        self.assertFalse(r.mount_policy("execution",rows,volumes,Path("/tmp/ipc")))

    def test_rollback_exact_replacement_preserves_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"unit"
            p.write_bytes(b"old")
            p.chmod(0o600)
            s.replace_exact(p,b"old",0o600,b"new")
            self.assertEqual(s.cfg.read_file(p),(b"new",0o600))
            with self.assertRaises(s.Error):
                s.replace_exact(p,b"old",0o600,b"other")

    def test_rollback_comparison_accepts_only_exact_per_unit_match(self):
        states = iter([{"a":"one","b":"different"},{"a":"different","b":"two"}])
        self.assertTrue(s.match_generated(None,{"a":"one","b":"two"},lambda *a: next(states),attempts=2))
        with self.assertRaises(s.Error):
            s.match_generated(None,{"a":"one"},lambda *a: {"a":"modified"},attempts=2)

    def test_rollback_approval_blocked_before_lock(self):
        p = {"operation":"rollback-to-verified-reserve","blockers":["GPU"]}
        p["plan_sha256"] = s.tx.digest_record(p)
        with self.assertRaises(s.Error):
            s.execute(None,None,p,"ROLLBACK "+p["plan_sha256"],self.fail,self.fail,self.fail,self.fail,lock=self.fail)
