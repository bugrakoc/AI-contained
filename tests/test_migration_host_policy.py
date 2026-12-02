# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lifecycle import migration_host_policy as p, migration_host_runtime as r


class PolicyTests(unittest.TestCase):
    def test_source_inventory(self):
        self.assertEqual(p.source_path(p.tx.KEEP),"containers/systemd/ai-contained-m1.network")
        self.assertEqual(p.source_path("ai-contained-m2-execution.service"),
                         "containers/systemd/ai-contained-m2-execution.container")
        self.assertEqual(p.source_path("ai-contained.target"),"systemd/user/ai-contained.target")
        with self.assertRaises(p.Error):
            p.source_path("unrelated.service")

    def test_dependency_rejects_external_reverse_and_cross_role(self):
        unit="ai-contained-m2-webui.service"
        for prop,value in (("WantedBy","default.target"),("Requires","ai-contained-inference.service"),
                           ("TriggeredBy","unrelated.socket")):
            def query(*args):
                return value if args[3]==prop else ""
            with self.assertRaises(p.Error):
                p.dependency_policy(unit,query,set(p.UNITS))

    def test_dependency_rejects_absent_project_dependency(self):
        def query(*args):
            return "ai-contained-m1-inference.service" if args[3]=="Requires" else ""
        with self.assertRaises(p.Error):
            p.dependency_policy("ai-contained-m2-webui.service",query,{"ai-contained-m2-webui.service"})

    def test_effective_rejects_changed_observation(self):
        records={"a":{"fragment":"/a"}}
        with patch.object(p,"observe",side_effect=[(records,{"a":"old"}),(records,{"a":"changed"})]):
            with self.assertRaises(p.Error):
                p.verify(None,{},None,check=lambda:True,generate=lambda *a:{"a":"old"},native=lambda _:True)

    def test_effective_refuses_regeneration_mismatch(self):
        with patch.object(p,"observe",return_value=({"a":{"fragment":"/a"}},{"a":"old"})):
            with self.assertRaises(p.Error):
                p.verify(None,{},None,check=lambda:True,generate=lambda *a:{"a":"changed"},native=self.fail,attempts=2)

    def test_effective_requires_quiescence(self):
        with patch.object(p,"observe",side_effect=AssertionError("unexpected observation")):
            with self.assertRaises(p.Error):
                p.verify(None,{},None,check=lambda:False)

    def test_scoped_manager_enforces_role_and_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            manager=p.Manager(Path(tmp),None,None,run=lambda args,*rest:calls.append(args))
            with patch.object(p.guard,"verify",return_value=None):
                for args in (("start",p.tx.NEW[0]),("enable",p.tx.NEW[0]),("stop","foreign.service")):
                    with self.assertRaises(p.Error):
                        manager.command(*args)
                manager.command("stop",*p.tx.NEW)
            with patch.object(p.guard,"verify",return_value="new"):
                with self.assertRaises(p.Error):
                    manager.command("start",p.tx.OLD[0])
                with self.assertRaises(p.Error):
                    manager.command("stop",*p.tx.NEW)
                manager.command("start",p.tx.NEW[0])
            self.assertEqual(calls,[("systemctl","--user","stop",*p.tx.NEW),
                                    ("systemctl","--user","start",p.tx.NEW[0])])

    def test_containment_attempts_both_role_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            manager=p.Manager(Path(tmp),None,None)
            def command(*args):
                calls.append(args)
                if args[1]==p.tx.NEW[0]:
                    raise p.Error("stop failed")
            with patch.object(manager,"fence_existing",return_value=True),patch.object(manager,"stop_role",side_effect=lambda units: command("stop",*units)):
                with self.assertRaises(p.Error):
                    manager.stop_both(lambda:True)
            self.assertEqual(calls,[("stop",*p.tx.NEW),("stop",*p.tx.OLD)])

    def test_containment_skips_absent_new_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            def query(*args):
                unit,prop=args[1],args[3]
                if prop=="LoadState":
                    return "not-found" if unit in p.tx.NEW else "loaded"
                return "inactive" if prop=="ActiveState" else ""
            manager=p.Manager(Path(tmp),None,query,run=lambda args,*rest:calls.append(args))
            with patch.object(manager,"fence_existing",return_value=True), \
                 patch.object(p.guard,"verify",return_value=None):
                self.assertTrue(manager.stop_both(lambda:True))
            self.assertEqual(calls,[("systemctl","--user","stop",*p.tx.OLD)])

    def test_containment_refuses_unrecognized_unit_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            def query(*args):
                return "masked" if args[3]=="LoadState" else "inactive"
            manager=p.Manager(Path(tmp),None,query,run=self.fail)
            with patch.object(p.guard,"verify",return_value=None):
                with self.assertRaises(p.Error):
                    manager.stop_role(p.tx.NEW)

    def test_stop_subset_never_accepts_duplicates_mixed_roles_or_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            manager=p.Manager(Path(tmp),None,None,run=lambda args,*rest:calls.append(args))
            with patch.object(p.guard,"verify",return_value=None):
                for units in ((p.tx.NEW[0],p.tx.NEW[0]),(p.tx.NEW[0],p.tx.OLD[0]),
                              (p.tx.KEEP,),tuple(reversed(p.tx.NEW))):
                    with self.assertRaises(p.Error):
                        manager.command("stop",*units)
                manager.command("stop",p.tx.NEW[0])
            self.assertEqual(calls,[("systemctl","--user","stop",p.tx.NEW[0])])

    def test_stop_scope_refuses_external_and_cross_role_propagation(self):
        unit="ai-contained-m2.target"
        for prop in p.STOP_RELATIONS:
            for other in ("unrelated.service","ai-contained.target",p.tx.KEEP):
                with self.subTest(prop=prop,other=other):
                    with self.assertRaises(p.Error):
                        p.stop_scope(unit,lambda *a: other if a[3]==prop else "")
        self.assertEqual(p.stop_scope(unit,lambda *a:"ai-contained-m2-webui.service"
                         if a[3]=="ConsistsOf" else "")["ConsistsOf"],["ai-contained-m2-webui.service"])

    def test_stop_role_checks_all_units_before_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            def query(*args):
                if args[3]=="LoadState":
                    return "loaded"
                if args[3]=="ActiveState":
                    return "active"
                if args[1]==p.tx.OLD[-1] and args[3]=="BoundBy":
                    return "unrelated.service"
                return ""
            manager=p.Manager(Path(tmp),None,query,run=lambda args,*rest:calls.append(args))
            with patch.object(p.guard,"verify",return_value=None):
                with self.assertRaises(p.Error):
                    manager.stop_role(p.tx.OLD)
            self.assertFalse(calls)


    def test_legacy_webui_observed_permutations_match(self):
        from itertools import permutations
        unit="ai-contained-m1-webui.service"
        prefix="ExecStart=/usr/bin/podman run --name ai-contained-m1-webui --replace --rm --cgroups=split "
        flags=("--pull never","--pids-limit 128","--ip 10.203.71.3")
        tail=" --init --network ai-contained-m1-net --read-only -v ui:/app/backend/data:rw "+("a"*64)
        loaded=prefix+" ".join(flags)+tail
        for variant in permutations(flags):
            generated=prefix+" ".join(variant)+tail
            self.assertTrue(p.match_generated(None,{unit:loaded},
                generate=lambda c,w:{unit:generated},attempts=1))

    def test_legacy_webui_changed_values_and_other_order_refused(self):
        unit="ai-contained-m1-webui.service"
        base=("ExecStart=/usr/bin/podman run --name ai-contained-m1-webui --replace --rm --cgroups=split "
              "--pull never --pids-limit 128 --ip 10.203.71.3 --init --network ai-contained-m1-net "
              "--read-only -v ui:/app/backend/data:rw --env A=1 --env B=2 "+("a"*64))
        for old,new in (("--pull never","--pull always"),("--pids-limit 128","--pids-limit 256"),
                        ("10.203.71.3","10.203.71.4"),("--network ai-contained-m1-net","--network host"),
                        (":rw",":ro"),("--env A=1 --env B=2","--env B=2 --env A=1"),
                        ("a"*64,"b"*64)):
            with self.subTest(old=old):
                with self.assertRaises(p.Error):
                    p.match_generated(None,{unit:base},generate=lambda c,w:{unit:base.replace(old,new)},attempts=1)

    def test_legacy_webui_normalization_is_narrow(self):
        unit="ai-contained-m1-webui.service"
        prefix="ExecStart=/usr/bin/podman run --name ai-contained-m1-webui --replace --rm --cgroups=split "
        for group in ("--pull never --pids-limit 128 --pull never ",
                      "--pull never --ip 10.203.71.3 ",
                      "--pull never --unknown x --pids-limit 128 --ip 10.203.71.3 ",
                      "--pull never --pids-limit 128 --ip 10.203.71.3 --ip 10.203.71.4 "):
            line=prefix+group+"--init "+("a"*64)
            self.assertEqual(p.normalize_legacy_webui(unit,line),line)
        line=prefix+"--pull never --pids-limit 128 --ip 10.203.71.3 --init "+("a"*64)
        self.assertEqual(p.normalize_legacy_webui("ai-contained-m2-webui.service",line),line)
        self.assertEqual(p.normalize_legacy_webui(unit,line.replace("--cgroups=split","--cgroups=enabled")),
                         line.replace("--cgroups=split","--cgroups=enabled"))


class RuntimeIdentityTests(unittest.TestCase):
    def plan(self):
        volumes=dict(r.mapping.adoption.VOLUMES)
        images={k:"a"*64 for k in r.mapping.adoption.NAMES}
        sources={"mode":r.registry.cfg.core_build.canonical("nvidia"),
                 "external_approvals":r.registry.cfg.core_build.canonical([]),
                 "legacy_images":r.registry.cfg.core_build.canonical(images),"namespace":"c"*64}
        return r.registry.plan("a"*32,None,volumes,images,sources)

    def test_wrong_live_mapping_refused_before_queries(self):
        plan=self.plan()
        volumes=dict(plan["source_volumes"],ui="ai-contained-m3-restore-"+"b"*24+"-ui")
        with self.assertRaises(r.Error):
            r.validate(None,None,"new",plan,volumes,plan["candidate_images"],self.fail,self.fail,self.fail,[],"nvidia")

    def test_general_runtime_uses_dynamic_protection_not_historical_receipt(self):
        plan=self.plan()
        volumes=plan["source_volumes"]
        protected=set(volumes.values())|{"older-recovery-volume"}
        report={"passed":True,"role":"new","images":plan["candidate_images"]}
        with patch.object(r.vol,"namespace_digest",return_value="c"*64), \
             patch.object(r.install_checks,"hardware",return_value=({},[])), \
             patch.object(r.mapping,"verify_live",return_value=volumes), \
             patch.object(r.storage,"protected_names",return_value=protected), \
             patch.object(r.runtime.migration_reserve,"read_reserve",side_effect=AssertionError("historical receipt")):
            def probe(*args,**kwargs):
                self.assertEqual(kwargs["protected_volumes"],protected)
                self.assertEqual(kwargs["mode"],"nvidia")
                return report
            self.assertEqual(r.validate(None,None,"new",plan,volumes,plan["candidate_images"],
                             None,None,None,[],"nvidia",probe=probe),report)

    def test_runtime_refuses_wrong_hardware_mode(self):
        plan=self.plan()
        with self.assertRaises(r.Error):
            r.validate(None,None,"new",plan,plan["source_volumes"],plan["candidate_images"],
                       self.fail,self.fail,self.fail,[],"cpu")
