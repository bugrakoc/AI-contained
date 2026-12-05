# SPDX-License-Identifier: GPL-3.0-only
"""Exact-plan cache reuse, never a resumed operation or an approval bypass.

Only completed, ownership-bound current-plan acquisitions qualify.
Historical evidence remains protected and is never adopted into ownership.
Age is measured from the acquisition receipt's local mtime, not a remote
timestamp; it is a retention policy, not an independent trust attestation.
"""
import os
import time

from lifecycle import cache_inventory as inventory, cache_ownership as own
from lifecycle import core_build, package_operations as ops

Error = core_build.BuildError
MAX_AGE_SECONDS = 7 * 24 * 3600


def verified(root, plan, backend, *, clock=time.time):
    slot, bundle = backend.cached(root, plan)
    summary = inventory.acquisition(slot)
    if summary["build_record"] != "absent":
        raise Error("Completed build receipt exists; cache is not a failed-build retry")
    # Unrelated sealed historical records are inventory concerns, not
    # dependencies of a verified current acquisition.
    rows, blockers = own.records(root, slot=slot.name,
                                 candidate=backend.build_plan(root, plan)["candidate"],
                                 receipt_only=True)
    if any(not blocker.startswith("Unresolved owned operation: ") for blocker in blockers):
        raise Error("Invalid or unknown ownership record; cache reuse refused")
    owners = [row for row in rows if row["kind"] == plan["review"]["request"]["ecosystem"] + "-acquire"
              and row["phase"] == "published" and row["slot"] == slot.name
              and row["plan_sha256"] == plan["plan_sha256"]]
    # cached() and acquisition() checked the exact private slot, receipt
    # and archive bytes. Historical inode/device numbers are not package
    # integrity evidence and confer no deletion authority.
    if len(owners) != 1:
        raise Error("No unique completed acquisition ownership; historical or interrupted slot retained")
    for row in rows:
        if (plan.get("archive_reuse") is False and row["slot"] == slot.name and row["kind"].endswith("-build")):
            raise Error("No-cache build already attempted; retire bundle before a fresh acquisition")
        if (row["slot"] == slot.name and row["kind"].endswith("-build")
                and row["phase"] != "published" and row.get("stage_cleanup") != "done"):
            raise Error("Prior build resources unresolved; use cache clean --dry-run before retry")
    # Receipt is already validated using strict decoding and full byte
    # verification. Read its local retention timestamp without following links.
    stat = (slot / "acquisition.json").lstat()
    age = clock() - stat.st_mtime
    if age < 0 or age > MAX_AGE_SECONDS:
        raise Error("Acquisition cache expired or future-dated; retain pending scoped cleanup")
    if bundle["archive_bytes"] > ops.MAX_BYTES:
        raise Error("Acquisition cache exceeds retention limit")
    return {"cache_hit": True, "slot": slot.name, "acquisition_plan_sha256": plan["plan_sha256"],
            "acquisition_record_sha256": owners[0]["record_sha256"],
            "receipt_mtime_ns": stat.st_mtime_ns, "archive_bytes": bundle["archive_bytes"],
            "bundle": bundle, "download_required": False, "build_authorized": False,
            "activation_authorized": False}


def existing(root, plan, backend):
    """Read-only exact hit or miss; invalid existing slots never overwritten."""
    if not os.path.lexists(ops.slot_path(root, plan)):
        return None
    if plan.get("archive_reuse") is False:
        raise Error("No-cache acquisition already exists; use cache clean --discard-slot "+plan["plan_sha256"]+" before retry")
    return verified(root, plan, backend)
