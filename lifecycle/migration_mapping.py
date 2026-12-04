# SPDX-License-Identifier: GPL-3.0-only
"""Explicit volume identity for repeatable migration of the supported M2/M3 layout.

Discovery is read-only. An installed mapping is not proof of provenance or
permission to migrate. The caller must independently validate reviewed source
bytes, effective unit policy, image identities and quiescence.
"""
import json
import re
from pathlib import Path
from lifecycle import adoption_preview as adoption, migration_config as cfg
from lifecycle import migration_storage as storage, migration_volume_backup as vol

Error = cfg.Error
KEYS = frozenset(adoption.VOLUMES)
WRITABLE = frozenset(vol.KEYS)
# Accept only project-managed names and the transaction-specific restore
# names used by this and the controlled historical migration.
PREFIXES = ("ai-contained-m3-restore-", "ai-contained-m3-rollback-")
TOKEN = re.compile(r"[0-9a-f]{24}")
NAME = re.compile(r"[a-zA-Z0-9_-]{1,128}")


def checked(mapping, *, portable=False):
    standard = {k: 'ai-contained-' + k for k in KEYS} if portable else adoption.VOLUMES
    if not isinstance(mapping, dict) or set(mapping) != KEYS:
        raise Error("Incomplete named volume mapping")
    if any(not isinstance(v, str) or not NAME.fullmatch(v) for v in mapping.values()):
        raise Error("Invalid named volume identity")
    if len(set(mapping.values())) != len(KEYS):
        raise Error("Aliased named volume mapping")
    if mapping["models"] != standard["models"]:
        raise Error("Read-only model identity changed")
    for key in WRITABLE:
        name = mapping[key]
        if name == standard[key]:
            continue
        if not any(name.startswith(prefix) and name.endswith("-" + key)
                   and TOKEN.fullmatch(name[len(prefix):-(len(key)+1)]) for prefix in PREFIXES):
            raise Error("Unrecognized project writable volume: " + key)
    return dict(mapping)


def source_mapping(files, role, *, portable=False):
    """Recognize exact volume directives for the three supported Quadlets.

    Reject unknown volume lines, duplicate destinations, continuation lines,
    incorrect options and ambiguous sections. No general systemd parser:
    only the supported project template syntax is accepted.
    """
    if role not in ("legacy", "new"):
        raise Error("Unsupported mapping role")
    names = adoption.NAMES if role == "legacy" else {k:"ai-contained-"+k for k in adoption.NAMES}
    expected = {"containers/systemd/" + name + ".container": component for component,name in names.items()}
    if set(files) != set(expected):
        raise Error("Unexpected component source inventory")
    mapping = {}
    for rel, component in expected.items():
        text = files[rel]
        if not isinstance(text, str) or "\r" in text or "\x00" in text or not text.endswith("\n"):
            raise Error("Unsupported source encoding or line endings")
        directives = {}
        section = None
        for line in text.splitlines():
            if line.rstrip().endswith("\\"):
                raise Error("Unsupported source continuation")
            stripped = line.strip()
            if not stripped or stripped.startswith(("#",";")):
                continue
            if stripped.startswith("["):
                section = stripped
            if stripped.partition("=")[0].strip() != "Volume":
                continue
            if section != "[Container]" or not line.startswith("Volume="):
                raise Error("Unexpected volume directive syntax")
            parts = line[len("Volume="):].split(":")
            if len(parts) != 3 or parts[1] in directives:
                raise Error("Ambiguous volume directive")
            directives[parts[1]] = (parts[0],parts[2])
        mounts = adoption.MOUNTS[component]
        expected_dest = {dest for dest,_ in mounts.values()}
        if component != "inference":
            expected_dest.add("/ipc")
            ipc = "%t/ai-contained-m2-ipc" if role == "legacy" else "%t/ai-contained-ipc"
            options = "rw,z" if component == "execution" else "ro,z"
            if directives.get("/ipc") != (ipc, options):
                raise Error("Unexpected IPC source or permissions")
        if set(directives) != expected_dest:
            raise Error("Unexpected volume destinations")
        for key,(dest,rw) in mounts.items():
            name,opts = directives[dest]
            wanted = "Z,U,nocopy" if key=="workspace" else "rw" if rw else "ro"
            if opts != wanted:
                raise Error("Unexpected volume access mode: " + key)
            mapping[key] = name
    return checked(mapping, portable=portable)


def read_sources(config, role):
    names = adoption.NAMES if role == "legacy" else {k:"ai-contained-"+k for k in adoption.NAMES}
    result = {}
    for name in names.values():
        rel = "containers/systemd/" + name + ".container"
        raw,_ = cfg.read_file(config / rel)
        result[rel] = raw.decode("utf-8")
    return result


def verify_live(podman, mapping, role):
    """Cross-check source-derived mapping against exact live named mounts.

    No full inspect (which can contain credentials). This is a mapping
    check, not the complete runtime security validation.
    """
    mapping = checked(mapping)
    if role not in ("legacy", "new"):
        raise Error("Unsupported live mapping role")
    names = adoption.NAMES if role == "legacy" else {k:"ai-contained-"+k for k in adoption.NAMES}
    store = podman("info", "--format", "{{.Store.VolumePath}}")
    paths = set()
    for component,name in names.items():
        rows = json.loads(podman("container","inspect","--format","{{json .Mounts}}",name))
        if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
            raise Error("Malformed runtime mounts")
        expected = {mapping[k]:(dest,rw) for k,(dest,rw) in adoption.MOUNTS[component].items()}
        actual = {}
        for row in rows:
            if row.get("Type") != "volume":
                continue
            n = row.get("Name")
            if not isinstance(n,str) or n in actual or type(row.get("RW")) is not bool:
                raise Error("Malformed named mount")
            actual[n] = (row.get("Destination"),row["RW"])
        if actual != expected:
            raise Error("Live named mounts differ from source: " + component)
        for n in expected:
            info = json.loads(podman("volume","inspect","--format",vol.VOLUME_FMT,n))
            path = storage.volume_path(store,n,info)
            if path in paths:
                raise Error("Duplicate named storage identity")
            paths.add(path)
            if podman("ps","--all","--filter","volume="+n,"--format","{{.Names}}") != name:
                raise Error("Unexpected named volume consumer")
    return mapping


def remap(files, role, original, target, *, portable=False):
    """Replace only complete reviewed volume directives, preserving all else."""
    original,target = checked(original, portable=portable),checked(target, portable=portable)
    if source_mapping(files,role,portable=portable) != original:
        raise Error("Source mapping changed before remap")
    result = {}
    for rel,text in files.items():
        lines = []
        for line in text.splitlines(keepends=True):
            for key in WRITABLE:
                prefix = "Volume="+original[key]+":"
                if line.startswith(prefix):
                    line = "Volume="+target[key]+":"+line[len(prefix):]
                    break
            lines.append(line)
        result[rel] = "".join(lines)
    if source_mapping(result,role,portable=portable) != target:
        raise Error("Resulting source mapping mismatch")
    return result


class MappedBackups(vol.Backups):
    """Use reviewed live mapping instead of the original fixed volume names.

    The inherited verified restoration is an independent fresh reserve.
    Caller must also include these dynamic names and reserve names in its
    external consumer/quiescence checks. Existing historical adapter remains
    unchanged; no production caller uses this subclass yet.
    """
    def __init__(self, root, podman, quiescent, mapping_sha256, transaction_sha256, *, volumes):
        super().__init__(root,podman,quiescent,mapping_sha256,transaction_sha256)
        self._volumes = checked(volumes)
        reserve = {"ai-contained-m3-restore-"+self.token[:24]+"-"+key for key in WRITABLE}
        if reserve & set(self._volumes.values()):
            raise Error("Restore reserve collides with source mapping")

    def source(self,key):
        if key not in WRITABLE:
            raise Error("Unexpected backup key")
        return vol.path_for(self.podman,self._volumes[key])
