# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lifecycle import migration_host_coordinator as c
from lifecycle import migration_registry as r, migration_mapping as m


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.registry=r.Registry(Path(self.temp.name)/"registry")
        self.registry.initialize()
        self.volumes=dict(m.adoption.VOLUMES)
        self.images={k:"b"*64 for k in m.adoption.NAMES}
        self.context={"schema":1,"manifest":{"plan_sha256":"d"*64},
                      "legacy_images":self.images,"mode":"nvidia","namespace":"c"*64,
                      "approved_ids":[],"guard_baseline":{"kind":"existing"},
                      "artifact_evidence":"e"*64,"secret_names":sorted(m.adoption.SECRETS.values())}
        self.manifest=patch.object(c.pub,"validate_manifest",return_value=True)
        self.manifest.start()
        self.addCleanup(self.manifest.stop)

    def plan(self,identity="a"*32,previous=None,volumes=None):
        return c.make_plan(identity,previous,volumes or self.volumes,self.images,self.context)

    def factory(self,root,plan,context):
        self.assertEqual(r.read(root/c.CONTEXT),context)
        self.host=Fixture(root,plan)
        return self.host

    def migrate(self,plan,factory=None):
        return c.migrate(self.registry,plan,self.context,"MIGRATE "+plan["plan_sha256"],
                         lambda:(plan,self.context),factory or self.factory,lock=nullcontext)

    def rollback(self,factory=None):
        review=c.rollback_plan(self.registry)
        return c.rollback(self.registry,review,"ROLLBACK "+review["plan_sha256"],
                          lambda _:True,factory or self.factory,lock=nullcontext)

    def test_complete_forward_rollback_retry(self):
        plan=self.plan()
        self.assertEqual(self.migrate(plan)["outcome"],"activated")
        self.assertEqual(self.host.calls,list(r.tx.STEPS))
        result=self.rollback()
        self.assertEqual(result["outcome"],"rolled-back")
        self.assertEqual(self.host.calls,list(r.ROLLBACK_STEPS))
        next_plan=self.plan("b"*32,r.reference(plan),result["live_volumes"])
        self.assertEqual(self.migrate(next_plan)["outcome"],"activated")
        self.assertTrue((self.registry.directory(r.reference(plan))/"activation.json").exists())

    def test_failed_forward_keeps_durable_context(self):
        plan=self.plan()
        def factory(*args):
            a=self.factory(*args)
            a.fail="backup_writable"
            return a
        with self.assertRaises(RuntimeError):
            self.migrate(plan,factory)
        self.assertTrue(self.host.contained)
        self.assertEqual(self.registry.inspect()["journal"]["pending"],"backup_writable")
        self.assertEqual(self.rollback()["live_volumes"],self.volumes)

    def test_rollback_of_pending_forward_is_healthy_and_can_retry(self):
        from lifecycle import migration_status as status, migration_guard as guard
        plan=self.plan()
        def factory(*args):
            a=self.factory(*args)
            a.fail="backup_writable"
            return a
        with self.assertRaises(RuntimeError):
            self.migrate(plan,factory)
        self.rollback()
        config=Path(self.temp.name)/"config"
        guard.selector_path(config).mkdir(parents=True)
        names=set(status.runtime.names_for("legacy").values())
        query=lambda *a:"active" if a[1].removesuffix(".service") in names else "inactive"
        podman=lambda *a:"\n".join(names) if a[0]=="ps" else "running healthy"
        with patch.object(guard,"verify",return_value="legacy"):
            result=status.report(config,self.registry,query,podman)
        self.assertEqual(result["transaction"]["pending"],"backup_writable")
        self.assertTrue(result["transaction"]["rolled_back"])
        self.assertTrue(result["single_healthy_deployment"])
        self.assertEqual(result["next_action"],"migrate")

    def test_failed_containment_preserves_original_failure_and_pending_intent(self):
        plan=self.plan()
        def factory(*args):
            a=self.factory(*args)
            a.fail="backup_writable"
            def fail_containment():
                raise OSError("private details")
            a.containment=fail_containment
            return a
        with self.assertRaisesRegex(RuntimeError,"injected fault") as error:
            self.migrate(plan,factory)
        self.assertIn("Failed stage: backup_writable",c.diagnostic.notes(error.exception))
        self.assertTrue(any("Containment incomplete" in n for n in c.diagnostic.notes(error.exception)))
        self.assertEqual(self.registry.inspect()["journal"]["pending"],"backup_writable")

    def test_rollback_restarts_after_pending_step_and_retains_evidence(self):
        plan=self.plan()
        self.migrate(plan)
        def factory(*args):
            a=self.factory(*args)
            a.fail="start_prior"
            return a
        with self.assertRaises(RuntimeError):
            self.rollback(factory)
        root=self.registry.directory(r.reference(plan))
        pending=r.read(root/"rollback-journal.json")
        self.assertEqual(pending["pending"],"start_prior")
        self.assertEqual(self.rollback()["outcome"],"rolled-back")
        checkpoints=list(root.glob("rollback-checkpoint-*.json"))
        self.assertEqual(len(checkpoints),1)
        self.assertEqual(r.read(checkpoints[0]),pending)

    def test_missing_write_marker_after_permission_blocks_retry(self):
        plan=self.plan()
        self.migrate(plan)
        def factory(*args):
            a=self.factory(*args)
            a.fail="start_prior"
            return a
        with self.assertRaises(RuntimeError):
            self.rollback(factory)
        root=self.registry.directory(r.reference(plan))
        (root/c.WRITE_INTENT).unlink()
        with self.assertRaises(c.Error):
            c.rollback_plan(self.registry)

    def test_context_tamper_blocks_registry(self):
        plan=self.plan()
        self.migrate(plan)
        root=self.registry.directory(r.reference(plan))
        changed=dict(self.context,mode="cpu")
        r.replace(root/c.CONTEXT,self.context,changed)
        with self.assertRaises(r.Error):
            self.registry.inspect()

    def test_changed_preflight_does_not_publish_attempt(self):
        plan=self.plan()
        with self.assertRaises(r.Error):
            c.migrate(self.registry,plan,self.context,"MIGRATE "+plan["plan_sha256"],
                      lambda:(plan,{}),self.fail,lock=nullcontext)
        self.assertIsNone(self.registry.inspect())


class Fixture:
    def __init__(self,root,plan):
        self.root=root
        self.plan=plan
        self.calls=[]
        self.contained=False
        self.report={"passed":True}
        self.fail=None

    def forward(self,step):
        self.calls.append(step)
        if step==self.fail:
            raise RuntimeError("injected fault")
        return True

    def verified(self,step):
        return step in self.calls

    def containment(self):
        self.contained=True

    def rollback_step(self,step,review):
        if step=="permit_prior":
            receipt=r.seal({"schema":1,"transaction":r.reference(self.plan),
                            "volumes":review["recovery_volumes"],"recovery_data":review["recovery_data"]})
            if not (self.root/c.WRITE_INTENT).exists():
                r.write(self.root/c.DATA_RECEIPT,receipt)
                r.write(self.root/c.WRITE_INTENT,{"schema":1,"transaction":r.reference(self.plan),
                                                   "recovery_sha256":receipt["plan_sha256"]})
        return self.forward(step)

    def rollback_verified(self,step,review):
        return self.verified(step)


class RecoveryRiskTests(unittest.TestCase):
    def test_rollback_containment_even_if_capture_never_completed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            host=object.__new__(c.Host)
            host.root=root
            host.plan=r.plan("a"*32,None,m.adoption.VOLUMES,
                             {k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
            j=r.tx.Journal(root,host.plan["plan_sha256"])
            j.initialize()
            calls=[]
            host.ensure_guards=lambda **kw:calls.append("fence")
            host.stopped=lambda:True
            class Manager:
                def stop_both(_,check):
                    calls.append("stop")
            host.manager=Manager()
            host.containment()
            self.assertEqual(calls,[])
            r.RollbackJournal(root,r.reference(host.plan),j.read()).initialize()
            host.containment()
            self.assertEqual(calls,["fence","stop"])

    def test_existing_write_intent_never_reverifies_pristine_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            host=object.__new__(c.Host)
            host.root=root
            host.plan=r.plan("a"*32,None,m.adoption.VOLUMES,
                             {k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
            receipt=r.seal({"schema":1,"transaction":r.reference(host.plan),"test":"identity"})
            host.recovery_identity=lambda review:receipt
            r.write(root/c.DATA_RECEIPT,receipt)
            r.write(root/c.WRITE_INTENT,{"schema":1,"transaction":r.reference(host.plan),
                                      "recovery_sha256":receipt["plan_sha256"]})
            host.store=None
            self.assertTrue(host.prior_data({"recovery_data":"verified-reserve"}))
            host.recovery_identity=lambda review:dict(receipt,test="different")
            with self.assertRaises(c.Error):
                host.prior_data({"recovery_data":"verified-reserve"})

    def test_permission_intent_is_durable_before_permit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            host=object.__new__(c.Host)
            host.root=root
            host.plan=r.plan("a"*32,None,m.adoption.VOLUMES,
                             {k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
            receipt=r.seal({"schema":1,"transaction":r.reference(host.plan)})
            r.write(root/c.DATA_RECEIPT,receipt)
            host.identities=lambda:True
            host.prior_data=lambda review:True
            host.final_policy=lambda expected:True
            host.stopped=lambda:True
            class Manager:
                def permit(_,role,check):
                    self.assertEqual(role,"legacy")
                    self.assertEqual(r.read(root/c.WRITE_INTENT)["recovery_sha256"],receipt["plan_sha256"])
                    raise RuntimeError("interrupted permit")
            host.manager=Manager()
            with self.assertRaises(RuntimeError):
                host.allow_prior({}, {})
            self.assertTrue((root/c.WRITE_INTENT).exists())
