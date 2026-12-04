# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from lifecycle import portable_install as p, portable_data as d, migration_registry as reg
from lifecycle import migration_publication as pub, migration_volume_backup as vol

IMAGES={"inference":"a"*64,"webui":"b"*64,"execution":"c"*64}
TOKEN="d"*24
TARGETS={key:d.PREFIX+TOKEN+"-"+key for key in vol.KEYS}

class PortableDataTests(unittest.TestCase):
    def fixture(self,config):
        return {"schema":1,"identity":"e"*32,"namespace":"f"*64,"mode":"cpu",
                "images":dict(IMAGES),"previous":{k:None for k in IMAGES},
                "volumes":dict(p.VOLUMES),"package_slots":{},"files":p.render(config,IMAGES,"cpu")}

    def test_mapping_selection_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            config=root/"config"
            value=self.fixture(config)
            record={"schema":1,"backup":"portable-backup-abcdefgh","backup_sha256":"a"*64,
                    "installation":value["identity"],"namespace":value["namespace"],
                    "restored_volumes":TARGETS,"active_mapping_changed":False}
            reg.write(root/("portable-restore-"+TOKEN+".json"),record)
            with patch.object(p,"check_resources"):
                desired=d.selection(root,config,value,TOKEN,Mock())
                self.assertEqual(desired["volumes"],dict(p.VOLUMES,**TARGETS))
                self.assertEqual(d.validate_mapping(root,desired),record)
                self.assertEqual(d.selection(root,config,desired,"original",Mock()),value)
            mixed=dict(desired,volumes=dict(desired["volumes"],ui=p.VOLUMES["ui"]))
            with self.assertRaises(d.Error):
                d.validate_mapping(root,mixed)

    def test_restored_volume_ownership_all_keys(self):
        value=self.fixture(Path("/fixture/config"))
        value["volumes"]=dict(p.VOLUMES,**TARGETS)
        def query(*args):
            if args[:2]==("secret","ls"):
                return "\n".join(p.SECRETS)
            if args[:2]==("volume","inspect"):
                name=args[-1]
                if name==p.VOLUMES["models"]:
                    self.assertIn(p.LABEL,args[3])
                    return value["identity"]
                self.assertIn(name,TARGETS.values())
                self.assertIn(d.restore.LABEL,args[3])
                return TOKEN
            self.fail("Unexpected query: "+str(args))
        with patch.object(vol,"namespace_digest",return_value=value["namespace"]):
            p.check_resources(query,value)
            def wrong_label(*args):
                if args[:2]==("volume","inspect") and args[-1]==TARGETS["ollama-state"]:
                    return "wrong"
                return query(*args)
            with self.assertRaisesRegex(p.Error,"Volume ownership mismatch"):
                p.check_resources(wrong_label,value)

    def test_detach_reinstall_exact_sources_and_permit(self):
        with tempfile.TemporaryDirectory() as tmp:
            config=Path(tmp)/"config"
            config.mkdir(mode=0o700)
            value=self.fixture(config)
            for rel,record in value["files"].items():
                p.stage.atomic_install(p.mkdir_sources(config,rel),*pub.unpack(record))
            p.permit(config)
            with self.assertRaises(d.Error):
                d.change_sources(config,value,lambda:True,install=False)
            self.assertEqual(d.detached_state(config,value),"installed")
            p.fence(config)
            d.change_sources(config,value,lambda:True,install=False)
            self.assertEqual(d.detached_state(config,value),"detached")
            self.assertEqual(p.sources(config)[p.path_for_unit(p.NETWORK_UNIT)],value["files"][p.path_for_unit(p.NETWORK_UNIT)])
            d.change_sources(config,value,lambda:True,install=True)
            self.assertEqual(p.sources(config),value["files"])
            self.assertFalse(p.permit_state(config))

    def test_partial_data_selection_reversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            config=Path(tmp)/"config"
            config.mkdir(mode=0o700)
            value=self.fixture(config)
            for rel,record in value["files"].items():
                p.stage.atomic_install(p.mkdir_sources(config,rel),*pub.unpack(record))
            volumes=dict(p.VOLUMES,**TARGETS)
            desired=dict(value,volumes=volumes,files=p.render(config,IMAGES,"cpu",volumes))
            rel=p.path_for_unit("ai-contained-execution.service")
            raw,mode=pub.unpack(value["files"][rel])
            p.switchback.replace_exact(config/rel,raw,mode,pub.unpack(desired["files"][rel])[0])
            d.switch_data_sources(config,desired,value,lambda:True)
            self.assertEqual(p.sources(config),value["files"])
            d.switch_data_sources(config,value,desired,lambda:True)
            self.assertEqual(p.sources(config),desired["files"])

    def test_detach_rejects_foreign_bytes(self):
        value=self.fixture(Path("/fixture/config"))
        rel=p.path_for_unit("ai-contained-execution.service")
        actual=dict(value["files"],**{rel:pub.record(b"foreign",0o600)})
        with self.assertRaises(d.Error):
            d.allowed_mixture(actual,value["files"])
