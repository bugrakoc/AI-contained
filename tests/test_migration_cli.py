# SPDX-License-Identifier: GPL-3.0-only
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lifecycle import migration_cli as cli, migration_registry as r
from lifecycle import migration_mapping as m


class CLIApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.registry=r.Registry(self.root/"registry")
        self.plan=r.plan("a"*32,None,m.adoption.VOLUMES,
                         {k:"b"*64 for k in m.adoption.NAMES},{"source":"c"*64})
        self.context={"fixture":True}
        self.shown=[]
        self.calls=[]
        self.report={"blockers":[],"plan_sha256":self.plan["plan_sha256"]}
        self.opts=dict(apply=False,interactive=False,ask=self.fail,show=self.shown.append,
                       proposal=lambda *a:(self.plan,self.context,self.report),
                       migrate=self.fail,rollback=self.fail,lock=nullcontext)

    def invoke(self,command="migrate",**kwargs):
        return cli.run(command,self.root,self.registry,self.root/"history",
                       self.fail,self.fail,self.fail,**dict(self.opts,**kwargs))

    def test_preview_does_not_create_registry_or_prompt(self):
        self.assertEqual(self.invoke(),0)
        self.assertFalse(self.registry.root.exists())
        self.assertFalse(self.shown[0]["apply_allowed"])

    def test_noninteractive_apply_rejected_before_preflight(self):
        with self.assertRaises(cli.Error):
            self.invoke(apply=True,proposal=self.fail)
        self.assertFalse(self.shown)
        self.assertFalse(self.registry.root.exists())

    def test_wrong_phrase_never_invokes_coordinator(self):
        with self.assertRaises(cli.Error):
            self.invoke(apply=True,interactive=True,ask=lambda phrase:"yes")
        self.assertFalse(self.registry.root.exists())

    def test_exact_approval_and_recheck_forwarded(self):
        def migrate(registry,plan,context,answer,recheck,factory,*,lock):
            self.assertEqual(answer,"MIGRATE "+plan["plan_sha256"])
            self.assertEqual(recheck(),(plan,context))
            self.calls.append("migrate")
            return {"outcome":"activated"}
        self.assertEqual(self.invoke(apply=True,interactive=True,ask=lambda phrase:phrase,migrate=migrate),0)
        self.assertEqual(self.calls,["migrate"])
        self.assertEqual(self.shown[-1],{"outcome":"activated"})

    def test_rollback_binds_observation_and_rechecks_it(self):
        inner=r.seal({"operation":"fixture"})
        observations=iter([{"role":"new"},{"role":"legacy"}])
        def rollback(registry,review,answer,recheck,factory,*,lock):
            self.assertEqual(review,inner)
            self.assertEqual(answer,"ROLLBACK "+inner["plan_sha256"])
            self.assertFalse(recheck(inner))
            self.calls.append("blocked")
            raise cli.Error("changed")
        with patch.object(cli.coord,"rollback_plan",return_value=inner):
            with self.assertRaises(cli.Error):
                self.invoke("rollback",apply=True,interactive=True,ask=lambda phrase:phrase,
                            observe_rollback=lambda *a:next(observations),rollback=rollback)
        self.assertEqual(self.calls,["blocked"])
        self.assertNotEqual(self.shown[0]["approval_phrase"],"ROLLBACK "+inner["plan_sha256"])

    def test_rollback_preview_is_nonmutating(self):
        inner=r.seal({"operation":"fixture"})
        with patch.object(cli.coord,"rollback_plan",return_value=inner):
            self.assertEqual(self.invoke("rollback",observe_rollback=lambda *a:{"role":None}),0)
        self.assertFalse(self.registry.root.exists())
        self.assertFalse(self.shown[0]["apply_allowed"])
