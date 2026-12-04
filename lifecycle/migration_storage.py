# SPDX-License-Identifier: GPL-3.0-only
"""Read-only checks of prospective guards and rootless backup storage."""
import json
import os
from pathlib import Path
import re
from lifecycle import adoption_preview as adoption, backup_preview, core_build
from lifecycle import migration_config, migration_transaction as tx

Error = core_build.BuildError
GUARD = "90-ai-contained-deployment.conf"


def mapping(raw):
    rows = []
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) != 3 or any(not re.fullmatch(r"[0-9]+", f) for f in fields):
            raise Error("Invalid namespace mapping")
        inside, outside, length = map(int, fields)
        if length < 1 or max(inside, outside) + length > 2**32:
            raise Error("Invalid namespace mapping extent")
        rows.append((inside, outside, length))
    if not rows or not any(i == 0 for i, _, _ in rows):
        raise Error("Namespace root is not mapped")
    for col in (0, 1):
        ordered = sorted(rows, key=lambda x: x[col])
        if any(a[col] + a[2] > b[col] for a, b in zip(ordered, ordered[1:])):
            raise Error("Overlapping namespace mapping")
    return sorted(rows)


def contains(mapping_rows, value):
    return type(value) is int and any(i <= value < i + n for i, _, n in mapping_rows)


def volume_path(store, name, info):
    if not isinstance(info, dict) or info.get("Name") != name or info.get("Driver") != "local":
        raise Error("Unexpected volume identity or driver")
    if info.get("Options") not in ({}, None):
        raise Error("Volume has custom mount options")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise Error("Invalid volume name")
    root = Path(store)
    if not root.is_absolute() or ".." in root.parts:
        raise Error("Unexpected volume storage path")
    path = root / name / "_data"
    if info.get("Mountpoint") != str(path):
        raise Error("Unexpected volume mountpoint")
    return path


# Run only in the Podman rootless namespace, with exact validated paths.
# No file listing or content reading; no mount creation or relabel.
PATH_PROBE = r"""
import json,os,stat,sys,re
from pathlib import Path
p=Path(sys.argv[1])
s=p.lstat()
if p.resolve()!=p or not stat.S_ISDIR(s.st_mode):
    raise SystemExit(2)
nested=False
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    mount=Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),line.split()[4]))
    if p in mount.parents:
        nested=True
f=os.statvfs(p)
print(json.dumps({'uid':s.st_uid,'gid':s.st_gid,'mode':stat.S_IMODE(s.st_mode),
                  'nested_mount':nested,'available_bytes':f.f_bavail*f.f_frsize,
                  'device':s.st_dev,'namespace_root':os.getuid()==0}))
"""


def guard_preview(config):
    config = migration_config.safe_dir(config)
    native = migration_config.safe_dir(config / "systemd/user")
    selector = config / "ai-contained/m3-deployment"
    if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(selector)):
        raise Error("Unsupported selector path")
    migration_config.safe_dir(selector.parent)
    blockers = []
    if os.path.lexists(selector):
        blockers.append("Existing deployment selector path")
    guards = {}
    for role, units in (("legacy", tx.OLD), ("new", tx.NEW)):
        for unit in units:
            directory = native / (unit + ".d")
            # No merging with unknown drop-in directories.
            if os.path.lexists(directory):
                blockers.append("Existing unit guard directory: " + unit)
            content = "[Unit]\nAssertPathExists=" + str(selector / "active" / (role + ".permit")) + "\n"
            guards[unit] = {"role": role, "sha256": migration_config.preview.digest(content.encode())}
    return {"selector_absent": not os.path.lexists(selector), "guards": guards,
            "retained_network_excluded": tx.KEEP not in guards, "blockers": blockers}


def check(config, podman, backup):
    guards = guard_preview(config)
    blockers = list(guards["blockers"])
    uid = mapping(podman("unshare", "cat", "/proc/self/uid_map"))
    gid = mapping(podman("unshare", "cat", "/proc/self/gid_map"))
    matches = {}
    for component, name in adoption.NAMES.items():
        matches[component] = all(
            mapping(podman("exec", name, "cat", "/proc/self/" + k + "_map")) == expected
            for k, expected in (("uid", uid), ("gid", gid)))
        if not matches[component]:
            blockers.append("Container namespace mapping differs: " + component)
    store = podman("info", "--format", "{{.Store.VolumePath}}")
    records = {}
    devices = {}
    for key in sorted(backup_preview.WRITABLE):
        name = adoption.VOLUMES[key]
        # Select fields only; no unrelated volume labels or paths in report.
        fmt = '{"Name":{{json .Name}},"Driver":{{json .Driver}},"Options":{{json .Options}},"Mountpoint":{{json .Mountpoint}}}'
        path = volume_path(store, name, json.loads(podman("volume", "inspect", "--format", fmt, name)))
        probe = json.loads(podman("unshare", "python3", "-B", "-c", PATH_PROBE, str(path)))
        mapped = contains(uid, probe["uid"]) and contains(gid, probe["gid"])
        safe = (mapped and probe["namespace_root"] is True and probe["nested_mount"] is False)
        if not safe:
            blockers.append("Volume namespace/path policy mismatch: " + key)
        devices.setdefault(probe["device"], []).append(key)
        records[key] = {"local_standard_path": True, "root_ids_mapped": mapped,
                        "root_mode": format(probe["mode"], "04o"),
                        "nested_mount": probe["nested_mount"],
                        "available_bytes": probe["available_bytes"]}
    # Independent capacity estimate for restore storage, even if archive
    # destination happens to be on the same filesystem.
    for keys in devices.values():
        estimate = sum(max(backup["volumes"][k]["apparent_bytes"],
                           backup["volumes"][k]["allocated_bytes"]) for k in keys)
        if min(records[k]["available_bytes"] for k in keys) < estimate + backup_preview.RESERVE:
            blockers.append("Insufficient estimated restore filesystem capacity")
    return {"schema": 1, "read_only": True, "apply_allowed": False,
            "namespace_mapping_matches": matches,
            "namespace_mapping_sha256": core_build.canonical({"uid": uid, "gid": gid}),
            "volume_storage": records,
            "restore_filesystem_groups": sorted(sorted(keys) for keys in devices.values()),
            "guard_preview": guards, "blockers": blockers,
            "limitations": ["Live metadata only; no quiescence or full tree inventory established.",
                            "No guard files created, no systemd reload, no backup or mount.",
                            "Capacity estimates exclude quotas; recheck after shutdown."]}
