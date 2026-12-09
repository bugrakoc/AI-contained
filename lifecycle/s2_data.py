# SPDX-License-Identifier: GPL-3.0-only
"""S2 local recovery. No migration records, data deletion or automatic replay."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tarfile

from lifecycle import config as c, core_build, archive as archive
from lifecycle.host import (HostError, TARGET, directory, owned_bytes, decode,
                            encode, replace_owned, write_new, scope, sync_directory)

ROOT = Path(__file__).resolve().parents[1]
BACKUP = re.compile(r"s2-backup-[0-9a-f]{16}")
TOKEN = re.compile(r"[0-9a-f]{16}")
WORKER = """
import json,os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from lifecycle import archive as a
if os.getuid()!=0:
    raise SystemExit(2)
action=sys.argv[2]
path,tar=map(Path,sys.argv[3:5])
if action=='create':
    result=a.create(path,tar)
elif action=='restore':
    receipt=json.loads(sys.argv[5])
    a.restore_empty(path,tar,receipt)
    result={'inventory_sha256':receipt['inventory_sha256']}
else:
    raise SystemExit(2)
print(json.dumps(result,sort_keys=True))
"""


def namespace(host):
    return archive.digest_json({key: host.podman("unshare", "cat", "/proc/self/"+key+"_map").split()
                                for key in ("uid", "gid")})


def mappings(value):
    result = dict(value["volumes"])
    if value.get("retained_workspace") is not None:
        result["workspace"] = value["retained_workspace"]
    return result


def backup_root(host):
    return host.data / "backups" / "s2"


def backup_path(host, name):
    if not isinstance(name, str) or not BACKUP.fullmatch(name):
        raise HostError("Select an S2 backup by its exact directory name")
    return backup_root(host) / name


def permit_present(host):
    path = host.config / c.PERMIT
    if not os.path.lexists(path):
        return False
    if owned_bytes(path, private=True) != b"":
        raise HostError("Invalid startup permit")
    return True


def observed(host, value):
    host.effective(value)
    host.resources(value)
    host.maintenance_mounts(value)
    snapshot = host.snapshot(value)
    states = {unit: host.prop(unit, "ActiveState") for unit in scope(value, None)}
    active = all(row["unit"] == "active" and row["container"]
                 and row["container"]["state"] == "running"
                 and row["container"]["health"] == "healthy" for row in snapshot.values())
    stopped = all(row["container"] is None for row in snapshot.values()) and all(
        state in ("inactive", "failed") for state in states.values())
    permit = permit_present(host)
    if active and permit and states[TARGET] in ("active", "inactive") and (
            value["profile"] != "local" or states[c.PREFIX+"ipc.service"] == "active"):
        run_state = "running"
    elif stopped:
        run_state = "stopped"
    else:
        raise HostError("Backup/restore requires a fully healthy or completely stopped stack")
    host.maintenance_ipc(value, stopped=run_state == "stopped")
    if run_state == "running":
        for component in value["images"]:
            host.container(value, component, running=True)
    return {"snapshot": snapshot, "units": states, "permit": permit, "state": run_state}


def quiescent(host, value):
    if permit_present(host):
        raise HostError("Startup must be inhibited")
    if host.read() != value:
        raise HostError("Installation manifest changed during maintenance")
    host.effective(value)
    host.resources(value)
    if any(host.prop(unit, "ActiveState") not in ("inactive", "failed")
           for unit in scope(value, None)):
        raise HostError("Deployment not stopped")
    if any(row["container"] is not None for row in host.snapshot(value).values()):
        raise HostError("Stopped container residue; inspect before maintenance")
    host.maintenance_mounts(value)
    host.maintenance_ipc(value, stopped=True)


def freeze(host, value):
    from lifecycle.s1 import stop_checked
    host.inhibit()
    host.maintenance_mounts(value)
    host.maintenance_ipc(value)
    stop_checked(host, value, scope(value, None))
    quiescent(host, value)


def resume(host, value, before, *, changed=False):
    from lifecycle.s1 import start_checked, stop_checked
    if before["state"] == "stopped":
        if before["permit"] and not changed:
            host.permit()
        return "stopped"
    units = scope(value, None) if before["units"][TARGET] == "active" else c.service_names(value)
    try:
        start_checked(host, value, units, tuple(value["images"]))
    except BaseException:
        try:
            host.inhibit()
            host.maintenance_mounts(value)
            host.maintenance_ipc(value)
            stop_checked(host, value, scope(value, None))
            quiescent(host, value)
        except BaseException:
            print("Restart failed; containment unverified. Inspect locally.", file=sys.stderr)
        raise
    return "running"


def publish_mapping(host, before, after):
    """Caller holds lifecycle lock. Only same-profile volume remapping here."""
    c.validate(after)
    expected = c.upgrade(before)
    expected["volumes"] = after["volumes"]
    expected["retained_workspace"] = after["retained_workspace"]
    if after != expected:
        raise HostError("Unexpected non-storage configuration change")
    publish_same_profile(host, before, after)


def publish_same_profile(host, before, after):
    """Publish reviewed same-profile changes; caller checks operation scope."""
    c.validate(before)
    c.validate(after)
    if any(before[k] != after[k] for k in ("identity", "profile", "mode")) or any(
            value.get("state", "installed") != "installed" for value in (before, after)):
        raise HostError("Unexpected installation identity, profile or state change")
    quiescent(host, before)
    raw = owned_bytes(host.manifest, private=True)
    if decode(raw) != before:
        raise HostError("Installation manifest changed")
    old, new = c.render(before, host.config), c.render(after, host.config)
    if set(old) != set(new):
        raise HostError("Unexpected unit scope change")
    host.resources(after)
    host.generator(new)
    # A failure after any replacement leaves the permit absent. No replay.
    for rel in sorted(old):
        if old[rel] != new[rel]:
            if permit_present(host):
                raise HostError("Startup permit appeared during publication")
            replace_owned(host.config/rel, old[rel].encode(), new[rel].encode(),
                          mode=0o700 if rel.endswith(".sh") else 0o600)
    if permit_present(host):
        raise HostError("Startup permit appeared before manifest publication")
    replace_owned(host.manifest, raw, encode(after))
    host.system("daemon-reload")
    quiescent(host, after)


def backup_plan(host, name, include_models=False):
    host.host_check()
    value = host.read()
    state = observed(host, value)
    target = backup_path(host, name)
    directory(target.parent, private=True)
    if os.path.lexists(target):
        raise HostError("Backup directory already exists")
    keys = sorted(k for k in mappings(value) if include_models or k != "models")
    return {"operation": "backup", "backup": name, "configuration": value,
            "observed": state, "namespace": namespace(host), "keys": keys,
            "models_included": include_models, "secrets_included": False,
            "images_included": False, "scope": "same-installation only",
            "downloads": False, "deletes_data": False}


def worker(host, action, path, tar, receipt=None):
    return decode(host.podman("unshare", "python3", "-I", "-B", "-c", WORKER,
                              str(ROOT), action, str(path), str(tar),
                              json.dumps(receipt, sort_keys=True), timeout=1800))


def capacity(path, required):
    info = os.statvfs(path)
    if info.f_bavail * info.f_frsize < required + max(64*1024**2, required//10):
        raise HostError("Insufficient filesystem capacity for recovery operation")


def create_archives(host, plan):
    """Already fenced and stopped; publish manifest only after all archives verify."""
    value = plan["configuration"]
    quiescent(host, value)
    if namespace(host) != plan["namespace"]:
        raise HostError("User namespace changed")
    target = backup_path(host, plan["backup"])
    directory(target.parent, create=True, private=True)
    target.mkdir(mode=0o700)
    sync_directory(target.parent)
    paths = {key: host.volume(value, key) for key in plan["keys"]}
    estimate = 0
    for path in paths.values():
        out = host.podman("unshare", "/usr/bin/du", "--summarize", "--one-file-system",
                          "--apparent-size", "--count-links", "--block-size=1", "--",
                          str(path), timeout=600)
        fields = out.split(maxsplit=1)
        if len(fields) != 2 or not fields[0].isdigit() or fields[1] != str(path):
            raise HostError("Unexpected volume size measurement")
        estimate += int(fields[0])
    capacity(target, estimate)
    receipts = {}
    for key, path in paths.items():
        quiescent(host, value)
        if host.volume(value, key) != path:
            raise HostError("Volume path changed during backup")
        tar = target / (key+".tar")
        receipt = worker(host, "create", path, tar)
        with archive.verified_stream(tar) as stream:
            archive.verify(stream, receipt)
        receipts[key] = receipt
    quiescent(host, value)
    saved = {"schema": 1, "configuration": value, "namespace": plan["namespace"],
             "archives": receipts, "models_included": plan["models_included"],
             "secrets_included": False, "images_included": False}
    write_new(target/"backup.json", encode(saved))
    return saved


def apply_backup(host, reviewed, ask, *, lock=core_build.lock_runtime):
    if ask("BACKUP") is not True:
        raise HostError("Backup not authorized")
    with lock():
        if backup_plan(host, reviewed["backup"], reviewed["models_included"]) != reviewed:
            raise HostError("Backup plan changed after approval")
        value = reviewed["configuration"]
        try:
            freeze(host, value)
            create_archives(host, reviewed)
            state = resume(host, value, reviewed["observed"])
        except BaseException:
            print("Backup failed or restart failed; inspect deployment state and retained directory "
                  + reviewed["backup"] + ". No volume mappings changed.", file=sys.stderr)
            raise
    return {"outcome": "passed", "backup": reviewed["backup"], "state": state,
            "models_included": reviewed["models_included"], "persistent_data_deleted": False}


def read_backup(host, name, value):
    target = backup_path(host, name)
    directory(target.parent, private=True)
    directory(target, private=True)
    raw = owned_bytes(target/"backup.json", private=True)
    saved = decode(raw)
    if (not isinstance(saved, dict) or set(saved) != {"schema", "configuration", "namespace",
            "archives", "models_included", "secrets_included", "images_included"}
            or type(saved["schema"]) is not int or saved["schema"] != 1
            or type(saved["models_included"]) is not bool
            or saved["secrets_included"] is not False or saved["images_included"] is not False):
        raise HostError("Invalid or incomplete S2 backup")
    previous = c.validate(saved["configuration"])
    if (previous["identity"] != value["identity"] or previous["profile"] != value["profile"]
            or previous["mode"] != value["mode"] or previous["images"] != value["images"]
            or set(mappings(previous)) != set(mappings(value))
            or saved["namespace"] != namespace(host)):
        raise HostError("Backup requires the same installation, namespace, profile and image selections")
    keys = {k for k in mappings(previous) if saved["models_included"] or k != "models"}
    if not isinstance(saved["archives"], dict) or set(saved["archives"]) != keys:
        raise HostError("Backup archive set differs")
    for key in sorted(keys):
        try:
            with archive.verified_stream(target/(key+".tar")) as stream:
                archive.verify(stream, saved["archives"][key])
        except tarfile.TarError:
            raise HostError("Malformed backup archive: " + key) from None
        except FileNotFoundError:
            raise HostError("Missing backup archive: " + key) from None
        except core_build.BuildError as exc:
            # Archive adapter validation errors contain fixed diagnostic text,
            # not archive member names or contents.
            raise HostError("Backup archive " + key + ": " + str(exc)) from None
    return saved, hashlib.sha256(raw).hexdigest()


def restore_plan(host, name, token):
    host.host_check()
    value = host.read()
    state = observed(host, value)
    saved, digest = read_backup(host, name, value)
    host.images(value)
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise HostError("Invalid restore target identity")
    after = c.upgrade(value)
    targets = {k: "ai-contained-s2-restore-"+token+"-"+k for k in saved["archives"]}
    if set(targets.values()) & host.names("volume"):
        raise HostError("Restore target volume already exists")
    for key, target in targets.items():
        if key in after["volumes"]:
            after["volumes"][key] = target
        else:
            after["retained_workspace"] = target
    c.validate(after)
    host.generator(c.render(after, host.config))
    return {"operation": "restore", "backup": name, "backup_sha256": digest,
            "token": token, "configuration": value, "desired": after,
            "observed": state, "targets": targets, "archives": saved["archives"],
            "namespace": saved["namespace"], "downloads": False, "deletes_data": False}


def apply_restore(host, reviewed, ask, *, lock=core_build.lock_runtime):
    if ask("RESTORE") is not True:
        raise HostError("Restore not authorized")
    with lock():
        if restore_plan(host, reviewed["backup"], reviewed["token"]) != reviewed:
            raise HostError("Restore plan changed after approval")
        before, after = reviewed["configuration"], reviewed["desired"]
        try:
            freeze(host, before)
            store = Path(host.podman("info", "--format", "{{.Store.VolumePath}}"))
            if not store.is_absolute() or store.resolve() != store:
                raise HostError("Invalid volume storage root")
            capacity(store, sum(max(r["logical_bytes"], r["archive_bytes"])
                                for r in reviewed["archives"].values()))
            for key in sorted(reviewed["targets"]):
                quiescent(host, before)
                if namespace(host) != reviewed["namespace"]:
                    raise HostError("User namespace changed")
                path = host.create_volume(after, key)
                receipt = reviewed["archives"][key]
                result = worker(host, "restore", path,
                                backup_path(host, reviewed["backup"])/(key+".tar"), receipt)
                if result != {"inventory_sha256": receipt["inventory_sha256"]}:
                    raise HostError("Restored inventory differs")
            publish_mapping(host, before, after)
            state = resume(host, after, reviewed["observed"], changed=True)
        except BaseException:
            print("Restore failed; original volumes retained. Inspect configuration, startup permit "
                  "and fresh targets before retry. No automatic replay.", file=sys.stderr)
            raise
    return {"outcome": "passed", "backup": reviewed["backup"], "state": state,
            "restored_volumes": reviewed["targets"], "original_volumes": mappings(before),
            "persistent_data_deleted": False}


def new_token():
    return secrets.token_hex(8)

def backup_choices(host):
    """List metadata for compatible backups; fully verify chosen archive on restore."""
    value = host.read()
    root = backup_root(host)
    directory(root, private=True)
    if not root.exists():
        return []
    current_namespace = namespace(host)
    rows = []
    for path in root.iterdir():
        if not BACKUP.fullmatch(path.name):
            continue
        try:
            directory(path, private=True)
            meta = path/"backup.json"
            saved = decode(owned_bytes(meta, private=True))
            old = c.validate(saved["configuration"])
            if (saved["schema"] != 1 or saved["namespace"] != current_namespace
                    or any(old[k] != value[k] for k in ("identity","profile","mode","images"))
                    or set(mappings(old)) != set(mappings(value))
                    or saved["secrets_included"] is not False or saved["images_included"] is not False
                    or type(saved["models_included"]) is not bool):
                continue
            keys = {k for k in mappings(old) if saved["models_included"] or k != "models"}
            if set(saved["archives"]) != keys:
                continue
            size = 0
            for key in keys:
                with archive.verified_stream(path/(key+".tar")) as stream:
                    actual = os.fstat(stream.fileno()).st_size
                    if actual != saved["archives"][key]["archive_bytes"]:
                        raise HostError("Archive size differs")
                    size += actual
            rows.append({"backup":path.name,"created":meta.stat().st_mtime,
                         "keys":sorted(keys),"bytes":size,"models_included":saved["models_included"],
                         "integrity":"not yet verified"})
        except (HostError, OSError, ValueError, TypeError, KeyError):
            continue
    return sorted(rows,key=lambda row:(row["created"],row["backup"]),reverse=True)
