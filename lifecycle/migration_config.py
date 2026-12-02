# SPDX-License-Identifier: GPL-3.0-only
"""Capture and verify migration configuration in an isolated private bundle.

No install, deletion, service operation, or rollback to live paths here.
Caller must hold lifecycle lock for durable use and bind the reviewed plan.
"""
import json
import os
from pathlib import Path
import re
import stat
from lifecycle import core_build, preview, migration_transaction

Error = core_build.BuildError
LIMIT = 1024 * 1024
OLD = frozenset((
    "containers/systemd/ai-contained-m1-inference.container",
    "containers/systemd/ai-contained-m1-webui.container",
    "containers/systemd/ai-contained-m1.network",
    "containers/systemd/ai-contained-m2-webui.container",
    "containers/systemd/ai-contained-m2-execution.container",
    "systemd/user/ai-contained-m1.target",
    "systemd/user/ai-contained-m2.target",
    "systemd/user/ai-contained-m2-ipc.service",
    "ai-contained/m2/ipc-lifecycle.sh",
))
NEW = frozenset(prefix + name for name, prefix in preview.TARGETS.items()
                if name != "ai-contained.network")


def safe_dir(path, private=False):
    path = Path(path)
    if not path.is_absolute():
        raise Error("Unsafe configuration directory: absolute path required")
    if path.resolve() != path:
        raise Error("Unsafe configuration directory: symbolic-link or noncanonical ancestors unsupported; review canonical path without modifying deployed configuration")
    for parent in (path, *path.parents):
        info = parent.lstat()
        # The sticky root-owned temporary directory is allowed only as an
        # ancestor, not a bundle root or writable configuration parent.
        sticky = parent != path and info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                or (info.st_mode & 0o022 and not sticky)):
            raise Error("Unsafe configuration ancestor")
    info = path.lstat()
    if info.st_uid != os.getuid() or (private and info.st_mode & 0o077):
        raise Error("Configuration directory ownership or permissions mismatch")
    return path


def read_file(path, private=False):
    safe_dir(path.parent, private)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_size > LIMIT
                or info.st_mode & (0o7022 | (0o077 if private else 0))):
            raise Error("Unsafe configuration file")
        data = f.read(LIMIT + 1)
        after = os.fstat(f.fileno())
        if len(data) > LIMIT or (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise Error("Configuration changed during read")
    return data, stat.S_IMODE(info.st_mode)


def snapshot(config, plan):
    config = safe_dir(config)
    if plan.get("blockers") or migration_transaction.digest_record(plan) != plan["plan_sha256"]:
        raise Error("Blocked or changed adoption plan")
    old = {v["path"]: v["sha256"] for v in plan["legacy"].values()}
    old.update(plan["legacy_extra_unit_hashes"])
    if set(old) != OLD or set(plan["files"]) != NEW:
        raise Error("Unexpected configuration inventory")
    captured = {}
    for rel, expected in sorted(old.items()):
        data, mode = read_file(config / rel)
        if preview.digest(data) != expected:
            raise Error("Legacy configuration drift: " + rel)
        captured[rel] = (data, mode)
    staged = {}
    for rel, record in sorted(plan["files"].items()):
        if os.path.lexists(config / rel):
            raise Error("New configuration already exists: " + rel)
        # Existing ancestors must be safe, but do not create missing ones.
        p = (config / rel).parent
        while not os.path.lexists(p):
            p = p.parent
        safe_dir(p)
        mode = 0o700 if rel.endswith(".sh") else 0o600
        data = record["content"].encode("utf-8")
        if (record["mode"] != format(mode, "04o") or len(data) > LIMIT
                or preview.digest(data) != record["sha256"]):
            raise Error("Proposed configuration drift: " + rel)
        staged[rel] = (data, mode)
    return captured, staged


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_exclusive(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    sync_dir(path.parent)


def records(files):
    return {rel: {"sha256": preview.digest(data), "mode": format(mode, "04o")}
            for rel, (data, mode) in sorted(files.items())}


def capture(config, plan, bundle):
    """Create an isolated, previously nonexistent bundle; never overwrite."""
    config, bundle = safe_dir(config), Path(bundle)
    safe_dir(bundle.parent, private=True)
    if (bundle == config or config in bundle.parents or bundle in config.parents
            or bundle.name in ("", ".", "..")):
        raise Error("Bundle must be separate from live configuration")
    old, new = snapshot(config, plan)
    bundle.mkdir(mode=0o700)
    sync_dir(bundle.parent)
    for role, files in (("legacy", old), ("staged", new)):
        base = bundle / role
        base.mkdir(mode=0o700)
        sync_dir(bundle)
        for rel, (data, _) in files.items():
            path = base / rel
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # mkdir(parents=True) may use default mode for intermediates.
            for parent in path.parents:
                if parent == bundle:
                    break
                parent.chmod(0o700)
                sync_dir(parent.parent)
            write_exclusive(path, data)
    if snapshot(config, plan) != (old, new):
        raise Error("Configuration changed during capture; incomplete bundle retained")
    receipt = {"schema": 1, "adoption_preview_sha256": plan["plan_sha256"],
               "legacy": records(old), "staged": records(new)}
    receipt["receipt_sha256"] = core_build.canonical(receipt)
    write_exclusive(bundle / "receipt.json", json.dumps(receipt, sort_keys=True).encode())
    verify(bundle, receipt)
    return receipt


def verify(bundle, expected):
    bundle = safe_dir(bundle, private=True)
    raw, _ = read_file(bundle / "receipt.json", private=True)
    receipt = json.loads(raw)
    if receipt != expected or not isinstance(receipt, dict):
        raise Error("Configuration receipt mismatch")
    body = dict(receipt)
    digest = body.pop("receipt_sha256", None)
    if (set(body) != {"schema", "adoption_preview_sha256", "legacy", "staged"}
            or body["schema"] != 1 or digest != core_build.canonical(body)
            or not re.fullmatch(r"[0-9a-f]{64}", body["adoption_preview_sha256"])):
        raise Error("Invalid configuration receipt")
    wanted = {"receipt.json", "legacy", "staged"}
    for role, paths in (("legacy", OLD), ("staged", NEW)):
        if set(receipt[role]) != paths:
            raise Error("Configuration receipt path mismatch")
        for rel, entry in receipt[role].items():
            path = bundle / role / rel
            data, mode = read_file(path, private=True)
            if (mode != 0o600 or preview.digest(data) != entry["sha256"]
                    or not re.fullmatch(r"0[0-7]{3}", entry["mode"])):
                raise Error("Captured configuration mismatch: " + rel)
            wanted.add(str(path.relative_to(bundle)))
            wanted.update(str(p.relative_to(bundle)) for p in path.parents if bundle in p.parents)
    actual = set()
    for root, dirs, files in os.walk(bundle, followlinks=False):
        for name in dirs + files:
            p = Path(root) / name
            if p.is_symlink():
                raise Error("Unexpected symlink in configuration bundle")
            if p.is_dir():
                safe_dir(p, private=True)
            actual.add(str(p.relative_to(bundle)))
    if actual != wanted:
        raise Error("Unexpected configuration bundle entries")
    return receipt
