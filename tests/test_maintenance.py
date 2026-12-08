# SPDX-License-Identifier: GPL-3.0-only
"""Routine lifecycle: one atomic source replacement; no data mutation."""
from contextlib import nullcontext
from pathlib import Path
import unittest
import tempfile
from unittest.mock import Mock, patch

from lifecycle import maintenance as m, migration_publication as pub
from lifecycle import migration_transaction as tx, package_operations as ops

BASE = "a" * 64
NEW = "b" * 64
PREVIOUS = "c" * 64
ORIGINAL = pub.record(("[Container]\nImage=sha256:" + BASE +
                       "\nPull=never\nNetwork=none\nVolume=workspace:/home/user/workspace:Z\n").encode(), 0o600)


class SourceTests(unittest.TestCase):
    def test_only_image_and_previous_change(self):
        selected = m.execution_source(ORIGINAL, NEW, BASE)
        self.assertEqual(m.selection(ORIGINAL, selected), (NEW, BASE))
        self.assertEqual(m.selection(ORIGINAL, ORIGINAL), (BASE, None))
        self.assertEqual(m.execution_source(ORIGINAL, BASE), ORIGINAL)
        self.assertEqual(selected["content"].replace(NEW, BASE).splitlines()[:-1],
                         ORIGINAL["content"].splitlines())
        self.assertEqual(selected["mode"], ORIGINAL["mode"])

    def test_reject_unreviewed_changes(self):
        selected = m.execution_source(ORIGINAL, NEW, BASE)
        for text in (selected["content"].replace("Network=none", "Network=host"),
                     selected["content"].replace("Pull=never", "Pull=always"),
                     selected["content"] + "Image=sha256:" + BASE + "\n",
                     selected["content"] + "# extra\n",
                     selected["content"].replace(m.MARK.decode(), "# fake: ")):
            with self.subTest(text=text), self.assertRaises(m.Error):
                m.selection(ORIGINAL, pub.record(text.encode(), 0o600))
        with self.assertRaises(m.Error):
            m.selection(ORIGINAL, pub.record(selected["content"].encode(), 0o644))
        for image, previous in (("latest", None), (NEW, NEW), (NEW, "bad")):
            with self.assertRaises(m.Error):
                m.execution_source(ORIGINAL, image, previous)

    def test_execution_base_marker_round_trip_and_rejects_drift(self):
        current = m.execution_source(ORIGINAL, NEW, BASE, base=NEW)
        self.assertEqual(m.selection(ORIGINAL, current), (NEW, BASE))
        self.assertEqual(m.execution_base({"candidate_images":{"execution":BASE}}, {m.EXEC:current}), NEW)
        derivative = m.execution_source(ORIGINAL, PREVIOUS, NEW, base=NEW)
        self.assertEqual(m.selection(ORIGINAL, derivative), (PREVIOUS, NEW))
        for text in (current["content"] + "# unrelated\n",
                     current["content"].replace(NEW+"\n", "bad\n"),
                     current["content"] + m.BASE_MARK.decode()+NEW+"\n"):
            with self.assertRaises(m.Error):
                m.selection(ORIGINAL, pub.record(text.encode(), 0o600))
        with self.assertRaises(m.Error):
            m.execution_source(ORIGINAL, NEW, base=BASE)
        self.assertEqual(m.execution_source(ORIGINAL, BASE), ORIGINAL)

    def test_core_source_preserves_policy_and_uses_component_specific_marker(self):
        for component in m.CORE:
            current=m.component_source(ORIGINAL,NEW,BASE,component=component)
            self.assertEqual(m.component_selection(ORIGINAL,current,component=component),(NEW,BASE))
            self.assertEqual(m.component_source(ORIGINAL,BASE,component=component),ORIGINAL)
            with self.assertRaises(m.Error):
                m.component_selection(ORIGINAL,current,component="execution")
            changed=pub.record(current["content"].replace("Network=none","Network=host").encode(),0o600)
            with self.assertRaises(m.Error):
                m.component_selection(ORIGINAL,changed,component=component)

    def test_stopped_snapshot_rejects_legacy_or_queued_jobs(self):
        def query(*args):
            return "" if args[0] == "list-jobs" else "inactive"
        def podman(*args):
            return "unrelated"
        self.assertEqual(m.unit_snapshot(Path("/fixture"), query, podman, {}, "new", {}), "stopped")
        for names in ("ai-contained-m2-execution", "ai-contained-m1-core"):
            with self.assertRaises(m.Error):
                m.unit_snapshot(Path("/fixture"), query, lambda *_: names, {}, "new", {})
        with self.assertRaises(m.Error):
            m.unit_snapshot(Path("/fixture"),
                            lambda *a: "7 ai-contained.target start waiting" if a[0] == "list-jobs" else "inactive",
                            podman, {}, "new", {})


class PrerequisiteTests(unittest.TestCase):
    def test_offline_operations_do_not_require_gpu(self):
        context = {"namespace": "a"*64, "mode": "nvidia"}
        with patch.object(m.vol, "namespace_digest", return_value=context["namespace"]), \
             patch.object(m.install_checks, "hardware", side_effect=AssertionError("GPU query")):
            for operation in ("backup", "stop"):
                m.check_prerequisites(context, operation, Mock(), Mock())

    def test_namespace_mismatch_blocks_even_offline_operations(self):
        context = {"namespace": "a"*64, "mode": "nvidia"}
        with patch.object(m.vol, "namespace_digest", return_value="b"*64):
            for operation in ("backup", "stop", "start", "activate", "repair", "rollback-image"):
                with self.subTest(operation=operation), self.assertRaisesRegex(m.Error, "UID/GID namespace"):
                    m.check_prerequisites(context, operation, Mock(), Mock())

    def test_startup_checks_report_failed_hardware_field(self):
        context = {"namespace": "a"*64, "mode": "nvidia"}
        with patch.object(m.vol, "namespace_digest", return_value=context["namespace"]), \
             patch.object(m.install_checks, "hardware", return_value=(
                 {"cdi_all": True, "host_gpu_detected": True,
                  "temporary_xserver_permission_on": False,
                  "broad_devices_permission_off": True}, ["NVIDIA host prerequisites not satisfied"])):
            for operation in ("start", "activate", "repair", "rollback-image"):
                with self.subTest(operation=operation), self.assertRaisesRegex(m.Error, "temporary_xserver_permission_on"):
                    m.check_prerequisites(context, operation, Mock(), Mock())


class ColdNetworkTests(unittest.TestCase):
    def test_only_existing_inactive_network_is_allowed(self):
        report = {"quiescent": False, "quiescence_blockers": ["Retained network not active"],
                  "unit_states": {tx.KEEP: {"load": "loaded", "active": "inactive"}}}
        podman = Mock(return_value="ai-contained-m1-net")
        with patch.object(m.guard, "verify", return_value=None), \
             patch.object(m.quiet, "check", return_value=report), \
             patch.object(m.storage, "protected_names", return_value={"volume"}), \
             patch.object(m.storage.old_rollback, "no_target_consumers") as consumers:
            args = (None, Mock(), podman, {}, [])
            with self.assertRaisesRegex(m.Error, "Retained network not active"):
                m.storage.stopped(*args)
            self.assertTrue(m.storage.stopped(*args, allow_inactive_network=True))
            consumers.assert_called_once_with(podman, {"volume"}, [])
            report["quiescence_blockers"].append("Named volume consumers still exist")
            with self.assertRaisesRegex(m.Error, "Named volume consumers"):
                m.storage.stopped(*args, allow_inactive_network=True)
            report["quiescence_blockers"].pop()
            for state in ("failed", "activating"):
                report["unit_states"][tx.KEEP]["active"] = state
                with self.assertRaises(m.Error):
                    m.storage.stopped(*args, allow_inactive_network=True)
            report["unit_states"][tx.KEEP]["active"] = "inactive"
            podman.return_value = "different"
            with self.assertRaises(m.Error):
                m.storage.stopped(*args, allow_inactive_network=True)

    def test_policy_verification_propagates_cold_network_option(self):
        observed = ({"network": {"fragment": "/network"}}, {"network": "expected"})
        with patch.object(m.policy, "observe", return_value=observed) as observe, \
             patch.object(m.policy, "match_generated", return_value=True):
            self.assertTrue(m.policy.verify(None, {}, None, check=lambda: True,
                            native=lambda _: True, allow_inactive_network=True)["passed"])
            self.assertEqual(observe.call_count, 2)
            self.assertTrue(all(c.kwargs["allow_inactive_network"] for c in observe.call_args_list))


class BackupTests(unittest.TestCase):
    def test_single_verified_backup_and_no_restore_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = {"id": "a"*32, "plan_sha256": "b"*64, "source_volumes": {"workspace": "existing"}}
            context = {"namespace": "c"*64, "mode": "nvidia"}
            archive = Mock()
            archive.create_archives.return_value = True
            archive.backups.receipts = {"workspace": {"logical_bytes": 12}}
            with patch.object(m.storage, "Storage", return_value=archive):
                result = Path(m.create_backup(Path(tmp), plan, context, {}, {"execution": BASE}, Mock(), Mock()))
            receipt = m.reg.read(result / "backup.json")
            self.assertEqual(receipt["volumes"], plan["source_volumes"])
            self.assertEqual(receipt["archives"], archive.backups.receipts)
            self.assertFalse(receipt["models_and_secrets_archived"])
            archive.create_archives.assert_called_once()
            archive.create_reserve.assert_not_called()


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.config = Path("/fixture/config")
        self.registry = Mock(root=Path("/fixture/backups/migration-transactions"))
        self.actual = {m.EXEC: ORIGINAL, **{
            rel: m.component_source(ORIGINAL, image, component=name)
            for name, rel, image in ((name, rel, "d"*64 if name == "inference" else "e"*64)
                                     for name, rel in m.CORE.items())}}
        self.plan = {"candidate_images": {"execution": BASE, "inference": "d"*64, "webui": "e"*64},
                     "source_volumes": {"workspace": "existing-workspace"}}
        self.context = {"manifest": {"after": self.actual}, "approved_ids": [], "mode": "nvidia"}
        self.manager = Mock()
        self.manager.permit.return_value = True
        self.query = Mock(return_value="inactive")
        self.podman = Mock()
        self.ask = Mock(side_effect=lambda p: p)
        self.show = Mock()
        self.host = Mock()
        self.verify = Mock(return_value={"passed": True})
        self.runtime = Mock(return_value={"passed": True})
        self.value = ops.seal({"operation": "activate", "target_image": NEW, "current_image": BASE,
                               "next_previous_image": BASE, "deployment_state": "stopped",
                               "candidate_smoke": {"fixture": True}})
        self.files = dict(self.actual)
        self.events = []
        def replace(path, raw, mode, data):
            rel = str(path.relative_to(self.config))
            self.assertIn(rel, (m.EXEC, *m.CORE.values()))
            self.assertEqual(pub.unpack(self.files[rel]), (raw, mode))
            self.files[rel] = pub.record(data, mode)
            self.events.append("replace")
        self.patches = [
            patch.object(m, "review", side_effect=self.review_fixture),
            patch.object(m, "baseline", return_value=(self.plan, self.context, self.actual, BASE, None)),
            patch.object(m, "effective_volumes", return_value=self.plan["source_volumes"]),
            patch.object(m.pub, "inspect", side_effect=lambda _: dict(self.files)),
            patch.object(m.storage, "stopped", return_value=True),
            patch.object(m.storage, "protected_names", return_value={"existing-workspace"}),
            patch.object(m.qualification, "smoke", return_value=0),
            patch.object(m.migration_switchback, "replace_exact", side_effect=replace),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def review_fixture(self, *args, **kwargs):
        # Existing execution-only scenarios use the same full component maps
        # emitted by real review(), without adding host observations.
        row = {k:v for k,v in self.value.items() if k != "plan_sha256"}
        images = dict(self.plan["candidate_images"], execution=row.get("current_image", BASE))
        previous = dict.fromkeys(images)
        targets = dict(images, execution=row.get("target_image", BASE))
        next_previous = dict(previous, execution=row.get("next_previous_image"))
        defaults = {"component":"execution","images":images,"previous_images":previous,
                    "target_images":targets,"target_previous_images":next_previous,
                    "backup_before_switch":False}
        return ops.seal(dict(defaults, **row))

    def run_m(self, operation="activate", apply=True, interactive=True, component="execution", update_image=None):
        return m.run(self.config, self.registry, operation, "fixture", Path("/fixture/cache"),
                     self.query, self.podman, Mock(), Mock(), self.host, self.ask, self.show,
                     apply=apply, interactive=interactive, lock=nullcontext,
                     manager_factory=lambda *a: self.manager,
                     verify_policy=self.verify, validate_runtime=self.runtime,
                     component=component, update_image=update_image)

    def test_preview_and_rejection_do_not_mutate(self):
        self.assertEqual(self.run_m(apply=False), 0)
        self.ask.assert_not_called()
        self.assertFalse(self.manager.mock_calls)
        self.ask.side_effect = lambda _: "NO"
        with self.assertRaises(m.Error):
            self.run_m()
        self.assertFalse(self.manager.mock_calls)
        self.assertEqual(self.files, self.actual)

    def test_noninteractive_does_not_observe(self):
        with self.assertRaises(m.Error):
            self.run_m(interactive=False)
        self.host.assert_not_called()

    def test_plan_drift_rejected_before_mutation(self):
        def change(_):
            self.value = ops.seal({"different": True})
            return "ACTIVATE"
        self.ask.side_effect = change
        with self.assertRaises(m.Error):
            self.run_m()
        self.assertFalse(self.manager.mock_calls)

    def test_smoke_failure_leaves_deployment_unchanged(self):
        m.qualification.smoke.return_value = 1
        with self.assertRaises(m.Error):
            self.run_m()
        self.assertFalse(self.manager.mock_calls)
        self.assertEqual(self.files, self.actual)

    def test_activation_preserves_volumes_and_validates(self):
        self.assertEqual(self.run_m(), 0)
        self.assertEqual(m.selection(ORIGINAL, self.files[m.EXEC]), (NEW, BASE))
        self.assertEqual(self.events, ["replace"])
        self.assertEqual(self.runtime.call_args.args[3]["execution"], NEW)
        self.assertEqual(self.runtime.call_args.args[4], self.plan["source_volumes"])
        self.manager.command.assert_any_call("daemon-reload")
        self.manager.command.assert_any_call("start", tx.NEW[0])
        self.assertTrue(self.show.call_args.args[0]["persistent_data_preserved"])
        self.podman.assert_not_called()

    def test_failed_start_aborts_restores_source_without_starting_fallback(self):
        self.runtime.side_effect = m.Error("health failed")
        with self.assertRaises(m.Error):
            self.run_m()
        self.assertEqual(self.files, self.actual)
        self.assertEqual(self.events, ["replace", "replace"])
        starts = [call.args for call in self.manager.command.call_args_list if call.args[0] == "start"]
        self.assertEqual(starts, [("start", tx.NEW[0])])

    def test_rollback_restores_exact_original_source(self):
        selected = dict(self.actual, **{m.EXEC: m.execution_source(ORIGINAL, NEW, BASE)})
        self.files = dict(selected)
        m.baseline.return_value = self.plan, self.context, selected, NEW, BASE
        self.value = ops.seal({"operation": "rollback-image", "target_image": BASE,
                               "current_image": NEW, "next_previous_image": None,
                               "deployment_state": "stopped", "candidate_smoke": None})
        self.assertEqual(self.run_m("rollback-image"), 0)
        self.assertEqual(self.files, self.actual)
        self.assertEqual(self.runtime.call_args.args[3]["execution"], BASE)

    def test_backup_stops_without_restart_or_source_change(self):
        self.value = ops.seal({"operation": "backup", "target_image": BASE, "current_image": BASE,
                               "next_previous_image": None, "deployment_state": "active",
                               "candidate_smoke": None})
        with patch.object(m, "create_backup", return_value="/fixture/backups/manual-backup-test") as backup:
            self.assertEqual(self.run_m("backup"), 0)
            backup.assert_called_once()
        self.manager.stop_role.assert_called_once_with(tx.NEW)
        self.runtime.assert_not_called()
        self.assertEqual(self.events, [])
        self.assertEqual(self.show.call_args.args[0]["runtime"]["backup_path"], "/fixture/backups/manual-backup-test")

    def test_package_image_checks_actual_selection(self):
        observed = {"single_healthy_deployment": True, "detected_healthy_role": "new"}
        with patch.object(m, "selected_image") as verify:
            m.baseline.return_value = self.plan, self.context, self.actual, NEW, BASE
            self.podman.return_value = NEW
            self.assertEqual(m.package_image(self.config, self.registry, observed, BASE, self.podman), NEW)
            verify.assert_called_once_with(self.podman, NEW, BASE)
            self.podman.return_value = PREVIOUS
            with self.assertRaises(m.Error):
                m.package_image(self.config, self.registry, observed, BASE, self.podman)

    def test_core_switch_backs_up_and_changes_only_selected_source(self):
        images = self.plan["candidate_images"]
        target = dict(images, inference=NEW)
        self.value = ops.seal({"operation":"update","component":"inference",
            "target_image":BASE,"current_image":BASE,"next_previous_image":None,
            "deployment_state":"active","candidate_smoke":None,"images":images,
            "target_images":target,"target_previous_images":dict.fromkeys(images) | {"inference":images["inference"]},
            "backup_before_switch":True})
        def backup(*args, **kwargs):
            self.assertEqual(self.files,self.actual)
            self.assertEqual(args[4],images)
            return "/fixture/backups/manual-backup-test"
        with patch.object(m,"create_backup",side_effect=backup) as saved, \
             patch.object(m.policy,"source_path",side_effect=lambda unit:
                          "containers/systemd/"+unit.removesuffix(".service")+".container"):
            self.assertEqual(self.run_m("update",component="inference",update_image=NEW),0)
        saved.assert_called_once()
        self.assertEqual(self.files[m.EXEC],self.actual[m.EXEC])
        self.assertEqual(self.files[m.CORE["webui"]],self.actual[m.CORE["webui"]])
        self.assertEqual(m.component_selection(self.actual[m.CORE["inference"]],
            self.files[m.CORE["inference"]],component="inference"),(NEW,images["inference"]))
        self.assertEqual(self.runtime.call_args.args[3],target)
        self.assertEqual(self.show.call_args.args[0]["backup_path"],"/fixture/backups/manual-backup-test")

    def test_execution_base_switch_and_exact_reverse(self):
        images = self.plan["candidate_images"]
        self.value = ops.seal({"operation":"update","component":"execution",
            "target_image":NEW,"current_image":BASE,"next_previous_image":BASE,
            "deployment_state":"active","candidate_smoke":None,
            "execution_base":BASE,"target_execution_base":NEW,
            "backup_before_switch":True})
        with patch.object(m,"create_backup",return_value="/fixture/backups/manual-backup-test"), \
             patch.object(m.policy,"source_path",side_effect=lambda unit:
                          "containers/systemd/"+unit.removesuffix(".service")+".container"):
            self.assertEqual(self.run_m("update",update_image=NEW),0)
            self.assertEqual(m.execution_base(self.plan,self.files),NEW)
            self.assertEqual(m.selection(ORIGINAL,self.files[m.EXEC]),(NEW,BASE))
            selected = dict(self.files)
            m.baseline.return_value = self.plan,self.context,selected,NEW,BASE
            self.value = ops.seal({"operation":"rollback-image","component":"execution",
                "target_image":BASE,"current_image":NEW,"next_previous_image":None,
                "deployment_state":"active","candidate_smoke":None,
                "execution_base":NEW,"target_execution_base":BASE,
                "backup_before_switch":True})
            self.assertEqual(self.run_m("rollback-image"),0)
            self.assertEqual(self.files,self.actual)

    def test_stop_does_not_start_or_replace(self):
        self.value = ops.seal({"operation": "stop", "target_image": BASE, "current_image": BASE,
                               "next_previous_image": None, "deployment_state": "active",
                               "candidate_smoke": None})
        self.assertEqual(self.run_m("stop"), 0)
        self.manager.stop_role.assert_called_once_with(tx.NEW)
        self.runtime.assert_not_called()
        self.assertEqual(self.events, [])
        self.assertEqual(self.show.call_args.args[0]["deployment_state"], "stopped")


class ExecutionBaseReviewTests(unittest.TestCase):
    def setUp(self):
        self.registry = Mock(root=Path("/fixture/backups/migration-transactions"))
        self.config = Path("/fixture/config")
        self.cache = Path("/fixture/cache")
        self.images = {"execution":BASE,"inference":"d"*64,"webui":"e"*64}
        self.plan = {"id":"a"*32,"plan_sha256":"f"*64,"candidate_images":self.images,
                     "source_volumes":{"workspace":"existing-workspace"}}
        self.actual = {m.EXEC: ORIGINAL}
        self.context = {"secret_names":[],"mode":"cpu"}
        self.binding = {"identity":self.plan["id"],"base":{
            "image_id":NEW,"plan_sha256":"d"*64,"platform":"linux/amd64"}}
        self.podman = Mock(return_value="existing-workspace")
        for obj,name,value in ((m,"baseline",(self.plan,self.context,self.actual,BASE,None)),
            (m.guard,"verify","new"), (m,"check_prerequisites",None),
            (m,"effective_volumes",self.plan["source_volumes"]),
            (m,"core_selections",{"inference":("d"*64,None),"webui":("e"*64,None)}),
            (m,"verify_core_image",None),(m,"unit_snapshot","active"),
            (m,"verify_execution_base",None),(m,"verify_execution_selection",None)):
            p = patch.object(obj,name,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def choose(self,image,previous,base=None):
        actual = {m.EXEC:m.execution_source(ORIGINAL,image,previous,base=base)}
        m.baseline.return_value = self.plan,self.context,actual,image,previous

    def review(self,operation,slot=None,image=None):
        return m.review(self.config,self.registry,operation,slot,self.cache,
                        Mock(),self.podman,Mock(),update_image=image)

    def test_core_update_requires_plain_base_and_backup(self):
        reviewed = self.review("update",image=NEW)
        self.assertEqual(reviewed["execution_base"],BASE)
        self.assertEqual(reviewed["target_execution_base"],NEW)
        self.assertEqual(reviewed["target_images"],dict(self.images,execution=NEW))
        self.assertEqual(reviewed["target_previous_images"]["execution"],BASE)
        self.assertTrue(reviewed["backup_before_switch"])
        self.choose(PREVIOUS,BASE)
        with self.assertRaisesRegex(m.Error,"Activate the selected Execution base"):
            self.review("update",image=NEW)

    def test_core_rollback_to_original_and_derivative_rollback_to_selected_base(self):
        self.choose(NEW,BASE,NEW)
        result = self.review("rollback-image")
        self.assertEqual(result["target_execution_base"],BASE)
        self.assertEqual(result["target_image"],BASE)
        self.assertTrue(result["backup_before_switch"])
        self.choose(PREVIOUS,NEW,NEW)
        result = self.review("rollback-image")
        self.assertEqual(result["target_execution_base"],NEW)
        self.assertEqual(result["target_image"],NEW)
        self.assertFalse(result["backup_before_switch"])
        self.assertEqual(self.review("activate",slot="base")["target_image"],NEW)

    def test_activation_uses_selected_binding_and_refuses_stale_candidate(self):
        self.choose(NEW,BASE,NEW)
        slot = "7"*64
        with patch.object(m,"execution_binding",return_value=self.binding), \
             patch.object(m.qualification,"plan",return_value={"candidate":{"image_id":PREVIOUS}}) as smoke:
            result = self.review("activate",slot=slot)
            smoke.assert_called_once_with(slot,self.cache,self.podman,installation=self.binding)
            self.assertEqual(result["target_execution_base"],NEW)
            self.assertEqual(result["target_image"],PREVIOUS)
            smoke.side_effect = m.Error("Candidate belongs to a different installation or Execution base")
            with self.assertRaisesRegex(m.Error,"different installation"):
                self.review("activate",slot=slot)


class RefreshedPackageBindingTests(unittest.TestCase):
    def test_managed_derivative_requires_bound_receipt_even_without_base_marker(self):
        from lifecycle import cache_ownership
        registry = Mock()
        plan = {"candidate_images":{"execution":BASE}}
        owner = "1"*32
        slot = "2"*64
        cache = Path("/fixture/cache")
        podman = Mock()
        row = {"phase":"published","kind":"python-build","image_id":PREVIOUS,"slot":slot}
        binding = {"identity":"3"*32,"base":{"image_id":NEW,
                   "plan_sha256":"4"*64,"platform":"linux/amd64"}}
        with patch.object(m,"selected_image"), \
             patch.object(ops,"image_config",return_value=({}, {cache_ownership.LABEL:owner})), \
             patch.object(cache_ownership,"records",return_value=([row],[])) as records, \
             patch.object(m,"execution_binding",side_effect=lambda r,p,b,q: binding if b==NEW else None), \
             patch.object(m.qualification,"plan",return_value={"candidate":{"image_id":PREVIOUS}}) as smoke:
            m.verify_execution_selection(registry,plan,PREVIOUS,NEW,podman,cache)
            records.assert_called_once_with(cache,operation_id=owner,receipt_only=True)
            smoke.assert_called_once_with(slot,cache,podman,installation=binding)
            smoke.side_effect = m.Error("Candidate belongs to a different installation or Execution base")
            with self.assertRaisesRegex(m.Error,"different installation"):
                m.verify_execution_selection(registry,plan,PREVIOUS,BASE,podman,cache)
            self.assertIsNone(smoke.call_args.kwargs["installation"])
            records.return_value = ([],["invalid record"])
            with self.assertRaisesRegex(m.Error,"ownership differs"):
                m.verify_execution_selection(registry,plan,PREVIOUS,NEW,podman,cache)

    def test_package_context_verifies_running_identity_and_migration_binding(self):
        from test_package_operations import observed
        observation = observed()
        ref = {"id":"3"*32,"plan_sha256":"5"*64}
        observation["transaction"]["reference"] = ref
        plan = dict(ref,candidate_images={"execution":BASE})
        binding = {"identity":ref["id"],"base":{"image_id":NEW,
                   "plan_sha256":"4"*64,"platform":"linux/amd64"}}
        actual = {m.EXEC:m.execution_source(ORIGINAL,NEW,BASE,base=NEW)}
        podman = Mock(return_value=NEW)
        with patch.object(m,"baseline",return_value=(plan,{},actual,NEW,BASE)), \
             patch.object(m,"verify_execution_base"), patch.object(m,"verify_execution_selection"), \
             patch.object(m,"execution_binding",return_value=binding):
            result,evidence,running = m.package_context(None,Mock(),observation,Mock(),podman)
            self.assertEqual(result,{"installation":binding,"deployment_state":"active"})
            self.assertEqual(evidence["components"]["execution"],binding["base"])
            self.assertEqual(running,NEW)
            podman.return_value = BASE
            with self.assertRaises(ops.Error):
                m.package_context(None,Mock(),observation,Mock(),podman)


if __name__ == "__main__":
    unittest.main()
