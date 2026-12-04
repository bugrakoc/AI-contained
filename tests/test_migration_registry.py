# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from lifecycle import migration_mapping as m, migration_registry as r


class MappingTests(unittest.TestCase):
    def sources(self):
        files={}
        for component,name in m.adoption.NAMES.items():
            lines=["[Container]","Image=immutable"]
            for key,(dest,rw) in m.adoption.MOUNTS[component].items():
                opts="Z,U,nocopy" if key=="workspace" else "rw" if rw else "ro"
                lines.append("Volume="+m.adoption.VOLUMES[key]+":"+dest+":"+opts)
            if component!="inference":
                lines.append("Volume=%t/ai-contained-m2-ipc:/ipc:"+("rw,z" if component=="execution" else "ro,z"))
            files["containers/systemd/"+name+".container"]="\n".join(lines)+"\n"
        return files

    def test_retry_mapping_roundtrip(self):
        files=self.sources()
        original=m.source_mapping(files,"legacy")
        restored={**original,**{k:"ai-contained-m3-rollback-"+"a"*24+"-"+k for k in m.WRITABLE}}
        changed=m.remap(files,"legacy",original,restored)
        self.assertEqual(m.source_mapping(changed,"legacy"),restored)
        self.assertEqual(m.remap(changed,"legacy",restored,original),files)

    def test_wrong_modes_duplicates_foreign_names_refused(self):
        files=self.sources()
        rel="containers/systemd/ai-contained-m1-inference.container"
        for value in (files[rel].replace("/models:ro","/models:rw"),
                      files[rel]+"Volume=ai-contained-m1-models:/models:ro\n",
                      files[rel].replace("ai-contained-m1-ollama-state","foreign")):
            with self.assertRaises(m.Error):
                m.source_mapping(dict(files,**{rel:value}),"legacy")

    def test_mapped_backup_uses_current_source(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            volumes=dict(m.adoption.VOLUMES,ui="ai-contained-m3-rollback-"+"b"*24+"-ui")
            b=m.MappedBackups(Path(tmp),None,None,"a"*64,"b"*64,volumes=volumes)
            with patch.object(m.vol,"path_for",return_value="fixture") as query:
                self.assertEqual(b.source("ui"),"fixture")
                query.assert_called_once_with(None,volumes["ui"])


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.registry=r.Registry(Path(self.temp.name)/"registry")
        self.registry.initialize()
        self.volumes=dict(m.adoption.VOLUMES)

    def plan(self,identity="a"*32,previous=None,volumes=None):
        return r.plan(identity,previous,self.volumes if volumes is None else volumes,
                      {k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})

    def begin(self,p=None):
        p=self.plan() if p is None else p
        return self.registry.begin(p,"MIGRATE "+p["plan_sha256"],p["source_volumes"])

    def test_no_second_attempt_before_rollback(self):
        p=self.plan()
        self.begin(p)
        with self.assertRaises(r.Error):
            self.begin(self.plan("b"*32,r.reference(p)))
        self.assertEqual(self.registry.inspect()["reference"],r.reference(p))

    def test_orphan_blocks_new_attempt(self):
        (self.registry.root/"attempts"/("a"*32)).mkdir(mode=0o700)
        with self.assertRaises(r.Error):
            self.begin()

    def test_pending_unfence_is_data_risk(self):
        p=self.plan()
        root=self.begin(p)
        j=r.tx.Journal(root,p["plan_sha256"])
        for step in r.tx.STEPS[:8]:
            j.advance(step,lambda:None,lambda:True)
        with self.assertRaises(RuntimeError):
            j.advance("unfence_new",lambda: (_ for _ in ()).throw(RuntimeError("interrupt")),lambda:True)
        self.assertEqual(self.registry.inspect()["recovery_data"],"verified-reserve")

    def test_retry_uses_completed_rollback_mapping(self):
        p=self.plan()
        root=self.begin(p)
        j=r.tx.Journal(root,p["plan_sha256"])
        for step in r.tx.STEPS[:9]:
            j.advance(step,lambda:None,lambda:True)
        rb=r.RollbackJournal(root,r.reference(p),j.read())
        rb.initialize()
        for step in r.ROLLBACK_STEPS:
            state=["before"]
            rb.advance(step,lambda:state[0],lambda:state.__setitem__(0,"after"))
        restored={**self.volumes,**{k:"ai-contained-m3-restore-"+p["plan_sha256"][:24]+"-"+k for k in m.WRITABLE}}
        with self.assertRaises(r.Error):
            self.registry.finish(r.reference(p),"rolled-back",self.volumes,{"passed":True})
        self.registry.finish(r.reference(p),"rolled-back",restored,{"passed":True})
        with self.assertRaises(r.Error):
            self.begin(self.plan("b"*32,r.reference(p)))
        second=self.plan("b"*32,r.reference(p),restored)
        self.begin(second)
        self.assertEqual(self.registry.inspect()["plan"],second)
        self.assertTrue((root/"terminal.json").is_file())

    def test_rollback_reconciles_exact_after_without_replay(self):
        p=self.plan()
        root=self.begin(p)
        rb=r.RollbackJournal(root,r.reference(p),self.registry.inspect()["journal"])
        rb.initialize()
        state=["before"]
        def interrupted():
            state[0]="after"
            raise RuntimeError("interrupt")
        with self.assertRaises(RuntimeError):
            rb.advance(r.ROLLBACK_STEPS[0],lambda:state[0],interrupted)
        self.assertEqual(rb.read()["pending"],r.ROLLBACK_STEPS[0])
        rb.advance(r.ROLLBACK_STEPS[0],lambda:state[0],self.fail)
        self.assertEqual(rb.read()["completed"],[r.ROLLBACK_STEPS[0]])

    def test_unknown_partial_and_unapproved_mutation_block(self):
        p=self.plan()
        root=self.begin(p)
        rb=r.RollbackJournal(root,r.reference(p),self.registry.inspect()["journal"])
        rb.initialize()
        for observed in ("partial","unknown","after"):
            with self.assertRaises(r.Error):
                rb.advance(r.ROLLBACK_STEPS[0],lambda:observed,self.fail)
        self.assertIsNone(rb.read()["pending"])

    def test_tampered_plan_rejected(self):
        p=self.plan()
        root=self.begin(p)
        changed=dict(p,activation_authorized=True)
        (root/"plan.json").write_text(r.json.dumps(changed))
        with self.assertRaises(r.Error):
            self.registry.inspect()


    def test_activation_receipt_does_not_preclude_rollback(self):
        p=self.plan()
        root=self.begin(p)
        journal=r.tx.Journal(root,p["plan_sha256"])
        for step in r.tx.STEPS:
            journal.advance(step,lambda:None,lambda:True)
        self.registry.finish(r.reference(p),"activated",self.volumes,{"passed":True})
        self.assertIsNotNone(self.registry.inspect()["activation"])
        self.assertIsNone(self.registry.inspect()["terminal"])
        rb=r.RollbackJournal(root,r.reference(p),journal.read())
        rb.initialize()
        for step in r.ROLLBACK_STEPS:
            state=["before"]
            rb.advance(step,lambda:state[0],lambda:state.__setitem__(0,"after"))
        result=self.registry.finish(r.reference(p),"rolled-back",r.rollback_mapping(p,journal.read()),{"passed":True})
        self.assertEqual(result["outcome"],"rolled-back")
        self.assertTrue((root/"activation.json").is_file())


class WorkflowTests(unittest.TestCase):
    def test_forward_fault_at_every_boundary_and_recovery(self):
        from contextlib import nullcontext
        from lifecycle import migration_workflow as flow
        for fail in r.tx.STEPS:
            with self.subTest(step=fail), tempfile.TemporaryDirectory() as tmp:
                registry=r.Registry(Path(tmp)/"registry")
                registry.initialize()
                p=r.plan("a"*32,None,m.adoption.VOLUMES,{k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
                class Adapter:
                    def __init__(self):
                        self.mapping=dict(m.adoption.VOLUMES)
                        self.done=set()
                        self.rb=set()
                        self.contained=False
                    def live_mapping(self):
                        return self.mapping
                    def perform(self,step):
                        self.done.add(step)
                        if step==fail:
                            raise RuntimeError("fault after step mutation")
                    def verified(self,step):
                        return step in self.done
                    def contain(self):
                        self.contained=True
                    def observe_rollback(self,step,review):
                        return "after" if step in self.rb else "before"
                    def perform_rollback(self,step,review):
                        self.rb.add(step)
                        if step=="start_prior":
                            self.mapping=review["recovery_volumes"]
                    def runtime(self):
                        return {"passed":True}
                a=Adapter()
                with self.assertRaises(RuntimeError):
                    flow.migrate(registry,p,"MIGRATE "+p["plan_sha256"],lambda:p,a,lock=nullcontext)
                self.assertTrue(a.contained)
                self.assertEqual(registry.inspect()["journal"]["pending"],fail)
                review=flow.rollback_plan(registry)
                expected="verified-reserve" if r.tx.STEPS.index(fail)>=r.tx.DATA_RISK else "verified-originals"
                self.assertEqual(review["recovery_data"],expected)
                result=flow.rollback(registry,review,"ROLLBACK "+review["plan_sha256"],a,lock=nullcontext)
                self.assertEqual(result["outcome"],"rolled-back")
                self.assertEqual(result["live_volumes"],review["recovery_volumes"])

    def test_unapproved_workflow_cannot_take_lock(self):
        from lifecycle import migration_workflow as flow
        p=r.plan("a"*32,None,m.adoption.VOLUMES,{k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
        with self.assertRaises(r.Error):
            flow.migrate(None,p,"wrong",self.fail,None,lock=self.fail)
