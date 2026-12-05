# SPDX-License-Identifier: GPL-3.0-only
"""M3.5 read-only inventory of retained package/build evidence.

Old slots do not establish deletion ownership. Never traverse unknown
directories, mutate receipts, or infer cleanup authority from a name.
"""
import json
import os
import re
import stat

from lifecycle import core_build, execution_build as historical
from lifecycle import package_operations as python_ops, package_apt_operations as apt_ops
from lifecycle import package_review as review, adoption_preview, cache_ownership as ownership

Error = core_build.BuildError
MAX_ENTRIES = 1024
STAGE = re.compile(r"(?:stage-|apt-stage-|apt-resolve-)(?:[a-z0-9_]{8}|[0-9a-f]{32})")
HASH = review.HASH
POLICY = {"failed_bundle_max_count": 1, "max_age_days": 7,
          "max_archive_bytes": 2 * 1024**3, "log_max_count": 3,
          "log_max_age_days": 30, "log_max_bytes": 20 * 1024**2}


def checked_digest(value):
    if not isinstance(value, dict):
        raise Error("Invalid sealed record")
    digest = value.get("plan_sha256")
    if not isinstance(digest, str) or not HASH.fullmatch(digest):
        raise Error("Invalid record digest")
    body = {key: val for key, val in value.items() if key != "plan_sha256"}
    if core_build.canonical(body) != digest:
        raise Error("Record digest mismatch")
    return digest


def record(path):
    raw = historical.regular(path, 2 * 1024**2)
    try:
        value = json.loads(raw, object_pairs_hook=review.unique_object,
                           parse_constant=lambda _: review.fail("Invalid cache JSON constant"))
    except (ValueError, UnicodeError, RecursionError):
        raise Error("Invalid cache record") from None
    if not isinstance(value, dict):
        raise Error("Invalid cache record type")
    return value


def acquisition(slot):
    historical.private(slot)
    rec = record(slot / "acquisition.json")
    if set(rec) != {"schema", "plan", "bundle"} or type(rec["schema"]) is not int or rec["schema"] != 1:
        raise Error("Unexpected acquisition record")
    plan = rec["plan"]
    if checked_digest(plan) != slot.name:
        raise Error("Acquisition slot identity mismatch")
    rev = plan.get("review")
    checked_digest(rev)
    if (plan.get("activation_authorized") is not False
            or rev.get("activation_authorized") is not False
            or rev.get("operation") != "package-lock-review"):
        raise Error("Unexpected authorization record")
    req, rows = review.parse_review({"schema": 1, "request": rev.get("request"), "lock": rev.get("lock")})
    if req != rev["request"] or rows != rev["lock"]:
        raise Error("Noncanonical package lock")
    base, digest = adoption_preview.REVIEWED["execution"]
    expected_base = {"image_id": base, "plan_sha256": digest, "platform": "linux/amd64"}
    if "installation" in plan:
        from lifecycle import package_state
        if "transaction" in plan:
            raise Error("Ambiguous package installation binding")
        expected_base = package_state.portable_binding(plan["installation"])["base"]
    if rev.get("base") != expected_base:
        raise Error("Unknown reviewed base")
    kind = req["ecosystem"]
    if plan.get("operation") != {"python":"python-wheel-acquisition-v1","apt":"apt-acquisition-v1"}[kind]:
        raise Error("Unrecognized acquisition operation")
    backend = {"python": python_ops, "apt": apt_ops}[kind]
    managed = plan.get("archive_lifecycle") == "managed-v1"
    disposed = os.path.lexists(slot / "archive-disposal.json")
    pending = os.path.lexists(slot / "archive-disposal-intent.json")
    retired = os.path.lexists(slot / "archive-retirement.json")
    retiring = os.path.lexists(slot / "archive-retirement-intent.json")
    if retired or retiring:
        if not managed or not retired or not retiring or disposed or pending:
            raise Error("Unfinished or unowned archive retirement; retain evidence")
        from lifecycle import cache_eviction
        cache_eviction.verify_retired(slot, rec)
        expected = backend.build_plan_from_evidence(plan, rec["bundle"])
    elif disposed or pending:
        if not managed or not disposed or not pending:
            raise Error("Unfinished or unowned archive disposal; retain evidence")
        from lifecycle import cache_retention
        cache_retention.verify_disposed(slot, rec)
        expected = backend.build_plan_from_evidence(plan, rec["bundle"])
    else:
        expected = backend.build_plan(slot.parent, plan)
        if rec["bundle"] != expected["bundle"]:
            raise Error("Archive inventory mismatch")
    out = {"id": slot.name, "kind": kind, "archive_bytes": 0 if disposed or retired else expected["bundle"]["archive_bytes"],
           "archive_count": 0 if disposed or retired else len(expected["bundle"]["debs" if kind == "apt" else "wheels"]),
           "bundle_integrity": ("retired-verified-receipt" if retired else
                                "disposed-verified-receipt" if disposed else "verified"),
           "retention": "managed-v1" if managed else "protected-v1",
           "cleanup_eligible": False, "build_record": "absent"}
    if "installation" in plan:
        out["installation"] = plan["installation"]
    build_path = slot / "build.json"
    if os.path.lexists(build_path):
        build = record(build_path)
        fields = {"schema","kind","plan","output_image_id","runtime_validated",
                  "independent_attestation","activation_authorized"}
        if managed:
            from lifecycle import cache_retention
            fields.add("archive_policy")
            cache_retention.validate_policy(build.get("archive_policy"))
        if (set(build) != fields
                or type(build["schema"]) is not int or build["schema"] != 1
                or build["kind"] != "local-package-build-record"
                or build["plan"] != expected
                or not isinstance(build["output_image_id"], str)
                or not HASH.fullmatch(build["output_image_id"])
                or any(build[key] is not False for key in
                       ("runtime_validated","independent_attestation","activation_authorized"))):
            raise Error("Invalid retained build receipt")
        out.update(build_record="verified", image_id=build["output_image_id"],
                   candidate=expected["candidate"], build_plan_sha256=expected["plan_sha256"])
        if managed:
            out["archive_policy"] = build["archive_policy"]
    elif disposed:
        raise Error("Disposed archive has no completed build receipt")
    return out


def resolution(stage):
    historical.private(stage)
    if {p.name for p in stage.iterdir()} != {"bundle","resolution.json"}:
        raise Error("Unexpected resolution directory layout")
    bundle=stage/"bundle"
    historical.directory(bundle)
    if {p.name for p in bundle.iterdir()} != {"request.json","review.json"}:
        raise Error("Unexpected resolution bundle layout")
    rec=record(stage/"resolution.json")
    if set(rec)!={"schema","plan","review"} or type(rec["schema"]) is not int or rec["schema"]!=1:
        raise Error("Unexpected resolution receipt")
    plan=rec["plan"]
    checked_digest(plan)
    requested,rows=review.parse_review(rec["review"])
    if (plan.get("operation")!="apt-metadata-resolution-v1" or requested["ecosystem"]!="apt"
            or plan.get("request")!=requested or record(bundle/"request.json")!=requested
            or record(bundle/"review.json")!=rec["review"]
            or rec["review"]!={"schema":1,"request":requested,"lock":rows}
            or any(plan.get(key) is not False for key in
                   ("package_archives_authorized","build_authorized","activation_authorized"))):
        raise Error("Resolution receipt mismatch")
    return {"id":stage.name,"plan_sha256":plan["plan_sha256"],"resolved_packages":len(rows),
            "record_integrity":"verified","retention":"protected-v1","cleanup_eligible":False}


def inventory(root, legacy_root, *, receipt_only=False):
    result = {"schema":1, "read_only":True, "cleanup_authorized":False,
              "policy_provisional":POLICY.copy(), "verified_archive_bytes":0,
              "slots":[], "unknown_entries":0, "unverified_stages":[], "resolution_records":[],
              "legacy_build_evidence":"absent", "blockers":[], "operations":[],
              "scope":"Retained local records and present archive bytes; disposed/retired receipts are metadata evidence only, not image attestation or deletion authority"}
    if os.path.lexists(legacy_root):
        try:
            if legacy_root.resolve() != legacy_root:
                raise Error("Linked historical cache")
            historical.private(legacy_root)
            result["legacy_build_evidence"] = "protected"
        except (OSError, Error):
            result["legacy_build_evidence"] = "unsafe-protected"
            result["blockers"].append("Historical cache requires inspection")
    if not os.path.lexists(root):
        return result
    python_ops.private_root(root)
    try:
        result["operations"], blockers = ownership.records(root, receipt_only=receipt_only)
        result["blockers"].extend(blockers)
    except (OSError, Error, ValueError, TypeError):
        result["blockers"].append("Unsafe operation journal; retained")
    owned_stages = {row["stage"]: row for row in result["operations"]}
    # Bound both enumeration and archive hashing; unknown entries stay untouched.
    with os.scandir(root) as iterator:
        entries = []
        for entry in iterator:
            if len(entries) >= MAX_ENTRIES:
                raise Error("Cache inventory exceeds entry limit")
            entries.append(entry.name)
    for name in sorted(entries):
        path = root / name
        if name == ownership.DIRECTORY:
            continue
        if name == "diagnostics-v1":
            from lifecycle import cache_diagnostics
            try:
                result["diagnostics"] = cache_diagnostics.report(root)
            except (OSError,Error,ValueError,TypeError,KeyError,RuntimeError):
                result["blockers"].append("Unverified diagnostic records retained")
            continue
        if name in owned_stages and (not name.startswith("apt-resolve-")
                                      or owned_stages[name]["phase"] != "published"
                                      and not os.path.lexists(path / "resolution.json")):
            # Only journal-verified names are classified as owned. No deletion.
            continue
        if HASH.fullmatch(name):
            try:
                item = acquisition(path)
                result["verified_archive_bytes"] += item["archive_bytes"]
            except (OSError, Error, ValueError, TypeError, KeyError, RecursionError):
                item = {"id":name,"bundle_integrity":"unverified",
                        "retention":"protected-v1","cleanup_eligible":False}
                result["blockers"].append("Unverified package slot: " + name)
            result["slots"].append(item)
        elif STAGE.fullmatch(name):
            # Only inspect exact completed resolution layout. Other stage
            # names alone do not establish ownership or cleanup authority.
            if name.startswith("apt-resolve-"):
                try:
                    result["resolution_records"].append(resolution(path))
                    continue
                except (OSError, Error, ValueError, TypeError, KeyError, RecursionError):
                    pass
            result["unverified_stages"].append({"id":name,"cleanup_eligible":False})
        else:
            result["unknown_entries"] += 1
    # A valid journal and a valid receipt must also agree with each other.
    # Legacy receipts without journals remain independently protected.
    slots = {row["id"]: row for row in result["slots"]}
    resolutions = {row["id"]: row for row in result["resolution_records"]}
    for operation in result["operations"]:
        if operation["phase"] != "published":
            continue
        kind = operation["kind"]
        if kind == "apt-resolve":
            receipt = resolutions.get(operation["stage"])
            matches = receipt is not None and receipt["plan_sha256"] == operation["plan_sha256"]
            if receipt is None and any(x["id"] == operation["stage"] for x in result["unverified_stages"]):
                continue  # Already blocked by invalid resolution receipt.
        else:
            receipt = slots.get(operation["slot"])
            if receipt is not None and receipt["bundle_integrity"] not in ("verified", "disposed-verified-receipt", "retired-verified-receipt"):
                continue  # Already blocked by invalid acquisition receipt.
            matches = receipt is not None and receipt["kind"] == kind.split("-")[0]
            if matches and kind.endswith("-build"):
                matches = (receipt["build_record"] == "verified"
                           and receipt.get("image_id") == operation["image_id"]
                           and receipt.get("candidate") == operation["candidate"]
                           and receipt.get("build_plan_sha256") == operation["plan_sha256"])
        if not matches:
            result["blockers"].append("Published operation and receipt differ: " + operation["id"])
    if result["unverified_stages"] or result["unknown_entries"]:
        result["blockers"].append("Unowned or unresolved entries retained; no automatic cleanup")
    return result
