# SPDX-License-Identifier: GPL-3.0-only
"""Private per-attempt registry and recovery protocol.

All mutations require the caller's lifecycle lock and explicit plan approval.
No automatic discovery of orphaned transactions, deletion, host commands or
deployment authority. HEAD selects the latest attempt, including a terminal
attempt; it is never reset to an earlier one.
"""
import json
import os
from pathlib import Path
import re
import tempfile
from lifecycle import migration_config as cfg, migration_transaction as tx
from lifecycle import migration_mapping as mapping

Error = cfg.Error
ID = re.compile(r"[0-9a-f]{32}")
DIGEST = re.compile(r"[0-9a-f]{64}")
ROLLBACK_STEPS = ("fence_and_stop", "verify_recovery_data", "restore_prior_configuration",
                  "verify_effective_policy", "permit_prior", "start_prior", "validate_prior")


def seal(body):
    result = dict(body)
    result["plan_sha256"] = tx.digest_record(result)
    return result


def valid_digest(value):
    return isinstance(value,str) and DIGEST.fullmatch(value) is not None


def valid_ref(ref):
    if (not isinstance(ref,dict) or set(ref)!={"id","plan_sha256"}
            or not isinstance(ref["id"],str) or not ID.fullmatch(ref["id"])
            or not valid_digest(ref["plan_sha256"])):
        raise Error("Invalid transaction reference")
    return ref


def plan(identity, predecessor, volumes, images, sources):
    if not isinstance(identity,str) or not ID.fullmatch(identity):
        raise Error("Invalid transaction identity")
    if predecessor is not None:
        valid_ref(predecessor)
        if predecessor["id"] == identity:
            raise Error("Transaction cannot precede itself")
    if not isinstance(images,dict) or set(images)!={"inference","webui","execution"} or not all(valid_digest(v) for v in images.values()):
        raise Error("Incomplete immutable image identity")
    if not isinstance(sources,dict) or not sources or not all(isinstance(k,str) and valid_digest(v) for k,v in sources.items()):
        raise Error("Missing reviewed source identities")
    return seal({"schema":1,"operation":"migrate-supported-layout","id":identity,
                 "predecessor":predecessor,"source_volumes":mapping.checked(volumes),
                 "candidate_images":dict(images),"source_hashes":dict(sources),
                 "activation_authorized":False})


def validate_plan(value):
    if not isinstance(value,dict):
        raise Error("Invalid migration plan")
    required={"schema","operation","id","predecessor","source_volumes","candidate_images",
              "source_hashes","activation_authorized","plan_sha256"}
    if set(value)!=required:
        raise Error("Invalid migration plan fields")
    if plan(value["id"],value["predecessor"],value["source_volumes"],
            value["candidate_images"],value["source_hashes"])!=value:
        raise Error("Migration plan digest or policy mismatch")
    return value


def reference(value):
    return valid_ref({"id":value["id"],"plan_sha256":value["plan_sha256"]})


def read(path):
    raw,mode=cfg.read_file(path,private=True)
    if mode!=0o600:
        raise Error("Unsafe transaction record mode")
    try:
        return json.loads(raw)
    except (ValueError,UnicodeError) as exc:
        raise Error("Malformed transaction record") from exc


def write(path,value):
    cfg.write_exclusive(path,json.dumps(value,sort_keys=True).encode())


def replace(path,old,new):
    # Caller holds lifecycle lock. Compare immediately before atomic publish.
    if read(path)!=old:
        raise Error("Transaction record changed")
    fd,name=tempfile.mkstemp(prefix=".registry-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump(new,stream,sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        if read(path)!=old:
            raise Error("Transaction record changed during publication")
        os.replace(name,path)
        cfg.sync_dir(path.parent)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def recovery_data(state):
    """Pending unfence itself implies possible writes, not only completed start."""
    tx.validate_state(state,state["plan_sha256"])
    if len(state["completed"]) > tx.DATA_RISK or state["pending"] == "unfence_new":
        return "verified-reserve"
    return "verified-originals"


def rollback_mapping(value,state):
    if recovery_data(state)=="verified-originals":
        return dict(value["source_volumes"])
    return dict(value["source_volumes"], **{
        k:"ai-contained-m3-restore-"+value["plan_sha256"][:24]+"-"+k
        for k in mapping.WRITABLE})


class Registry:
    def __init__(self,root):
        self.root=Path(root)

    def initialize(self):
        cfg.safe_dir(self.root.parent,private=True)
        self.root.mkdir(mode=0o700)
        cfg.sync_dir(self.root.parent)
        (self.root/"attempts").mkdir(mode=0o700)
        cfg.sync_dir(self.root)

    def directory(self,ref):
        return cfg.safe_dir(self.root/"attempts"/valid_ref(ref)["id"],private=True)

    def load(self,ref):
        directory=self.directory(ref)
        value=validate_plan(read(directory/"plan.json"))
        if reference(value)!=ref:
            raise Error("Registry reference mismatch")
        if "host_context" in value["source_hashes"]:
            context=read(directory/"host-context.json")
            if cfg.core_build.canonical(context)!=value["source_hashes"]["host_context"]:
                raise Error("Host context identity differs from approved plan")
        journal=tx.Journal(directory,ref["plan_sha256"])
        return value,journal.read()

    def receipt(self,ref,outcome):
        directory=self.directory(ref)
        path=directory/("activation.json" if outcome=="activated" else "terminal.json")
        if not os.path.lexists(path):
            return None
        value=read(path)
        p,state=self.load(ref)
        if (not isinstance(value,dict) or set(value)!={"schema","transaction","outcome","journal","live_volumes","runtime_sha256","plan_sha256"}
                or value["schema"]!=1 or value["transaction"]!=ref
                or value["outcome"]!=outcome
                or value["journal"]!=state or not valid_digest(value["runtime_sha256"])
                or tx.digest_record(value)!=value["plan_sha256"]):
            raise Error("Transaction outcome receipt mismatch")
        live=mapping.checked(value["live_volumes"])
        if outcome=="activated":
            if (state["pending"] is not None or state["completed"]!=list(tx.STEPS)
                    or live!=p["source_volumes"]):
                raise Error("Activation receipt without completed journal and mapping")
        else:
            rb=RollbackJournal(directory,ref,state).read()
            if (rb["completed"]!=list(ROLLBACK_STEPS) or rb["pending"] is not None
                    or live!=rollback_mapping(p,state)):
                raise Error("Rollback receipt without completed journal and mapping")
        return value

    def terminal(self,ref):
        return self.receipt(ref,"rolled-back")

    def inspect(self):
        cfg.safe_dir(self.root,private=True)
        attempts=cfg.safe_dir(self.root/"attempts",private=True)
        entries={p.name for p in self.root.iterdir()}
        if entries not in ({"attempts"},{"attempts","HEAD.json"}):
            raise Error("Unknown registry publication state; inspect without mutation")
        ids={p.name for p in attempts.iterdir()}
        if any(not ID.fullmatch(i) for i in ids):
            raise Error("Unexpected attempt directory")
        if not os.path.lexists(self.root/"HEAD.json"):
            if ids:
                raise Error("Unpublished attempt exists; do not create another")
            return None
        ref=valid_ref(read(self.root/"HEAD.json"))
        current=ref
        seen=set()
        while current is not None:
            if current["id"] in seen:
                raise Error("Cyclic attempt lineage")
            seen.add(current["id"])
            p,_=self.load(current)
            self.receipt(current,"activated")
            term=self.terminal(current)
            if current!=ref and (term is None or term["outcome"]!="rolled-back"):
                raise Error("Previous attempt not safely rolled back")
            current=p["predecessor"]
        if seen!=ids:
            raise Error("Unpublished or foreign attempt exists; do not replay")
        p,state=self.load(ref)
        return {"reference":ref,"plan":p,"journal":state,"terminal":self.terminal(ref),
                "activation":self.receipt(ref,"activated"),"recovery_data":recovery_data(state)}

    def begin(self,reviewed,answer,live_volumes,*,host_context=None):
        reviewed=validate_plan(reviewed)
        if answer!="MIGRATE "+reviewed["plan_sha256"] or mapping.checked(live_volumes)!=reviewed["source_volumes"]:
            raise Error("Migration not approved or live mapping changed")
        expected=reviewed["source_hashes"].get("host_context")
        if (expected is None and host_context is not None or
                expected is not None and (host_context is None or cfg.core_build.canonical(host_context)!=expected)):
            raise Error("Approved host context missing or changed")
        prior=self.inspect()
        if prior is None:
            if reviewed["predecessor"] is not None:
                raise Error("Unexpected predecessor")
        else:
            term=prior["terminal"]
            if (term is None or term["outcome"]!="rolled-back"
                    or reviewed["predecessor"]!=prior["reference"]
                    or reviewed["source_volumes"]!=term["live_volumes"]):
                raise Error("Retry requires verified rollback and its current live mapping")
        ref=reference(reviewed)
        directory=self.root/"attempts"/ref["id"]
        directory.mkdir(mode=0o700)
        cfg.sync_dir(directory.parent)
        write(directory/"plan.json",reviewed)
        if host_context is not None:
            write(directory/"host-context.json",host_context)
        tx.Journal(directory,ref["plan_sha256"]).initialize()
        # No host operation until publication and re-read complete. Interrupted
        # publication leaves an orphan that blocks new transactions.
        if prior is None:
            write(self.root/"HEAD.json",ref)
        else:
            replace(self.root/"HEAD.json",prior["reference"],ref)
        if self.inspect()["reference"]!=ref:
            raise Error("Attempt publication verification failed")
        return directory

    def finish(self,ref,outcome,live_volumes,runtime):
        view=self.inspect()
        if view is None or view["reference"]!=ref or view["terminal"] is not None:
            raise Error("Attempt is not current and unfinished")
        p,state=self.load(ref)
        live=mapping.checked(live_volumes)
        if not isinstance(runtime,dict) or runtime.get("passed") is not True:
            raise Error("Runtime validation required before terminal publication")
        if outcome=="activated":
            if (state["pending"] is not None or state["completed"]!=list(tx.STEPS)
                    or live!=p["source_volumes"] or view["activation"] is not None
                    or os.path.lexists(self.directory(ref)/"rollback-journal.json")):
                raise Error("Activation not completed or rollback already begun")
        elif outcome=="rolled-back":
            rb=RollbackJournal(self.directory(ref),ref,state).read()
            if rb["completed"]!=list(ROLLBACK_STEPS) or rb["pending"] is not None:
                raise Error("Rollback not completed")
            expected=rollback_mapping(p,state)
            if live!=expected:
                raise Error("Rollback terminal mapping differs from selected recovery data")
        else:
            raise Error("Unknown terminal outcome")
        value=seal({"schema":1,"transaction":ref,"outcome":outcome,"journal":state,
                    "live_volumes":live,"runtime_sha256":cfg.core_build.canonical(runtime)})
        write(self.directory(ref)/("activation.json" if outcome=="activated" else "terminal.json"),value)
        return self.receipt(ref,outcome)


class RollbackJournal:
    """Separate rollback intent; preserve the forward journal unchanged.

    For interrupted rollback steps the adapter must classify actual state
    as exact before or exact after. Unknown/partial state blocks recovery.
    Only exact before may be invoked again; exact after is verified without
    replay. Host-specific adapters must implement these classifications.
    """
    def __init__(self,root,ref,forward):
        self.root=Path(root)
        self.ref=valid_ref(ref)
        self.forward=tx.validate_state(forward,ref["plan_sha256"])
        self.path=self.root/"rollback-journal.json"

    def initialize(self):
        write(self.path,{"schema":1,"transaction":self.ref,"forward":self.forward,
                         "recovery_data":recovery_data(self.forward),"completed":[],"pending":None})
        return self.read()

    def read(self):
        s=read(self.path)
        if (not isinstance(s,dict) or set(s)!={"schema","transaction","forward","recovery_data","completed","pending"}
                or s["schema"]!=1 or s["transaction"]!=self.ref or s["forward"]!=self.forward
                or s["recovery_data"]!=recovery_data(self.forward)
                or not isinstance(s["completed"],list)
                or s["completed"]!=list(ROLLBACK_STEPS[:len(s["completed"])])
                or (s["pending"] is not None and (len(s["completed"])>=len(ROLLBACK_STEPS)
                    or s["pending"]!=ROLLBACK_STEPS[len(s["completed"])]))):
            raise Error("Invalid rollback journal")
        return s

    def advance(self,step,observe,operation):
        state=self.read()
        count=len(state["completed"])
        if count>=len(ROLLBACK_STEPS) or step!=ROLLBACK_STEPS[count] or state["pending"] not in (None,step):
            raise Error("Unexpected rollback step")
        observed=observe()
        if observed not in ("before","after"):
            raise Error("Unknown or partial rollback state; both roles must stay fenced")
        if state["pending"] is None:
            if observed!="before":
                raise Error("Unrecorded rollback mutation")
            pending=dict(state,pending=step)
            replace(self.path,state,pending)
            state=pending
        if observe()!=observed:
            raise Error("Rollback observation changed")
        if observed=="before":
            operation()
        if observe()!="after" or self.read()!=state:
            raise Error("Rollback step postcondition not verified")
        complete=dict(state,completed=state["completed"]+[step],pending=None)
        replace(self.path,state,complete)
        return self.read()
