# SPDX-License-Identifier: GPL-3.0-only
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lifecycle import migration_host_storage as s, migration_publication as p
from lifecycle import migration_registry as r, migration_mapping as m


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config=Path(self.tmp.name)/"config"
        self.config.mkdir(mode=0o700)
        self.root=Path(self.tmp.name)/"transaction"
        self.root.mkdir(mode=0o700)
        self.volumes=dict(m.adoption.VOLUMES)
        self.images={k:v[0] for k,v in m.adoption.REVIEWED.items()}
        for rel in p.cfg.OLD:
            path=self.config/rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text("[Unit]\nDescription=Fixture\n")
            path.chmod(0o700 if rel.endswith(".sh") else 0o600)
        for c,name in m.adoption.NAMES.items():
            lines=["[Container]","Image="+self.images[c]]
            for key,(dest,rw) in m.adoption.MOUNTS[c].items():
                opt="Z,U,nocopy" if key=="workspace" else "rw" if rw else "ro"
                lines.append("Volume="+self.volumes[key]+":"+dest+":"+opt)
            if c!="inference":
                lines.append("Volume=%t/ai-contained-m2-ipc:/ipc:"+("rw,z" if c=="execution" else "ro,z"))
            (self.config/"containers/systemd"/(name+".container")).write_text("\n".join(lines)+"\n")

    def capture(self):
        manifest=p.proposal(self.config,self.volumes,self.images,"nvidia")
        plan=r.plan("a"*32,None,self.volumes,self.images,{"configuration":manifest["plan_sha256"]})
        self.assertTrue(p.capture(self.config,self.root,manifest,plan))
        return plan,manifest

    def state(self,plan,count,pending=None):
        return {"schema":1,"plan_sha256":plan["plan_sha256"],"completed":list(r.tx.STEPS[:count]),"pending":pending}

    def test_forward_and_prewrite_rollback(self):
        plan,manifest=self.capture()
        self.assertTrue(p.publish(self.config,self.root,plan,lambda:True))
        self.assertEqual(p.inspect(self.config),manifest["after"])
        self.assertTrue(p.publish(self.config,self.root,plan,lambda:True,forward=self.state(plan,8)))
        self.assertEqual(p.inspect(self.config),manifest["before"])

    def test_known_partial_publication_recovers_to_reserve(self):
        plan,manifest=self.capture()
        for rel in ("containers/systemd/ai-contained-webui.container","systemd/user/ai-contained.target"):
            path=self.config/rel
            data,mode=p.unpack(manifest["after"][rel])
            p.stage.atomic_install(path,data,mode)
        self.assertTrue(p.publish(self.config,self.root,plan,lambda:True,
                                  forward=self.state(plan,8,"unfence_new")))
        self.assertEqual(m.source_mapping(p.components(p.inspect(self.config),"legacy"),"legacy"),
                         r.rollback_mapping(plan,self.state(plan,8,"unfence_new")))
        self.assertTrue(all(p.inspect(self.config)[rel] is None for rel in p.cfg.NEW))

    def test_retry_replaces_existing_exact_new_sources(self):
        plan,manifest=self.capture()
        p.publish(self.config,self.root,plan,lambda:True)
        # Simulate a previously staged but fenced M3 layout on retry.
        fresh={**self.volumes,**{k:"ai-contained-m3-rollback-"+"b"*24+"-"+k for k in m.WRITABLE}}
        for rel,content in m.remap(p.components(p.inspect(self.config),"legacy"),"legacy",self.volumes,fresh).items():
            (self.config/rel).write_text(content)
        newroot=self.root/"next"
        newroot.mkdir(mode=0o700)
        second=p.proposal(self.config,fresh,self.images,"nvidia")
        retry=r.plan("b"*32,None,fresh,self.images,{"configuration":second["plan_sha256"]})
        p.capture(self.config,newroot,second,retry)
        p.publish(self.config,newroot,retry,lambda:True)
        self.assertEqual(m.source_mapping(p.components(p.inspect(self.config),"new"),"new"),fresh)
        p.publish(self.config,newroot,retry,lambda:True,forward=self.state(retry,8))
        self.assertEqual(p.inspect(self.config),second["before"])

    def test_foreign_source_blocks_before_any_recovery_write(self):
        plan,manifest=self.capture()
        rel="containers/systemd/ai-contained-inference.container"
        path=self.config/rel
        path.write_text("foreign\n")
        before=p.inspect(self.config)
        with self.assertRaises(p.Error):
            p.publish(self.config,self.root,plan,lambda:True,forward=self.state(plan,7))
        self.assertEqual(p.inspect(self.config),before)

    def test_lost_fence_blocks_publication(self):
        plan,manifest=self.capture()
        with self.assertRaises(p.Error):
            p.publish(self.config,self.root,plan,lambda:False)
        self.assertEqual(p.inspect(self.config),manifest["before"])


class StorageBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/"archives").mkdir(mode=0o700)
        self.volumes={**m.adoption.VOLUMES,"ui":"ai-contained-m3-rollback-"+"b"*24+"-ui"}
        self.plan=r.plan("a"*32,None,self.volumes,{k:"b"*64 for k in m.adoption.NAMES},{"namespace":"c"*64})
        self.receipt={"inventory_sha256":"d"*64}
        r.write(self.root/"archives/ui.json",self.receipt)
        self.calls=[]
        self.target=s.reserve_names(self.plan)["ui"]
        def query(*args):
            if args[:2]==("volume","ls"):
                return ""
            if args[:2]==("volume","inspect"):
                return self.plan["plan_sha256"]
            if args[:1]==("info",):
                return "/store"
            self.fail(str(args))
        self.command=s.Commands(self.root,self.plan,query,lambda:True,
                                run=lambda args,root,timeout:self.calls.append(args) or "ok")
        self.prefix=("unshare","python3","-B","-c",s.vol.WORKER,str(s.vol.ROOT))

    def invoke(self,action,path,receipt=None,archive=None):
        return self.command(*self.prefix,action,path,str(archive or self.root/"archives/ui.tar"),json.dumps(receipt))

    def test_exact_current_source_only(self):
        with patch.object(s.vol,"path_for",side_effect=lambda q,n:(Path("/store")/n/"_data",{})):
            self.invoke("create","/store/"+self.volumes["ui"]+"/_data")
            with self.assertRaises(s.Error):
                self.invoke("create","/store/ai-contained-m2-ui/_data")
        self.assertEqual(len(self.calls),1)

    def test_restore_rejects_original_and_changed_receipt(self):
        target="/store/"+self.target+"/_data"
        with patch.object(s.vol,"path_for",side_effect=lambda q,n:(Path("/store")/n/"_data",{})):
            for path,receipt in (("/store/"+self.volumes["ui"]+"/_data",self.receipt),(target,{})):
                with self.assertRaises(s.Error):
                    self.invoke("restore",path,receipt)
            self.invoke("restore",target,self.receipt)
        self.assertEqual(len(self.calls),1)

    def test_reserve_verification_does_not_probe_original(self):
        target=Path("/store")/self.target/"_data"
        def path(q,n):
            self.assertEqual(n,self.target)
            return target,{}
        with patch.object(s.vol,"path_for",side_effect=path):
            self.invoke("verify",str(target),self.receipt)
        self.assertEqual(len(self.calls),1)

    def test_archive_and_volume_mutation_scope(self):
        with self.assertRaises(s.Error):
            self.invoke("create","/store/anything",archive=self.root/"other/ui.tar")
        with self.assertRaises(s.Error):
            self.command("volume","create","--label",s.vol.LABEL+"="+self.plan["plan_sha256"],self.volumes["ui"])
        with self.assertRaises(s.Error):
            self.command("volume","rm",self.target)
        self.assertFalse(self.calls)

    def test_lost_quiescence_blocks_create(self):
        self.command.check=lambda:False
        with self.assertRaises(s.Error):
            self.command("volume","create","--label",s.vol.LABEL+"="+self.plan["plan_sha256"],self.target)
        self.assertFalse(self.calls)
