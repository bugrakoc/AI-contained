# SPDX-License-Identifier: GPL-3.0-only
"""Real filesystem, archive, fence, journal and publication integration.

The Podman and systemd command boundary is simulated. No local container,
daemon, host configuration or actual deployment is accessed by these tests.
"""
from contextlib import nullcontext, ExitStack
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lifecycle import migration_host_coordinator as c
from lifecycle import migration_registry as r, migration_mapping as m
from lifecycle import migration_publication as pub, migration_guard as guard
from lifecycle import migration_host_storage as storage, migration_volume_backup as vol
from lifecycle import migration_archive as archive, migration_storage as sp
from lifecycle import migration_host_policy as policy, migration_quiescence as quiet


class HostBoundary:
    def __init__(self,root,config,volumes,images):
        self.root=root
        self.config=config
        self.store=root/"volumes"
        self.store.mkdir(mode=0o700)
        self.labels={}
        self.running="legacy"
        self.images=images
        self.calls=[]
        self.fail_start=False
        self.maps="0 1000 65536"
        for key,name in volumes.items():
            self.create_volume(name,"")
            (self.data(name)/"payload").write_text("baseline-"+key)
        self.namespace=vol.namespace_digest(self.podman)

    def data(self,name):
        return self.store/name/"_data"

    def create_volume(self,name,label):
        self.data(name).mkdir(parents=True,mode=0o700)
        self.labels[name]=label

    def mapping(self,role):
        return m.source_mapping(pub.components(pub.inspect(self.config),role),role)

    def podman(self,*args):
        if args[:1]==("info",):
            if args[-1]=="{{.Host.Security.Rootless}}":
                return "true"
            if args[-1]=="{{.Store.VolumePath}}":
                return str(self.store)
        if args[:2]==("secret","ls"):
            return "\n".join(sorted(m.adoption.SECRETS.values()))
        if args[:2]==("image","inspect"):
            return args[-1]
        if args[:2]==("unshare","cat"):
            return self.maps
        if args[:2]==("volume","ls"):
            return "\n".join(sorted(self.labels))
        if args[:2]==("volume","inspect"):
            name=args[-1]
            if name not in self.labels:
                raise c.Error("Unknown fixture volume")
            if args[3]==vol.VOLUME_FMT:
                return json.dumps({"Name":name,"Driver":"local","Options":{},
                                   "Mountpoint":str(self.data(name))})
            return self.labels[name]
        if args[:5]==("unshare","python3","-B","-c",sp.PATH_PROBE):
            path=Path(args[-1])
            assert path.is_dir() and self.store in path.parents
            return json.dumps({"namespace_root":True,"nested_mount":False,
                               "device":path.stat().st_dev,"available_bytes":10**12,
                               "uid":0,"gid":0})
        if args[:2]==("unshare","/usr/bin/du"):
            return "4096\t"+args[-1]
        if args[:2]==("ps","--all"):
            if self.running is None:
                return ""
            names=m.adoption.NAMES if self.running=="legacy" else {k:"ai-contained-"+k for k in m.adoption.NAMES}
            if args[2]=="--filter":
                name=args[3].removeprefix("volume=")
                mapping=self.mapping(self.running)
                return "\n".join(names[component] for component,mounts in m.adoption.MOUNTS.items()
                                 if any(mapping[key]==name for key in mounts))
            return "\n".join(sorted(names.values()))
        raise AssertionError("Unexpected simulated Podman query: "+repr(args[:4]))

    def query(self,*args):
        unit,prop=args[1],args[3]
        present=pub.inspect(self.config)[policy.source_path(unit)] is not None
        if prop=="LoadState":
            return "loaded" if present else "not-found"
        if prop=="ActiveState":
            active=quiet.ACTIVE_LEGACY if self.running=="legacy" else set(c.tx.NEW) if self.running=="new" else set()
            return "active" if unit in active or unit==c.tx.KEEP else "inactive"
        if prop=="DropInPaths":
            return str(guard.guard_path(self.config,unit))
        if prop=="NeedDaemonReload":
            return "no"
        if prop in policy.STOP_RELATIONS:
            return ""
        raise AssertionError("Unexpected fixture systemd query: "+repr(args))

    def system(self,*args):
        if args==("getenforce",):
            return "Enforcing"
        raise AssertionError("Unexpected fixture host query")

    def run(self,args,root,timeout):
        self.calls.append(args[:4])
        if args[:2]==("systemctl","--user"):
            if args[2]=="daemon-reload":
                return ""
            if args[2]=="stop":
                units=set(args[3:])
                assert guard.verify(self.config) is None
                if self.running=="legacy" and units&set(c.tx.OLD) or self.running=="new" and units&set(c.tx.NEW):
                    self.running=None
                return ""
            if args[2]=="start":
                role="new" if args[3]==c.tx.NEW[0] else "legacy"
                assert self.running is None and guard.verify(self.config)==role
                self.running=role
                if role=="legacy" and self.fail_start:
                    # Simulate an app write followed by a failed start. A
                    # second rollback must preserve this newer data.
                    (self.data(self.mapping(role)["ui"])/"payload").write_text("legacy-after-permit")
                    self.fail_start=False
                    raise c.Error("Injected legacy startup failure")
                return ""
        if args[:4]==("podman","--remote=false","volume","create"):
            label,name=args[5].split("=",1)[1],args[6]
            assert name not in self.labels
            self.create_volume(name,label)
            return name
        if args[:7]==("podman","--remote=false","unshare","python3","-B","-c",vol.WORKER):
            action,path,tar,receipt=args[8:]
            path,tar=Path(path),Path(tar)
            assert self.store in path.parents and root in tar.parents
            assert self.running is None and guard.verify(self.config) is None
            # Execute the actual archive implementation in this temporary
            # filesystem; simulate only the rootless namespace transport.
            if action=="create":
                return json.dumps(archive.create(path,tar))
            if action=="restore":
                archive.restore_empty(path,tar,json.loads(receipt))
            elif action=="verify":
                with archive.verified_stream(tar) as stream:
                    archive.verify(stream,json.loads(receipt))
            else:
                raise AssertionError("Unexpected archive action")
            return json.dumps({"inventory_sha256":archive.digest_json(archive.inventory(path))})
        raise AssertionError("Unexpected simulated mutation: "+repr(args[:4]))

    def stopped(self,config,query,podman,plan,ids):
        if guard.verify(config) is not None or self.running is not None:
            raise c.Error("Fixture not fenced and stopped")
        return True

    def verify_policy(self,config,expected,query,*,check):
        assert check() is True and pub.inspect(config)==expected
        return {"passed":True}

    def runtime(self,config,root,role,plan,volumes,images,query,podman,system_query,ids,mode,**kwargs):
        assert guard.verify(config)==role==self.running
        assert self.mapping(role)==volumes
        return {"passed":True,"role":role,"images":images}


class IntegratedHostTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.config=self.root/"config"
        self.config.mkdir(mode=0o700)
        self.registry=r.Registry(self.root/"registry")
        self.volumes={**m.adoption.VOLUMES,**{k:"ai-contained-m3-rollback-"+"a"*24+"-"+k for k in m.WRITABLE}}
        self.images={k:v[0] for k,v in m.adoption.REVIEWED.items()}
        for rel in pub.cfg.OLD:
            path=self.config/rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text("[Unit]\nDescription=Fixture\n")
            path.chmod(0o700 if rel.endswith(".sh") else 0o600)
        for component,name in m.adoption.NAMES.items():
            lines=["[Container]","Image="+self.images[component]]
            for key,(dest,rw) in m.adoption.MOUNTS[component].items():
                opts="Z,U,nocopy" if key=="workspace" else "rw" if rw else "ro"
                lines.append("Volume="+self.volumes[key]+":"+dest+":"+opts)
            if component!="inference":
                lines.append("Volume=%t/ai-contained-m2-ipc:/ipc:"+("rw,z" if component=="execution" else "ro,z"))
            (self.config/"containers/systemd"/(name+".container")).write_text("\n".join(lines)+"\n")
        guard.install(self.config,sp.guard_preview(self.config))
        self.host=HostBoundary(self.root,self.config,self.volumes,self.images)
        stack=ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(c.storage,"stopped",side_effect=self.host.stopped))
        stack.enter_context(patch.object(policy,"verify",side_effect=self.host.verify_policy))
        stack.enter_context(patch.object(policy.stage,"assert_loaded",return_value=True))
        stack.enter_context(patch.object(c.runtime,"validate",side_effect=self.host.runtime))
        stack.enter_context(patch.object(c.install_checks,"hardware",return_value=({},[])))
        # Real archive capacity uses actual disk availability. The fixture
        # measures tiny payloads, but CI storage may have <1 GiB free.
        stack.enter_context(patch.object(vol.bp,"RESERVE",0))

    def review(self,identity,previous=None,volumes=None):
        volumes=self.volumes if volumes is None else volumes
        context={"schema":1,"manifest":pub.proposal(self.config,volumes,self.images,"nvidia"),
                 "legacy_images":self.images,"mode":"nvidia","namespace":self.host.namespace,
                 "approved_ids":[],"guard_baseline":{"kind":"existing"},
                 "artifact_evidence":"e"*64,"secret_names":sorted(m.adoption.SECRETS.values())}
        return c.make_plan(identity,previous,volumes,self.images,context),context

    def factory(self,root,plan,context):
        return c.Host(self.config,root,plan,context,self.host.query,self.host.podman,
                      self.host.system,lambda p:"e"*64,run=self.host.run)

    def migrate(self,plan,context):
        return c.migrate(self.registry,plan,context,"MIGRATE "+plan["plan_sha256"],
                         lambda:(plan,context),self.factory,lock=nullcontext)

    def rollback(self):
        review=c.rollback_plan(self.registry)
        return c.rollback(self.registry,review,"ROLLBACK "+review["plan_sha256"],
                          lambda _:True,self.factory,lock=nullcontext)

    def test_migrate_rollback_retry_preserves_divergent_data(self):
        p,ctx=self.review("a"*32)
        first=self.migrate(p,ctx)
        self.assertEqual(first["outcome"],"activated")
        self.assertEqual(self.host.running,"new")
        original=self.host.data(self.volumes["ui"])/"payload"
        original.write_text("new-role-write")
        result=self.rollback()
        self.assertEqual(result["outcome"],"rolled-back")
        restored=result["live_volumes"]
        recovered=self.host.data(restored["ui"])/"payload"
        self.assertEqual(recovered.read_text(),"baseline-ui")
        self.assertEqual(original.read_text(),"new-role-write")
        recovered.write_text("current-legacy-write")
        second,ctx2=self.review("b"*32,r.reference(p),restored)
        self.assertEqual(self.migrate(second,ctx2)["outcome"],"activated")
        self.assertEqual(self.host.mapping("new"),restored)
        self.assertEqual(recovered.read_text(),"current-legacy-write")
        self.assertEqual(original.read_text(),"new-role-write")
        for key,name in storage.reserve_names(second).items():
            expected="current-legacy-write" if key=="ui" else "baseline-"+key
            self.assertEqual((self.host.data(name)/"payload").read_text(),expected)
        self.assertTrue((self.registry.directory(r.reference(p))/"terminal.json").is_file())

    def test_interrupted_rollback_after_write_permission_preserves_writes(self):
        p,ctx=self.review("a"*32)
        self.migrate(p,ctx)
        self.host.fail_start=True
        with self.assertRaises(c.Error):
            self.rollback()
        self.assertIsNone(self.host.running)
        self.assertIsNone(guard.verify(self.config))
        root=self.registry.directory(r.reference(p))
        self.assertTrue((root/c.WRITE_INTENT).is_file())
        target=self.host.data(storage.reserve_names(p)["ui"])/"payload"
        self.assertEqual(target.read_text(),"legacy-after-permit")
        result=self.rollback()
        self.assertEqual(result["outcome"],"rolled-back")
        self.assertEqual(target.read_text(),"legacy-after-permit")
        self.assertTrue(list(root.glob("rollback-checkpoint-*.json")))

    def test_foreign_configuration_never_reloaded_during_containment(self):
        p,ctx=self.review("a"*32)
        self.migrate(p,ctx)
        root=self.registry.directory(r.reference(p))
        h=self.factory(root,p,ctx)
        rel="containers/systemd/ai-contained-inference.container"
        (self.config/rel).write_text("foreign\n")
        before=len(self.host.calls)
        with self.assertRaises(c.Error):
            h.containment()
        self.assertEqual(len(self.host.calls),before)
        self.assertIsNone(guard.verify(self.config))
