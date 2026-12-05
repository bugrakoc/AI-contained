# SPDX-License-Identifier: GPL-3.0-only
"""Retire unbuilt managed bundles without rewriting acquisition evidence.

No historical adoption, failed-image deletion, or interrupted publication
resumption. Retired acquisition receipts form a bounded deterministic chain:
a subsequent CLI review produces a fresh plan and therefore a new slot.
"""
import os
import shutil
import time

from lifecycle import cache_ownership as own, core_build, execution_build as old

Error = core_build.BuildError
INTENT = "archive-retirement-intent.json"
DONE = "archive-retirement.json"
MAX_GENERATIONS = 32
MAX_AGE = 7 * 86400
MAX_BYTES = 2 * 1024**3


def seal(body):
    return dict(body, record_sha256=core_build.canonical(body))


def related(root, slot, kind, *, receipt_only=False):
    rows, blockers = own.records(root, slot=slot.name, receipt_only=receipt_only)
    if any(not b.startswith("Unresolved owned operation: ") for b in blockers):
        raise Error("Invalid ownership records; archive retirement refused")
    owners = [r for r in rows if r["slot"] == slot.name and r["kind"] == kind+"-acquire"
              and r["phase"] == "published"
              and (receipt_only or r["observation"] == "identity-matches")]
    if len(owners) != 1 or (not receipt_only and own.identity(slot) != owners[0]["stage_identity"]):
        raise Error("Unique acquisition ownership not established")
    builds = [r for r in rows if r["slot"] == slot.name and r["kind"].endswith("-build")]
    if any(r["kind"] != kind+"-build" or r["phase"] == "published"
           or r.get("stage_cleanup") != "done" for r in builds):
        raise Error("Prior build resources or completed build remain")
    return owners[0], sorted(builds, key=lambda r:r["id"])


def verify_retired(slot, acquisition):
    from lifecycle import cache_inventory as inv
    if {p.name for p in slot.iterdir()} != {"acquisition.json", INTENT, DONE}:
        raise Error("Unexpected retired archive layout")
    intent = inv.record(slot / INTENT)
    done = inv.record(slot / DONE)
    fields = {"schema","slot","acquisition_sha256","owner_id","owner_sha256",
              "build_records","bundle_identity","entries","tree_sha256",
              "reason","record_sha256"}
    if (set(intent) != fields or type(intent["schema"]) is not int or intent["schema"] != 1
            or intent != seal({k:v for k,v in intent.items() if k!="record_sha256"})
            or intent["slot"] != slot.name
            or intent["acquisition_sha256"] != core_build.canonical(acquisition)
            or intent["reason"] not in ("explicit-discard","expired","failed-cache-limit","no-cache")
            or not own.HASH.fullmatch(intent["tree_sha256"])
            or type(intent["entries"]) is not int or not 1 <= intent["entries"] <= 4096
            or not isinstance(intent["bundle_identity"],list) or len(intent["bundle_identity"]) != 2
            or any(type(x) is not int or x < 0 for x in intent["bundle_identity"])
            or done != seal({"schema":1,"intent_sha256":intent["record_sha256"],"state":"retired"})):
        raise Error("Retirement evidence differs")
    owner, builds = related(slot.parent,slot,acquisition["plan"]["review"]["request"]["ecosystem"],
                            receipt_only=True)
    if (intent["owner_id"] != owner["id"] or intent["owner_sha256"] != owner["record_sha256"]
            or intent["build_records"] != [r["record_sha256"] for r in builds]):
        raise Error("Retired archive ownership differs")
    return done


def current_plan(root, base):
    from lifecycle import cache_inventory as inv, package_operations as ops
    plan = base
    for _ in range(MAX_GENERATIONS):
        slot = ops.slot_path(root,plan)
        if not os.path.lexists(slot):
            return plan
        ops.private_root(root)
        old.private(slot)
        if not os.path.lexists(slot / DONE):
            return plan
        summary = inv.acquisition(slot)
        if summary["bundle_integrity"] != "retired-verified-receipt":
            raise Error("Invalid retired acquisition")
        receipt = inv.record(slot / "acquisition.json")
        if receipt["plan"] != plan:
            raise Error("Retired plan differs")
        predecessor = verify_retired(slot,receipt)["record_sha256"]
        plan = ops.seal(dict({k:v for k,v in base.items() if k!="plan_sha256"},
                             archive_predecessor=predecessor))
    raise Error("Acquisition generation limit reached; preserve evidence")


def candidates(root, exists, *, clock=time.time, only_slot=None):
    """Verified unbuilt managed slots, never unknown or live build resources."""
    from lifecycle import cache_inventory as inv
    rows, _ = own.records(root, slot=only_slot)
    result = []
    for row in rows:
        if (row["phase"] != "published" or not row["kind"].endswith("-acquire")
                or only_slot is not None and row["slot"] != only_slot):
            continue
        slot = root / row["slot"]
        try:
            old.private(slot)
            rec = inv.record(slot/"acquisition.json")
            if rec["plan"].get("archive_lifecycle") != "managed-v1":
                continue
            if any(os.path.lexists(slot / name) for name in ("build.json",INTENT,DONE)):
                continue
            summary = inv.acquisition(slot)
            owner, builds = related(root,slot,summary["kind"])
            if row["id"] != owner["id"] or any(exists("image",r["candidate"]) for r in builds):
                continue
            stamp = (slot/"acquisition.json").lstat().st_mtime_ns
            age = clock() - stamp/1e9
            if age < 0:
                continue
            # Failed-build recency uses its last durable journal write.
            latest = max(((root/own.DIRECTORY/(r["id"]+".json")).lstat().st_mtime_ns
                          for r in builds), default=0)
            result.append({"owner":owner,"builds":builds,"rec":rec,
                           "age":age,"archive_bytes":summary["archive_bytes"],
                           "latest":latest})
        except (OSError,Error,ValueError,TypeError,KeyError,RuntimeError):
            # Explicit discard is checked against the candidate set;
            # unsafe resources never become deletion targets.
            continue
    return result


def reasons(items, discard=()):
    failed = sorted((v for v in items if v["builds"]),
                    key=lambda v:(v["latest"],v["owner"]["slot"]),reverse=True)
    retained = None
    result = {}
    for v in items:
        slot = v["owner"]["slot"]
        if slot in discard:
            result[slot] = "explicit-discard"
        elif v["builds"] and v["rec"]["plan"].get("archive_reuse") is False:
            result[slot] = "no-cache"
        elif v["age"] > MAX_AGE or v["archive_bytes"] > MAX_BYTES:
            result[slot] = "expired"
    for v in failed:
        slot = v["owner"]["slot"]
        if slot in result:
            continue
        if retained is None:
            retained = slot
        else:
            result[slot] = "failed-cache-limit"
    return result


def action(root, item, reason, query, allow_stopped):
    from lifecycle import cache_cleanup as clean
    owner = item["owner"]
    bundle = root / owner["slot"] / "bundle"
    info = bundle.lstat()
    identity = [info.st_dev,info.st_ino]
    observed = clean.consumers(bundle,query,allow_stopped=allow_stopped)
    if observed["blocking_consumers"]:
        return None, "Container bind consumer overlaps unbuilt archive"
    intent = seal({"schema":1,"slot":owner["slot"],
                   "acquisition_sha256":core_build.canonical(item["rec"]),
                   "owner_id":owner["id"],"owner_sha256":owner["record_sha256"],
                   "build_records":[r["record_sha256"] for r in item["builds"]],
                   "bundle_identity":identity,**clean.tree(bundle,identity),"reason":reason})
    return {"action":"retire-archive-bundle","intent":intent,
            "archive_bytes":item["archive_bytes"],
            "approved_stopped_consumers":observed["approved_stopped_consumers"]},None


def apply(root, expected, query, exists, allow_stopped, discard):
    from lifecycle import cache_cleanup as clean, cache_inventory as inv, migration_quiescence as quiet
    intent = expected["intent"]
    items = candidates(root,exists)
    matches = [v for v in items if v["owner"]["slot"] == intent["slot"]]
    # Other retirements within this reviewed plan may already have completed.
    # Explicit discard remains bound; a failed-cache-limit victim can only
    # be removed if the policy still selects it.
    if len(matches)!=1 or reasons(items,discard).get(intent["slot"])!=intent["reason"]:
        raise Error("Archive retirement eligibility changed")
    current,_ = action(root,matches[0],intent["reason"],query,allow_stopped)
    if current != expected:
        raise Error("Archive retirement plan changed")
    slot = root / intent["slot"]
    bundle = slot/"bundle"
    old.write_json(slot/INTENT,intent)
    own.fsync_dir(slot)
    observed = clean.consumers(bundle,query,allow_stopped=allow_stopped)
    if (observed["blocking_consumers"]
            or observed["approved_stopped_consumers"] != expected["approved_stopped_consumers"]
            or clean.tree(bundle,intent["bundle_identity"]) !=
               {k:intent[k] for k in ("entries","tree_sha256")}
            or core_build.canonical(inv.record(slot/"acquisition.json")) != intent["acquisition_sha256"]
            or os.path.lexists(slot/"build.json")
            or any(exists("image",r["candidate"]) for r in matches[0]["builds"])):
        raise Error("Archive retirement changed after intent")
    for item in expected["approved_stopped_consumers"]:
        if quiet.stopped_state(query,item["container_id"]) != item["state"]:
            raise Error("Stopped consumer changed before retirement")
    shutil.rmtree(bundle)
    own.fsync_dir(slot)
    if os.path.lexists(bundle):
        raise Error("Retirement removal not verified")
    old.write_json(slot/DONE,seal({"schema":1,"intent_sha256":intent["record_sha256"],"state":"retired"}))
    own.fsync_dir(slot)
    inv.acquisition(slot)
