# SPDX-License-Identifier: GPL-3.0-only
"""Dispose successful managed archives, never receipts or historical slots.

All mutation requires the existing lifecycle lock and either the reviewed
build approval or a fresh cache-clean approval. A failed disposal keeps
its intent and is reported as incomplete; do not infer success or resume
a publication. Old unmarked plans remain protected.
"""
import os
import shutil
import time

from lifecycle import core_build, execution_build as old, cache_ownership as own

Error = core_build.BuildError
DEFAULT = {"keep": False, "max_age_days": 7, "max_archive_bytes": 2 * 1024**3}
MANAGED = "managed-v1"
INTENT = "archive-disposal-intent.json"
DONE = "archive-disposal.json"


def policy(keep=False, max_age_days=None, max_archive_bytes=None):
    result = dict(DEFAULT, keep=keep)
    if max_age_days is not None:
        result["max_age_days"] = max_age_days
    if max_archive_bytes is not None:
        result["max_archive_bytes"] = max_archive_bytes
    return validate_policy(result)


def validate_policy(value):
    if (not isinstance(value, dict) or set(value) != set(DEFAULT)
            or type(value["keep"]) is not bool
            or type(value["max_age_days"]) is not int
            or not 1 <= value["max_age_days"] <= 365
            or type(value["max_archive_bytes"]) is not int
            or not 1 <= value["max_archive_bytes"] <= DEFAULT["max_archive_bytes"]):
        raise Error("Invalid archive policy (age 1–365 days, size 1–2147483648 bytes)")
    return value


def policy_from_scope(scope):
    if not isinstance(scope, dict) or "archive_policy" not in scope:
        raise Error("Managed archive policy requires explicit build approval")
    return validate_policy(scope["archive_policy"])


def seal(body):
    return dict(body, record_sha256=core_build.canonical(body))


def verify_disposed(slot, acquisition):
    from lifecycle import cache_inventory as inv
    if {p.name for p in slot.iterdir()} != {"acquisition.json", "build.json", INTENT, DONE}:
        raise Error("Unexpected disposed archive layout")
    build = inv.record(slot / "build.json")
    intent = inv.record(slot / INTENT)
    done = inv.record(slot / DONE)
    fields = {"schema", "slot", "acquisition_sha256", "build_sha256",
              "acquisition_operation_id", "build_operation_id", "bundle_identity",
              "tree_sha256", "entries", "record_sha256"}
    if (set(intent) != fields or type(intent["schema"]) is not int or intent["schema"] != 1
            or intent != seal({k:v for k,v in intent.items() if k != "record_sha256"})
            or intent["slot"] != slot.name
            or intent["acquisition_sha256"] != core_build.canonical(acquisition)
            or intent["build_sha256"] != core_build.canonical(build)
            or not own.IDENTITY.fullmatch(intent["acquisition_operation_id"])
            or not own.IDENTITY.fullmatch(intent["build_operation_id"])
            or not own.HASH.fullmatch(intent["tree_sha256"])
            or type(intent["entries"]) is not int or not 1 <= intent["entries"] <= 4096
            or not isinstance(intent["bundle_identity"], list) or len(intent["bundle_identity"]) != 2
            or any(type(x) is not int or x < 0 for x in intent["bundle_identity"])
            or done != seal({"schema":1, "intent_sha256":intent["record_sha256"], "state":"disposed"})):
        raise Error("Archive disposal evidence differs")
    # Completed disposal is receipt verification, not a new deletion.
    owners, owner_blockers = own.records(slot.parent, operation_id=intent["acquisition_operation_id"],
                                         receipt_only=True)
    builds, build_blockers = own.records(slot.parent, operation_id=intent["build_operation_id"],
                                         receipt_only=True)
    if owner_blockers or build_blockers:
        raise Error("Invalid ownership evidence for disposed archive")
    if (len(owners) != 1 or len(builds) != 1
            or owners[0]["kind"] != acquisition["plan"]["review"]["request"]["ecosystem"]+"-acquire"
            or owners[0]["phase"] != "published" or owners[0]["slot"] != slot.name
            or builds[0]["kind"] != acquisition["plan"]["review"]["request"]["ecosystem"]+"-build"
            or builds[0]["phase"] != "published" or builds[0]["slot"] != slot.name
            or builds[0]["stage_cleanup"] != "done"
            or builds[0]["plan_sha256"] != build["plan"]["plan_sha256"]
            or builds[0]["image_id"] != build["output_image_id"]
            or builds[0]["candidate"] != build["plan"]["candidate"]):
        raise Error("Archive disposal ownership differs")


def action(root, row, query, allow_stopped=(), *, clock=time.time):
    from lifecycle import cache_inventory as inv, cache_cleanup as clean
    if (row["phase"] != "published" or not row["kind"].endswith("-build")
            or row.get("stage_cleanup") != "done"):
        return None, None
    slot = root / row["slot"]
    old.private(slot)
    acquisition = inv.record(slot / "acquisition.json")
    if acquisition["plan"].get("archive_lifecycle") != MANAGED:
        return None, None
    if os.path.lexists(slot / DONE):
        inv.acquisition(slot)
        return None, None
    if os.path.lexists(slot / INTENT):
        return None, "Interrupted archive disposal retained; no automatic resumption"
    summary = inv.acquisition(slot)
    if (summary["build_record"] != "verified" or summary["build_plan_sha256"] != row["plan_sha256"]
            or summary["image_id"] != row["image_id"] or summary["candidate"] != row["candidate"]):
        raise Error("Completed build evidence differs")
    build = inv.record(slot / "build.json")
    pol = validate_policy(build["archive_policy"])
    age = clock() - (slot / "acquisition.json").lstat().st_mtime
    if age < 0:
        return None, "Future-dated archive receipt retained"
    if (pol["keep"] and age <= pol["max_age_days"]*86400
            and summary["archive_bytes"] <= pol["max_archive_bytes"]):
        return None, None
    rows, blockers = own.records(root, slot=slot.name, candidate=row["candidate"],
                                 image_id=row["image_id"])
    if any(not b.startswith("Unresolved owned operation: ") for b in blockers):
        raise Error("Invalid ownership records")
    owners = [r for r in rows if r["slot"] == slot.name and r["kind"] == row["kind"].replace("-build","-acquire")
              and r["phase"] == "published" and r["observation"] == "identity-matches"]
    if len(owners) != 1 or own.identity(slot) != owners[0]["stage_identity"]:
        raise Error("Unique acquisition ownership not established")
    if any(r["slot"] == slot.name and r["id"] != row["id"] and r["kind"].endswith("-build")
           and r.get("stage_cleanup") != "done" for r in rows):
        return None, "Other build resources remain unresolved"
    bundle = slot / "bundle"
    info = bundle.lstat()
    identity = [info.st_dev, info.st_ino]
    observed = clean.consumers(bundle, query, allow_stopped=allow_stopped)
    if observed["blocking_consumers"]:
        return None, "Container bind consumer overlaps archive bundle"
    snapshot = clean.tree(bundle, identity)
    intent = seal({"schema":1, "slot":slot.name,
                   "acquisition_sha256":core_build.canonical(acquisition),
                   "build_sha256":core_build.canonical(build),
                   "acquisition_operation_id":owners[0]["id"], "build_operation_id":row["id"],
                   "bundle_identity":identity, **snapshot})
    return {"action":"remove-archive-bundle", "intent":intent,
            "archive_bytes":summary["archive_bytes"],
            "approved_stopped_consumers":observed["approved_stopped_consumers"]}, None


def apply(root, row, expected, query, allow_stopped=()):
    from lifecycle import cache_cleanup as clean, cache_inventory as inv, migration_quiescence as quiet
    current, _ = action(root, row, query, allow_stopped)
    if current != expected:
        raise Error("Archive disposal plan changed")
    intent = current["intent"]
    slot = root / row["slot"]
    bundle = slot / "bundle"
    old.write_json(slot / INTENT, intent)
    own.fsync_dir(slot)
    observed = clean.consumers(bundle, query, allow_stopped=allow_stopped)
    if (observed["blocking_consumers"]
            or observed["approved_stopped_consumers"] != current["approved_stopped_consumers"]
            or clean.tree(bundle, intent["bundle_identity"]) !=
                {k:intent[k] for k in ("entries","tree_sha256")}
            or core_build.canonical(inv.record(slot / "acquisition.json")) != intent["acquisition_sha256"]
            or core_build.canonical(inv.record(slot / "build.json")) != intent["build_sha256"]):
        raise Error("Archive disposal changed after intent")
    for item in current["approved_stopped_consumers"]:
        if quiet.stopped_state(query, item["container_id"]) != item["state"]:
            raise Error("Stopped consumer changed before archive disposal")
    shutil.rmtree(bundle)
    own.fsync_dir(slot)
    if os.path.lexists(bundle):
        raise Error("Archive bundle removal not verified")
    old.write_json(slot / DONE, seal({"schema":1,"intent_sha256":intent["record_sha256"],"state":"disposed"}))
    own.fsync_dir(slot)
    inv.acquisition(slot)
