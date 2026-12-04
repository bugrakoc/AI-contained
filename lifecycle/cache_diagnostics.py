# SPDX-License-Identifier: GPL-3.0-only
"""Bounded structured operation diagnostics. Never persist raw output.

The CLI's operation approval explicitly permits writing/rotating these
three private, allowlisted records only. Journals and receipts are not
logs and are never removed by this policy.
"""
import os
import time
import stat

from lifecycle import cache_ownership as own, core_build, execution_build as old

Error = core_build.BuildError
DIRECTORY="diagnostics-v1"
MAX_COUNT=3
MAX_AGE=30*86400
MAX_BYTES=20*1024**2
MAX_RECORD=4096


def records(root):
    from lifecycle import cache_inventory as inv
    directory=root/DIRECTORY
    if not os.path.lexists(directory):
        return []
    old.private(directory)
    result=[]
    with os.scandir(directory) as entries:
        for entry in entries:
            if len(result)>=MAX_COUNT or not entry.name.endswith(".json") or not own.IDENTITY.fullmatch(entry.name[:-5]):
                raise Error("Unknown or excess diagnostic entries; preserve")
            path=directory/entry.name
            info=path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_RECORD:
                raise Error("Invalid diagnostic file size or type")
            value=inv.record(path)
            fields={"schema","operation_id","kind","phase","plan_sha256","cleanup_complete","record_sha256"}
            if (set(value)!=fields or type(value["schema"]) is not int or value["schema"]!=1
                    or value["operation_id"]!=entry.name[:-5]
                    or value["kind"] not in own.PREFIX or value["phase"] not in own.PHASES
                    or not own.HASH.fullmatch(value["plan_sha256"])
                    or type(value["cleanup_complete"]) is not bool
                    or value!=own.seal({k:v for k,v in value.items() if k!="record_sha256"})
                    or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                    or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_size>MAX_RECORD):
                raise Error("Unsafe or invalid diagnostic record")
            journal=own.read(root/own.DIRECTORY/entry.name,value["operation_id"])
            if any(value[k]!=journal[k] for k in ("kind","phase","plan_sha256")):
                raise Error("Diagnostic ownership differs")
            result.append((path,value,info))
    return sorted(result,key=lambda v:(v[2].st_mtime_ns,v[0].name))


def report(root):
    rows=records(root)
    now=time.time()
    return {"count":len(rows),"bytes":sum(v[2].st_size for v in rows),
            "expired_count":sum(now-v[2].st_mtime>MAX_AGE for v in rows),
            "records":[v[1] for v in rows],"raw_output_retained":False}


def write(root,operation,complete,*,clock=time.time):
    from lifecycle import package_operations as ops
    ops.private_root(root)
    previous=records(root)
    directory=root/DIRECTORY
    old.private(directory,create=True)
    own.fsync_dir(root)
    from lifecycle import cache_cleanup
    cache_cleanup.tree(directory,own.identity(directory))
    row=own.read(operation.path,operation.record["id"])
    value=own.seal({"schema":1,"operation_id":row["id"],"kind":row["kind"],
                    "phase":row["phase"],"plan_sha256":row["plan_sha256"],
                    "cleanup_complete":bool(complete)})
    target=directory/(row["id"]+".json")
    if os.path.lexists(target):
        raise Error("Diagnostic already exists")
    now=clock()
    if any(v[2].st_mtime>now for v in previous):
        raise Error("Future-dated diagnostic retained")
    victims=[v for v in previous if now-v[2].st_mtime>MAX_AGE]
    remaining=[v for v in previous if v not in victims]
    victims+=remaining[:max(0,len(remaining)-MAX_COUNT+1)]
    # Existing diagnostic directory must remain private. Compare exact
    # file metadata before unlink; no recursive deletion, no unknown files.
    for path,record,info in victims:
        current=path.lstat()
        if (current.st_dev,current.st_ino,current.st_ctime_ns,current.st_size)!=(info.st_dev,info.st_ino,info.st_ctime_ns,info.st_size):
            raise Error("Diagnostic changed before rotation")
        path.unlink()
    own.fsync_dir(directory)
    old.write_json(target,value)
    own.fsync_dir(directory)
    if report(root)["bytes"]>MAX_BYTES:
        raise Error("Diagnostic byte limit exceeded")
