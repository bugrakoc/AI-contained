# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import Mock, patch
from lifecycle import portable_install as p, portable_packages as packages
from lifecycle import package_operations as ops, package_apt_operations as apt
from lifecycle import package_state, cache_inventory, candidate_qualification
from test_package_operations import locked, evidence, observed, WHEEL, NAME
from test_package_apt_operations import value as apt_lock

BASE={"image_id":"c"*64,"plan_sha256":"d"*64,"platform":"linux/amd64"}
BINDING={"identity":"e"*32,"base":BASE}
OBS={"installation":BINDING,"deployment_state":"active"}
EVIDENCE={"local_execution_identity_matches":True,"components":{"execution":BASE}}
IMAGES={"inference":"a"*64,"webui":"b"*64,"execution":BASE["image_id"]}
CANDIDATE="f"*64
SLOT="1"*64

class PortablePackageTests(unittest.TestCase):
    def fixture(self):
        return {"schema":1,"identity":BINDING["identity"],"namespace":"2"*64,
                "mode":"cpu","images":IMAGES.copy(),"previous":{k:None for k in IMAGES},
                "volumes":p.VOLUMES.copy(),"package_slots":{},
                "files":p.render(Path("/fixture/config"),IMAGES,"cpu")}

    def test_python_and_apt_use_local_binding_without_migration(self):
        for backend,review in ((ops,locked()),(apt,apt_lock())):
            plan=backend.acquisition_plan(review,EVIDENCE,OBS)
            self.assertEqual(plan["installation"],BINDING)
            self.assertEqual(plan["review"]["base"],BASE)
            self.assertNotIn("transaction",plan)
            with self.assertRaises(ops.Error):
                backend.acquisition_plan(review,evidence(),OBS)
            with self.assertRaises(ops.Error):
                backend.acquisition_plan(review,EVIDENCE,observed())
        resolved=apt.resolution_plan(apt_lock()["request"],EVIDENCE,OBS)
        self.assertEqual(resolved["base"],BASE)
        self.assertEqual(resolved["installation"],BINDING)

    def test_portable_cached_acquisition_validates_base_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"ai-contained/packages-v1"
            ops.private_root(root,create=True)
            plan=ops.acquisition_plan(locked(),EVIDENCE,OBS)
            slot=root/plan["plan_sha256"]
            slot.mkdir(mode=0o700)
            (slot/"bundle").mkdir(mode=0o700)
            (slot/"bundle/wheels").mkdir(mode=0o700)
            (slot/"bundle/requirements.lock").write_bytes(ops.lock_bytes(plan))
            (slot/"bundle/wheels"/NAME).write_bytes(WHEEL)
            bundle=ops.verify_bundle(slot/"bundle",plan)
            ops.old.write_json(slot/"acquisition.json",{"schema":1,"plan":plan,"bundle":bundle})
            summary=cache_inventory.acquisition(slot)
            self.assertEqual(summary["installation"],BINDING)
            self.assertEqual(summary["build_record"],"absent")

    def test_package_switch_retains_only_selected_and_previous_slots(self):
        value=self.fixture()
        selected=p.replace_image(None,value,"execution",CANDIDATE,"activate",Mock(),package_slot=SLOT)
        self.assertEqual(selected["package_slots"],{CANDIDATE:SLOT})
        self.assertEqual(selected["previous"]["execution"],BASE["image_id"])
        with patch.object(p.artifacts,"read"):
            rolled=p.replace_image(None,selected,"execution",None,"rollback-image",Mock())
        self.assertEqual(rolled,value)

    def test_candidate_failure_precedes_fencing_and_stopping(self):
        value=self.fixture()
        smoke={"candidate":{"image_id":CANDIDATE}}
        runner=Mock()
        with patch.object(p,"read_installation",return_value=value), \
             patch("lifecycle.portable_data.detached_state",return_value="installed"), \
             patch.object(p,"verify_loaded"),patch.object(p,"snapshot",return_value="active"), \
             patch.object(p.install_checks,"hardware",return_value=({},[])), \
             patch.object(packages,"activation",return_value=(CANDIDATE,smoke)), \
             patch.object(candidate_qualification,"smoke",return_value=1), \
             patch.object(p,"fence") as fence:
            with self.assertRaisesRegex(ops.Error,"Candidate smoke failed"):
                p.routine(Path("/fixture"),Path("/fixture/config"),"activate",Mock(),Mock(),Mock(),
                          Mock(),lambda word:word,Mock(),slot=SLOT,container_exists=Mock(),
                          apply=True,interactive=True,lock=nullcontext,run=runner)
            fence.assert_not_called()
            runner.assert_not_called()

    def test_nonhealthy_portable_observation_rejected(self):
        with self.assertRaises(ops.Error):
            package_state.mode(dict(OBS,deployment_state="degraded"))
        with self.assertRaises(ops.Error):
            package_state.mode(dict(OBS,transaction={}))
