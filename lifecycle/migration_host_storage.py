# SPDX-License-Identifier: GPL-3.0-only
"""Storage adapter for a reviewed generalized transaction.

No CLI or startup authority. Requires caller lock, durable intent and
verified persistent fences. All archive paths are derived from the approved
transaction and exact mapped volume names, never caller-supplied host paths.
"""
import json
from pathlib import Path
from lifecycle import migration_diagnostics as diagnostic
from lifecycle import migration_config as cfg, migration_mapping as mapping
from lifecycle import migration_registry as registry, migration_volume_backup as vol
from lifecycle import migration_quiescence as quiet, migration_rollback as old_rollback
from lifecycle import migration_guard as guard, migration_commands

Error = cfg.Error


def reserve_names(plan):
    return {key:"ai-contained-m3-restore-"+plan["plan_sha256"][:24]+"-"+key
            for key in vol.KEYS}


def protected_names(podman, plan):
    """Include prior retained project restore data, not only this attempt."""
    existing = quiet.names(podman("volume", "ls", "--format", "{{.Name}}"))
    result = set(quiet.VOLUMES) | set(plan["source_volumes"].values()) | set(reserve_names(plan).values())
    for name in existing:
        for key in mapping.WRITABLE:
            if any(name.startswith(prefix) and name.endswith("-"+key)
                   and mapping.TOKEN.fullmatch(name[len(prefix):-(len(key)+1)])
                   for prefix in mapping.PREFIXES):
                result.add(name)
    return result


def stopped(config, query, podman, plan, approved_ids, *, allow_inactive_network=False):
    if guard.verify(config) is not None:
        raise Error("Both roles must remain fenced")
    report = quiet.check(query,podman,allow_stopped=approved_ids)
    if not report["quiescent"]:
        blockers = report["quiescence_blockers"]
        # The existing bridge can be inactive after reboot. It is not a
        # data writer. Permit only this exact exception in routine
        # maintenance; the migration workflow retains its strict default.
        if not (allow_inactive_network
                and blockers == ["Retained network not active"]
                and report["unit_states"][quiet.tx.KEEP] == {"load": "loaded", "active": "inactive"}
                and podman("network", "inspect", "--format", "{{.Name}}",
                           "ai-contained-m1-net") == "ai-contained-m1-net"):
            raise Error("Deployment is not quiescent: " + "; ".join(blockers))
    old_rollback.no_target_consumers(podman,protected_names(podman,plan),approved_ids)
    if guard.verify(config) is not None:
        raise Error("Fence changed during dynamic consumer check")
    return True


class Commands:
    """Strict archive worker and volume mutation boundary.

    Query callback is trusted observation transport. No generic mutation
    forwarding, no arbitrary worker code or archive paths.
    """
    def __init__(self,root,plan,query,check,*,run=migration_commands.invoke):
        self.root=cfg.safe_dir(Path(root),private=True)
        self.plan=registry.validate_plan(plan)
        self.query=query
        self.check=check
        self.run=run
        self.targets=reserve_names(plan)
        if set(self.targets.values()) & set(plan["source_volumes"].values()):
            raise Error("Reserve overlaps original mapping")

    def stable(self):
        if self.check() is not True:
            raise Error("Storage mutation requires verified stopped state")

    def target_path(self,key):
        name=self.targets[key]
        if self.query("volume","inspect","--format",
                      '{{index .Labels "'+vol.LABEL+'"}}',name)!=self.plan["plan_sha256"]:
            raise Error("Reserve ownership changed")
        return vol.path_for(self.query,name)[0]

    def __call__(self,*args):
        if args[:2]==("volume","create"):
            if (len(args)!=5 or args[2:4]!=("--label",vol.LABEL+"="+self.plan["plan_sha256"])
                    or args[4] not in self.targets.values()):
                raise Error("Unreviewed reserve creation")
            self.stable()
            if args[4] in quiet.names(self.query("volume","ls","--format","{{.Name}}")):
                raise Error("Reserve volume already exists")
            return self.run(("podman","--remote=false",*args),self.root,120)
        if args[:5]==("unshare","python3","-B","-c",vol.WORKER):
            if len(args)!=10 or args[5]!=str(vol.ROOT) or args[6] not in ("create","inventory","verify","restore"):
                raise Error("Unreviewed archive worker invocation")
            action,path,archive,receipt=args[6:]
            key=Path(archive).stem
            if key not in vol.KEYS or Path(archive)!=self.root/"archives"/(key+".tar"):
                raise Error("Unreviewed archive path")
            self.stable()
            cfg.safe_dir(self.root/"archives",private=True)
            try:
                supplied=json.loads(receipt)
            except ValueError as exc:
                raise Error("Malformed archive receipt") from exc
            if action in ("create","inventory"):
                if supplied is not None or Path(path)!=vol.path_for(self.query,self.plan["source_volumes"][key])[0]:
                    raise Error("Archive creation source differs from reviewed mapping")
                if action=="create" and Path(archive).exists():
                    raise Error("Archive already exists")
            else:
                if supplied!=registry.read(self.root/"archives"/(key+".json")):
                    raise Error("Archive receipt differs from retained record")
                # A verification of the reserve must not even open the
                # original data after new-role writes. Restore only reserve.
                if action=="restore":
                    if Path(path)!=self.target_path(key):
                        raise Error("Restore target differs from reviewed reserve")
                else:
                    store=Path(self.query("info","--format","{{.Store.VolumePath}}"))
                    candidate=store/self.targets[key]/"_data"
                    if Path(path)==candidate:
                        if Path(path)!=self.target_path(key):
                            raise Error("Verification target differs from reviewed reserve")
                    elif Path(path)!=vol.path_for(self.query,self.plan["source_volumes"][key])[0]:
                        raise Error("Verification target differs from reviewed mapping")
            self.stable()
            try:
                return self.run(("podman","--remote=false",*args),self.root,1800)
            except Exception as error:
                diagnostic.note(error,"Archive operation: "+action+"; volume role: "+key)
                raise
        if (args[:2] in (("container","inspect"),("volume","inspect"),("volume","ls"),
                         ("network","inspect"),("unshare","cat"),("unshare","/usr/bin/du"))
                or args[:1] in (("info",),("ps",))
                or (len(args)==6 and args[:4]==("unshare","python3","-B","-c")
                    and args[4] in (vol.storage.PATH_PROBE,quiet.RESOLVE))):
            return self.query(*args)
        raise Error("Unreviewed storage command")


class Storage:
    def __init__(self,root,plan,query,check,namespace,*,run=migration_commands.invoke):
        self.root=cfg.safe_dir(Path(root),private=True)
        self.plan=registry.validate_plan(plan)
        self.query=query
        self.namespace=namespace
        if plan["source_hashes"].get("namespace")!=namespace:
            raise Error("Namespace identity not bound to migration plan")
        def stable():
            if check() is not True or vol.namespace_digest(query)!=namespace:
                raise Error("Stopped storage or namespace changed")
            return True
        self.check=stable
        self.commands=Commands(self.root,plan,query,stable,run=run)
        self.backups=mapping.MappedBackups(self.root,self.commands,stable,namespace,
                                           plan["plan_sha256"],volumes=plan["source_volumes"])

    def create_archives(self):
        self.backups.create()
        return self.backups.verify()

    def create_reserve(self):
        self.backups.restore_disposable()
        return self.backups.verify_restored()

    def load_receipts(self):
        self.check()
        cfg.safe_dir(self.root/"archives",private=True)
        expected={k+s for k in vol.KEYS for s in (".tar",".json")}
        if {p.name for p in (self.root/"archives").iterdir()}!=expected:
            raise Error("Incomplete or unexpected archive inventory")
        receipts={k:registry.read(self.root/"archives"/(k+".json")) for k in vol.KEYS}
        restored=registry.read(self.root/"restore-receipt.json")
        body=dict(restored)
        digest=body.pop("receipt_sha256",None)
        expected_record={"schema":1,"transaction_sha256":self.plan["plan_sha256"],
                         "restored":{k:{"volume":reserve_names(self.plan)[k],
                         "inventory_sha256":receipts[k]["inventory_sha256"]} for k in vol.KEYS}}
        if body!=expected_record or digest!=cfg.core_build.canonical(body):
            raise Error("Reserve receipt identity mismatch")
        for key in vol.KEYS:
            if registry.read(self.root/("restore-"+key+".json"))!=body["restored"][key]:
                raise Error("Per-volume restore receipt changed")
        return receipts,restored

    def verify_before_unfence(self):
        """Reopen persisted archive/restore evidence after a process restart."""
        receipts,restored=self.load_receipts()
        self.backups.receipts=receipts
        self.backups.restored_receipt=restored
        return self.backups.verify_restored()

    def verify_reserve_only(self):
        """After write risk: check archives and reserve, never old contents.

        Reserve is usable only before it has received legacy write
        authorization. Caller enforces that condition via rollback journal.
        """
        receipts,restored=self.load_receipts()
        for key in vol.KEYS:
            self.check()
            path=self.commands.target_path(key)
            result=vol.worker(self.commands,"verify",path,self.root/"archives"/(key+".tar"),receipts[key])
            if result!={"inventory_sha256":receipts[key]["inventory_sha256"]}:
                raise Error("Reserve inventory changed: "+key)
        if self.load_receipts()!=(receipts,restored):
            raise Error("Reserve evidence changed during verification")
        return self.check()
