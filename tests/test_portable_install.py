# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from lifecycle import portable_install as p, artifacts as a, core_build, migration_registry as reg

IMAGES = {"inference":"a"*64,"webui":"b"*64,"execution":"c"*64}
NEW = "d"*64

class PortableTests(unittest.TestCase):
    def fixture(self, config):
        return {"schema":1,"identity":"e"*32,"namespace":"f"*64,"mode":"cpu",
                "images":dict(IMAGES),"previous":{k:None for k in IMAGES},"volumes":dict(p.VOLUMES),"package_slots":{},
                "files":p.render(config,IMAGES,"cpu")}

    def test_standard_sources_not_migration_dependent(self):
        files=p.render(Path("/fixture/config"),IMAGES,"cpu")
        self.assertEqual(set(files),p.PATHS)
        self.assertNotIn("ai-contained-m1",str(files))
        self.assertNotIn("ai-contained-m2",str(files))
        self.assertIn("NetworkName=ai-contained-net",files["containers/systemd/ai-contained.network"]["content"])
        for component,image in IMAGES.items():
            content=files[p.path_for_unit("ai-contained-"+component+".service")]["content"]
            self.assertIn("Image="+image+"\n",content)
            self.assertIn("Pull=never",content)
        self.assertIn("Network=none",files[p.path_for_unit("ai-contained-execution.service")]["content"])

    def test_update_changes_only_image_and_retains_previous(self):
        config=Path("/fixture/config")
        value=self.fixture(config)
        with patch.object(a,"read") as read:
            updated=p.replace_image(Path("/fixture"),value,"execution",NEW,"update",None)
            read.assert_called_once_with(Path("/fixture"),NEW,"execution",None)
            self.assertEqual(updated["images"]["execution"],NEW)
            self.assertEqual(updated["previous"]["execution"],IMAGES["execution"])
            self.assertEqual(updated["files"],p.render(config,updated["images"],"cpu"))
            rolled=p.replace_image(Path("/fixture"),updated,"execution",None,"rollback-image",None)
            self.assertEqual(rolled,value)

    def test_reject_unknown_or_same_image(self):
        value=self.fixture(Path("/fixture/config"))
        for component,image,operation in (("foreign",NEW,"update"),("execution",IMAGES["execution"],"update"),("webui",None,"rollback-image")):
            with self.subTest(component=component,operation=operation), self.assertRaises(p.Error):
                p.replace_image(None,value,component,image,operation,None)

    def test_existing_unsafe_network_rejected_before_start(self):
        def query(*args):
            if args[:2]==("network","ls"): return p.NETWORK
            if args[3]=="{{json .Subnets}}":
                return json.dumps([{"subnet":"10.203.71.0/29","gateway":"10.203.71.1"}])
            return "false"
        with self.assertRaisesRegex(p.Error,"Internal network policy differs"):
            p.check_network(query)
        p.check_network(lambda *_:"")

    def test_update_preview_and_cancel_have_no_mutations(self):
        value=self.fixture(Path("/fixture/config"))
        runner=Mock()
        with patch.object(p,"read_installation",return_value=value), \
             patch.object(p,"verify_loaded"), patch.object(p,"snapshot",return_value="active"), \
             patch("lifecycle.portable_data.detached_state",return_value="installed"), \
             patch.object(p.install_checks,"hardware",return_value=({},[])),patch.object(a,"read"):
            args=(Path("/fixture"),Path("/fixture/config"),"update",Mock(),Mock(),Mock(),Mock(),lambda _:"NO",Mock())
            self.assertEqual(p.routine(*args,component="execution",image=NEW,run=runner,lock=nullcontext),0)
            with self.assertRaises(p.Error):
                p.routine(*args,component="execution",image=NEW,run=runner,lock=nullcontext,apply=True,interactive=True)
        runner.assert_not_called()

    def test_image_retirement_uses_durable_package_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            value=self.fixture(Path("/fixture/config"))
            base="1"*64
            with patch.object(p,"read_installation",return_value=value), \
                 patch.object(p,"verify_loaded"),patch.object(p,"snapshot"), \
                 patch("lifecycle.cache_inventory.inventory") as inventory, \
                 patch.object(p.artifacts,"list_records") as artifacts:
                inventory.return_value={"blockers":[],"slots":[
                    {"installation":{"base":{"image_id":base}}}]}
                with self.assertRaisesRegex(p.Error,"Image protected"):
                    p.retention_plan(root,None,base,None,None)
                self.assertIs(inventory.call_args.kwargs["receipt_only"],True)
                inventory.return_value={"blockers":["Unverified package slot"],"slots":[]}
                with self.assertRaisesRegex(p.Error,"Package cache evidence"):
                    p.retention_plan(root,None,base,None,None)
                artifacts.assert_not_called()

    def test_image_retirement_protects_current_previous_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            value=self.fixture(Path("/fixture/config"))
            value["previous"]["execution"]=NEW
            with patch.object(p,"read_installation",return_value=value),patch.object(p,"verify_loaded"),patch.object(p,"snapshot"),patch("lifecycle.cache_inventory.inventory",return_value={"blockers":[],"slots":[]}):
                for image in (IMAGES["execution"],NEW):
                    with self.assertRaisesRegex(p.Error,"Image protected"):
                        p.retention_plan(root,None,image,None,None)
                backup=root/"portable-backup-test"
                backup.mkdir(mode=0o700)
                old=dict(value,images=dict(value["images"],webui="1"*64))
                reg.write(backup/"backup.json",{"installation":old})
                with self.assertRaisesRegex(p.Error,"Image protected"):
                    p.retention_plan(root,None,"1"*64,None,None)

class ArtifactTests(unittest.TestCase):
    def record(self):
        plan={"schema":1,"operation":"offline-core-build","component":"webui",
              "base":{"reference":a.PINS["webui"]},"pull":"never","network":"none","deploy":False,
              "candidate":"localhost/ai-contained-webui:m3-test"}
        plan["plan_sha256"]=core_build.canonical(plan)
        return {"schema":1,"kind":"local-controlled-build-record","plan":plan,"output_image_id":IMAGES["webui"],
                "platform":"linux/amd64","runtime_validated":False,"independent_attestation":False,"deployment_authorized":False}

    def test_receipt_identity_and_plan_verified(self):
        record=self.record()
        def query(*args):
            return json.dumps({"io.ai-contained.component":"webui","io.ai-contained.build-plan":record["plan"]["plan_sha256"]})
        info={"id":IMAGES["webui"],"os":"linux","arch":"amd64","repo_digests":[]}
        with patch.object(core_build,"image_info",return_value=info):
            self.assertEqual(a.validate_record(record,query),("webui",IMAGES["webui"]))
            record["plan"]["network"]="host"
            with self.assertRaises(a.Error):
                a.validate_record(record,query)

    def test_base_pull_preview_and_cancel(self):
        runner=Mock()
        kwargs=dict(run=runner,lock=nullcontext)
        args=(Mock(),lambda _:False,Mock(),lambda _:"NO",Mock())
        self.assertEqual(a.pull_bases(*args,**kwargs),0)
        with self.assertRaises(a.Error):
            a.pull_bases(*args,apply=True,interactive=True,**kwargs)
        runner.assert_not_called()
