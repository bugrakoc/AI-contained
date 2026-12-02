# SPDX-License-Identifier: GPL-3.0-only
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from lifecycle import migration_diagnostics as d, migration_guard as guard
from lifecycle import migration_runtime as runtime, migration_status as status
from lifecycle import migration_registry as reg, migration_transaction as tx
from lifecycle import migration_host_policy as policy


class HardeningTests(unittest.TestCase):
    def run_probe(self,code):
        return subprocess.run([sys.executable,"-OO","-c",code],capture_output=True,text=True,
                              env=dict(os.environ,PYTHONOPTIMIZE="1"))

    def test_probe_checks_survive_optimization(self):
        code=runtime.CAPS.replace("from pathlib import Path", """class Path:
    def __init__(self, path): pass
    def read_text(self):
        return 'CapInh: 0\\nCapPrm: 1\\nCapEff: 0\\nCapBnd: 0\\nCapAmb: 0\\nNoNewPrivs: 1'
""")
        for flags in ([],["-I","-B"],["-OO"]):
            result=subprocess.run([sys.executable,*flags,"-c",code],capture_output=True,text=True,
                                  env=dict(os.environ,PYTHONOPTIMIZE="1"))
            self.assertNotEqual(result.returncode,0)
            self.assertNotIn("ok",result.stdout)
            self.assertIn("Runtime security probe failed",result.stderr)
        result=self.run_probe(code.replace("CapPrm: 1","CapPrm: 0"))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.strip(),"ok")
        for probe in (runtime.CAPS,runtime.INTERFACES,runtime.WEB):
            self.assertFalse(any(isinstance(n,ast.Assert) for n in ast.walk(ast.parse(probe))))

    def test_interface_probe_rejects_route_under_optimization(self):
        code=runtime.INTERFACES.replace("from pathlib import Path", """class Path:
    def __init__(self,path): self.path=path
    def exists(self): return True
    def read_text(self):
        return 'header\\nroute' if self.path.endswith('/route') else 'lo'
""")
        result=self.run_probe(code)
        self.assertNotEqual(result.returncode,0)
        self.assertIn("Runtime security probe failed",result.stderr)

    def test_web_probe_rejects_writable_ipc_under_optimization(self):
        code=runtime.WEB.replace("import asyncio,os,aiohttp,stat", """import asyncio,os,stat
from types import SimpleNamespace
os.statvfs=lambda path: SimpleNamespace(f_flag=0)
""")
        result=self.run_probe(code)
        self.assertNotEqual(result.returncode,0)
        self.assertIn("Runtime security probe failed",result.stderr)

    def report(self,config,registry,role):
        names=set(runtime.names_for(role).values())
        return status.report(config,registry,
            lambda *a:"active" if a[1].removesuffix(".service") in names else "inactive",
            lambda *a:"\n".join(names) if a[0]=="ps" else "running healthy")

    def test_status_drift_preserves_health_and_refuses_action(self):
        with tempfile.TemporaryDirectory() as name:
            config=Path(name)
            guard.selector_path(config).mkdir(parents=True)
            registry=reg.Registry(config/"registry")
            with patch.object(guard,"verify",side_effect=reg.Error("Guard drift")):
                result=self.report(config,registry,"new")
            self.assertEqual(result["detected_healthy_role"],"new")
            self.assertEqual(result["guard_integrity"],"failed")
            self.assertEqual(result["permitted_role"],"unknown")
            self.assertEqual(result["next_action"],"inspect")
            self.assertFalse(result["single_healthy_deployment"])

    def test_status_missing_guard_and_bad_registry(self):
        with tempfile.TemporaryDirectory() as name:
            config=Path(name)
            registry=reg.Registry(config/"registry")
            registry.root.mkdir()
            with patch.object(registry,"inspect",side_effect=ValueError("private payload")):
                result=self.report(config,registry,"legacy")
            self.assertEqual(result["detected_healthy_role"],"legacy")
            self.assertEqual(result["guard_integrity"],"missing")
            self.assertEqual(result["transaction_integrity"],"failed")
            self.assertEqual(result["next_action"],"inspect")
            self.assertFalse(result["single_healthy_deployment"])
            self.assertNotIn("private payload",json.dumps(result))

    def test_status_healthy_unmanaged_legacy(self):
        with tempfile.TemporaryDirectory() as name:
            config=Path(name)
            result=self.report(config,reg.Registry(config/"registry"),"legacy")
            self.assertTrue(result["single_healthy_deployment"])
            self.assertEqual(result["guard_integrity"],"absent")
            self.assertEqual(result["next_action"],"migrate")

    def test_status_partial_observation_is_not_healthy(self):
        with tempfile.TemporaryDirectory() as name:
            config=Path(name)
            registry=reg.Registry(config/"registry")
            def query(*args):
                if args[1].startswith("ai-contained-m1"):
                    raise OSError("private payload")
                return "inactive"
            result=status.report(config,registry,query,lambda *a:"")
            self.assertEqual(result["next_action"],"inspect")
            self.assertFalse(result["single_healthy_deployment"])
            self.assertEqual(len(result["services_by_role"]["new"]),3)
            self.assertNotIn("private payload",json.dumps(result))

    def test_corrupt_forward_journal_is_controlled(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            journal=tx.Journal(root,"a"*64)
            journal.initialize()
            (root/"journal.json").write_text("{bad")
            with self.assertRaisesRegex(reg.Error,"Malformed forward transaction journal"):
                journal.read()
            self.assertEqual((root/"journal.json").read_text(),"{bad")

    def test_containment_failure_preserves_original_and_sanitizes(self):
        class Host:
            def containment(self):
                raise RuntimeError("private payload")
        original=reg.Error("Scoped command failed; private diagnostic: command.log")
        d.contain(Host(),original,"backup_writable")
        self.assertIn("command.log",str(original))
        self.assertIn("Failed stage: backup_writable",d.notes(original))
        self.assertTrue(any("Containment incomplete" in n for n in d.notes(original)))
        self.assertNotIn("private payload",str(d.notes(original)))

    def test_lock_contention_uses_existing_lock(self):
        with tempfile.TemporaryDirectory() as name:
            with patch.dict(os.environ,{"XDG_RUNTIME_DIR":name}):
                with d.lock_runtime():
                    with self.assertRaisesRegex(reg.Error,"Another lifecycle/build operation"):
                        d.lock_runtime()
                with d.lock_runtime():
                    self.assertTrue((Path(name)/"ai-contained-build.lock").is_file())

    def test_stop_both_retains_interrupt_and_attempts_other_role(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root=Path(directory.name)
        manager=policy.Manager(root,root,self.fail)
        calls=[]
        def stop(units):
            calls.append(units)
            if len(calls)==1:
                raise KeyboardInterrupt()
            raise reg.Error("Scoped command failed; private diagnostic: command.log")
        with patch.object(manager,"fence_existing"),patch.object(manager,"stop_role",side_effect=stop):
            with self.assertRaises(KeyboardInterrupt) as error:
                manager.stop_both(self.fail)
        self.assertEqual(calls,[tx.NEW,tx.OLD])
        self.assertTrue(any("command.log" in n for n in d.notes(error.exception)))

    def test_retired_legacy_mutations_refuse_before_host_commands(self):
        root=Path(__file__).resolve().parents[1]
        for script,args in (("core-manage.sh",["stop"]),("execution-manage.sh",["rollback"]),
                            ("execution-revision-manage.sh",["rollback"]),("core-configure.sh",["cpu"]),
                            ("execution-configure.sh",[]),("core-import-existing.sh",["legacy"]),
                            ("execution-memory-trial.sh",[]),("core-build.sh",[]),("execution-build.sh",[]),
                            ("execution-revision-build.sh",[]),("execution-webui-build.sh",[])):
            with self.subTest(script=script):
                result=subprocess.run(["bash",str(root/"scripts"/script),*args],capture_output=True,text=True)
                self.assertNotEqual(result.returncode,0)
                self.assertIn("Legacy mutation retired",result.stderr)

    def test_legacy_verify_syntax_and_explicit_checks(self):
        root=Path(__file__).resolve().parents[1]
        script=root/"scripts/execution-manage.sh"
        result=subprocess.run(["bash","-n",str(script)],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        source=script.read_text()
        probe=source.split("<<'PY'\n",1)[1].split("\nPY\n",1)[0]
        self.assertFalse(any(isinstance(n,ast.Assert) for n in ast.walk(ast.parse(probe))))
        for script in (root/"scripts").glob("*.sh"):
            result=subprocess.run(["bash","-n",str(script)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_archive_link_diagnostic_stays_private(self):
        from lifecycle import migration_archive as archive
        for target in ("missing","/private/target","../../outside"):
            nodes={".":("dir",None),"private-link":("symlink",target)}
            with self.assertRaises(reg.Error) as error:
                archive.validate_symlinks(nodes)
            self.assertNotIn("private-link",str(error.exception))
            self.assertTrue(any("private-link" in note for note in error.exception.__notes__))
            self.assertNotIn(target,str(error.exception.__notes__))

    def test_advisory_memory_is_not_a_minimum_requirement(self):
        with patch.object(Path,"read_text",return_value="MemTotal: 1024 kB\nSwapTotal: 0 kB\n"):
            result=d.memory_profile("nvidia")
        self.assertEqual(result["host_ram_bytes"],1024*1024)
        self.assertEqual(result["inference_ram_limit_gib"],24)
        self.assertEqual(result["host_swap_bytes"],0)
