# SPDX-License-Identifier: GPL-3.0-only
"""M3.4 APT maintenance/helper and host operations regression tests."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from lifecycle import package_apt_operations as apt
from lifecycle import package_cli
from test_package_operations import evidence,observed,lock

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("apt_helper",ROOT/"execution/package-apt-v1.py")
helper=importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
DATA=b"synthetic APT archive"
DIGEST=hashlib.sha256(DATA).hexdigest()
NAME="tree_2.2.1-1_amd64.deb"
IMAGE="a"*64


def value():
    return {"schema":1,"request":{"schema":1,"ecosystem":"apt",
            "packages":[{"name":"tree","version":"2.2.1-1"}]},
            "lock":[{"name":"tree","version":"2.2.1-1","sha256":DIGEST}]}


class HelperTests(unittest.TestCase):
    def test_exact_simulation(self):
        helper.simulation("Inst tree (2.2.1-1 Debian:13/stable [amd64])\nConf tree (2.2.1-1 Debian [amd64])",
                          {"tree":"2.2.1-1"})

    def test_simulation_drift(self):
        for output in ("Inst tree [1] (2.2.1-1 Debian [amd64])",
                       "Inst tree (2.2.1-2 Debian [amd64])",
                       "Remv other [1]", "Purg other [1]",
                       "Inst tree (2.2.1-1 Debian [amd64])\nInst other (1 Debian [amd64])",""):
            with self.subTest(output=output),self.assertRaises(RuntimeError):
                helper.simulation(output,{"tree":"2.2.1-1"})

    def test_signed_metadata_exact(self):
        row=value()["lock"][0]
        stanza="Package: tree\nVersion: 2.2.1-1\nArchitecture: amd64\nSHA256: "+DIGEST+"\n"
        helper.signed_metadata(stanza,row)
        for bad in (stanza.replace(DIGEST,"0"*64),stanza.replace("amd64","arm64"),
                    stanza.replace("2.2.1-1","2.2.1-2")):
            with self.assertRaises(RuntimeError):
                helper.signed_metadata(bad,row)

    def test_empty_offline_sources_and_signed_online_policy(self):
        for online in (True,False):
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                opts=helper.apt_options(root,online)
                text=(root/"sources.list").read_text()
                self.assertIn("APT::Get::AllowUnauthenticated=false",opts)
                self.assertIn("Acquire::AllowInsecureRepositories=false",opts)
                if online:
                    self.assertEqual(text.count("signed-by="),3)
                    self.assertEqual(text.count("https://deb.debian.org/"),3)
                else:
                    self.assertEqual(text,"")


class HostTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"ai-contained"/"packages-v1"
        self.plan=apt.acquisition_plan(value(),evidence(),observed())
        self.calls=[]
        self.show=Mock()

    def runner(self,*args):
        self.calls.append(args)
        volume=args[args.index("--volume")+1]
        bundle=Path(volume.split(":/bundle:")[0])
        (bundle/"debs"/NAME).write_bytes(DATA)

    def acquire(self,**kwargs):
        opts=dict(interactive=True,runner=self.runner,lock=lock)
        opts.update(kwargs)
        apt.acquire(self.root,lambda:copy.deepcopy(self.plan),lambda p:p,self.show,**opts)

    def test_acquire_and_cached_hashes(self):
        self.acquire()
        args=self.calls[0]
        self.assertIn("--pull=never",args)
        self.assertIn("--network=pasta",args)
        self.assertIn("--cap-drop=all",args)
        self.assertIn("--security-opt=no-new-privileges",args)
        self.assertEqual(args.count("--volume"),2)
        slot,bundle=apt.cached(self.root,self.plan)
        self.assertEqual(bundle["debs"][NAME]["sha256"],DIGEST)
        self.assertFalse(apt.build_plan(self.root,self.plan)["activation_authorized"])
        with self.assertRaises(apt.Error):
            self.acquire()
        self.assertEqual(len(self.calls),1)
        (slot/"bundle/debs"/NAME).write_bytes(b"tampered")
        with self.assertRaises(apt.Error):
            apt.cached(self.root,self.plan)

    def test_rejected_approval_no_mutation(self):
        runner=Mock()
        for interactive in (False,True):
            with self.assertRaises(apt.Error):
                apt.acquire(self.root,lambda:self.plan,lambda p:"wrong",self.show,
                            interactive=interactive,runner=runner,lock=lock)
        runner.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_interrupted_acquisition_no_publication(self):
        with self.assertRaises(KeyboardInterrupt):
            self.acquire(runner=Mock(side_effect=KeyboardInterrupt))
        self.assertFalse(apt.common.slot_path(self.root,self.plan).exists())

    def test_approval_drift(self):
        runner=Mock()
        changed=dict(self.plan,transaction={"reference":"changed"})
        with self.assertRaises(apt.Error):
            apt.acquire(self.root,Mock(side_effect=[self.plan,changed]),lambda p:p,self.show,
                        interactive=True,runner=runner,lock=lock)
        runner.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_candidate_offline_and_identity(self):
        self.acquire()
        plan=apt.build_plan(self.root,self.plan)
        base=self.plan["review"]["base"]["image_id"]
        def query(*args):
            if args[-2]=="{{json .Config}}":
                cfg={"User":"1001:0","Cmd":["run"]}
                if args[-1]!=base:
                    cfg["Labels"]={"io.ai-contained.component":"execution",
                                   "io.ai-contained.package-plan":plan["plan_sha256"]}
                return json.dumps(cfg)
            return IMAGE+" linux amd64 []"
        def runner(*args):
            self.calls.append(args)
            Path(args[args.index("--iidfile")+1]).write_text(IMAGE)
        apt.build(self.root,lambda:self.plan,lambda p:p,self.show,query,lambda _:False,
                  interactive=True,runner=runner,lock=lock)
        args=self.calls[-1]
        self.assertIn("--network=none",args)
        self.assertIn("--pull=never",args)
        self.assertTrue(args[args.index("--volume")+1].endswith(":/bundle:ro,Z"))
        record=self.show.call_args.args[0]
        self.assertEqual(record["output_image_id"],IMAGE)
        self.assertFalse(record["activation_authorized"])
        self.assertFalse(record["runtime_validated"])

    def test_cli_apt_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"review.json"
            path.write_text(json.dumps(value()))
            with patch.object(package_cli.build_evidence,"check",return_value=evidence()), \
                 patch.object(package_cli.migration_status,"report",return_value=observed()):
                package_cli.run("plan",path,Path(tmp),host_check=Mock(),query=Mock(),
                    podman=Mock(return_value=self.plan["review"]["base"]["image_id"]),
                    exists=Mock(),interactive=False,ask=Mock(),show=self.show)
            self.assertEqual(self.show.call_args.args[0]["operation"],"apt-acquisition-v1")
