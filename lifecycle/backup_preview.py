# SPDX-License-Identifier: GPL-3.0-only
"""Read-only migration backup estimate. No archive, restore or stop authority."""
import os
from pathlib import Path
import stat

from lifecycle import adoption_preview as adoption, core_build, preview

GIB = 1024**3
RESERVE = GIB
# All writable active mounts must be included; never silently exclude cache.
WRITABLE = {key: (component, dest) for component, mounts in adoption.MOUNTS.items()
            for key, (dest, writable) in mounts.items() if writable}


def parse_du(raw, expected):
    fields = raw.split("\t")
    if len(fields) != 2 or fields[1] != expected or not fields[0].isascii() or not fields[0].isdigit():
        raise core_build.BuildError("Unexpected volume size response")
    return int(fields[0])


def capacity(records, available):
    # Deliberately conservative estimate, not a bound on archive size.
    # Apparent size handles sparse files; allocated size captures some
    # filesystem overhead. Allow an archive plus a restoration working copy.
    estimate = sum(max(v["apparent_bytes"], v["allocated_bytes"]) for v in records.values())
    required = 2 * estimate + RESERVE
    return {"measured_bytes": estimate, "reserve_bytes": RESERVE,
            "estimated_required_bytes": required, "available_bytes": available,
            "estimate_fits": available >= required}


def destination(path):
    """Find existing safe ancestor without creating directories."""
    if not path.is_absolute() or ".." in path.parts or path.resolve() != path:
        raise core_build.BuildError("Unsupported or symlinked backup path")
    ancestor = path
    while not os.path.lexists(ancestor):
        ancestor = ancestor.parent
    for parent in (ancestor, *ancestor.parents):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                or info.st_mode & 0o022):
            raise core_build.BuildError("Unsafe backup destination ancestor")
    info = ancestor.stat()
    if info.st_uid != os.getuid() or not os.access(ancestor, os.W_OK | os.X_OK):
        raise core_build.BuildError("Backup destination is not owner-writable")
    # Existing installer backup directory must already be private.
    if ancestor == path and info.st_mode & 0o077:
        raise core_build.BuildError("Existing backup directory must be private")
    fs = os.statvfs(ancestor)
    return {"path": str(path), "exists": ancestor == path,
            "available_bytes": fs.f_bavail * fs.f_frsize,
            "capacity_scope": "filesystem estimate; quotas and final archive size not verified"}


def measure(podman):
    data = {}
    for key, (component, dest) in sorted(WRITABLE.items()):
        # GNU du does not follow symlinks by default. Count hard links
        # conservatively; never read file contents or emit file names.
        base = ("exec", adoption.NAMES[component], "du",
                "--summarize", "--one-file-system", "--count-links", "--block-size=1")
        apparent = parse_du(podman(*base, "--apparent-size", "--", dest), dest)
        allocated = parse_du(podman(*base, "--", dest), dest)
        data[key] = {"volume": adoption.VOLUMES[key], "apparent_bytes": apparent,
                     "allocated_bytes": allocated, "backup_required": True}
    return data


def proposal(plan, preflight, podman, target):
    blockers = list(preflight["blockers"])
    if preflight["preview_sha256"] != plan["plan_sha256"]:
        raise core_build.BuildError("Adoption evidence does not match preview")
    if blockers:
        return {"operation": "migration-backup-preview", "apply_allowed": False,
                "blockers": blockers, "note": "No size probes while adoption checks blocked"}
    volumes = measure(podman)
    dest = destination(target)
    space = capacity(volumes, dest["available_bytes"])
    if not space["estimate_fits"]:
        blockers.append("Insufficient estimated backup capacity")
    record = {
        "schema": 1, "operation": "migration-backup-preview", "apply_allowed": False,
        "adoption_preview_sha256": plan["plan_sha256"], "volumes": volumes,
        "destination": dest, "capacity": space, "blockers": blockers,
        "retained_without_copy": {
            "read_only_models": adoption.VOLUMES["models"],
            "inactive_volumes": plan["preserve_inactive_volumes"],
            "secret_names": sorted(set(plan["secrets_by_name_only"].values())
                                   | set(plan["preserve_inactive_secrets"])),
            "legacy_images": {key: item["image_id"] for key, item in plan["legacy"].items()
                              if "image_id" in item}},
        "configuration": {item["path"]: item["sha256"] for item in plan["legacy"].values()}
                         | plan["legacy_extra_unit_hashes"],
        "rollback_requirements": [
            "Quiesce user requests; hold lifecycle lock; revalidate exact plan and backup space",
            "Prevent old target/service activation; stop old WebUI, Execution, inference and IPC; explicitly verify all stopped",
            "Keep existing network service and all named volumes and secrets; verify no volume consumers",
            "Create private consistent archives of all four writable volumes, preserving ownership, modes, links and required metadata",
            "Verify backup hashes, complete inventory and restore into disposable volumes before starting M3",
            "Only then install reviewed configuration and start M3; prevent old activation until rollback",
            "On failed transition stop and fence M3 first; restore verified writable state if required, validate old configuration and images, then restart M2",
            "Never start both stacks against shared writable data; retain backups until operator accepts migration"],
        "limitations": ["Live sizes can change; no consistent snapshot exists yet.",
                        "Filesystem space estimate is not a quota or archive-size guarantee.",
                        "No model copy, secret export or off-device disaster recovery.",
                        "Backup/restore implementation, native units and fencing still need tests.",
                        "No migration or backup authorization."],
    }
    record["plan_sha256"] = core_build.canonical(record)
    return record
