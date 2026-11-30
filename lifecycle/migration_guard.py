# SPDX-License-Identifier: GPL-3.0-only
"""Internal persistent guard adapter; no production CLI invokes mutations.

Caller must hold the lifecycle lock, persist journal intent, verify unit
sources and ensure the new units are absent before initial installation.
Assertions are cooperative startup fences, not a same-UID security boundary.
"""
import os
from pathlib import Path
import tempfile
from lifecycle import migration_config as cfg, migration_storage as storage
from lifecycle import migration_transaction as tx

Error = cfg.Error
ROLES = {"legacy": tx.OLD, "new": tx.NEW}


def selector_path(config):
    return config / "ai-contained/m3-deployment"


def guard_bytes(config, role):
    return ("[Unit]\nAssertPathExists=" +
            str(selector_path(config) / "active" / (role + ".permit")) + "\n").encode()


def guard_path(config, unit):
    return config / "systemd/user" / (unit + ".d") / storage.GUARD


def publish(path, data):
    """Publish complete private bytes exclusively, then sync directory."""
    cfg.safe_dir(path.parent, private=True)
    fd, name = tempfile.mkstemp(prefix=".guard-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.link(name, path)
        os.unlink(name)
        cfg.sync_dir(path.parent)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def _selector_state(config):
    root = cfg.safe_dir(selector_path(config), private=True)
    names = {p.name for p in root.iterdir()}
    if names not in ({"legacy", "new"}, {"legacy", "new", "active"}):
        raise Error("Unexpected selector entries; reconciliation required")
    for role in ROLES:
        directory = cfg.safe_dir(root / role, private=True)
        permit = directory / (role + ".permit")
        if {p.name for p in directory.iterdir()} != {permit.name}:
            raise Error("Unexpected permit inventory")
        if cfg.read_file(permit, private=True) != (b"", 0o600):
            raise Error("Invalid deployment permit")
    active = root / "active"
    if "active" not in names:
        return None
    if not active.is_symlink() or active.lstat().st_uid != os.getuid():
        raise Error("Invalid deployment selector")
    role = os.readlink(active)
    if role not in ROLES:
        raise Error("Unknown deployment selector role")
    return role


def verify(config):
    config = cfg.safe_dir(config)
    role = _selector_state(config)
    for name, units in ROLES.items():
        for unit in units:
            path = guard_path(config, unit)
            cfg.safe_dir(path.parent, private=True)
            if {p.name for p in path.parent.iterdir()} != {path.name}:
                raise Error("Unexpected guard directory entries: " + unit)
            if cfg.read_file(path, private=True) != (guard_bytes(config, name), 0o600):
                raise Error("Guard drift: " + unit)
    return role


def install(config, reviewed):
    """Install initial guards with only the existing legacy role permitted.

    Deliberately no automatic reload, stop or cleanup. A failed publication
    leaves journaled partial state for reconciliation, never silent retries.
    """
    config = cfg.safe_dir(config)
    current = storage.guard_preview(config)
    if current != reviewed or current["blockers"]:
        raise Error("Guard preview changed or blocked")
    root = selector_path(config)
    root.mkdir(mode=0o700)
    cfg.sync_dir(root.parent)
    for role in ROLES:
        directory = root / role
        directory.mkdir(mode=0o700)
        cfg.sync_dir(root)
        publish(directory / (role + ".permit"), b"")
    # The new role is not authorized, including during partial publication.
    (root / "active").symlink_to("legacy")
    cfg.sync_dir(root)
    for role, units in ROLES.items():
        for unit in units:
            path = guard_path(config, unit)
            path.parent.mkdir(mode=0o700)
            cfg.sync_dir(path.parent.parent)
            publish(path, guard_bytes(config, role))
    if verify(config) != "legacy":
        raise Error("Initial guard verification failed")


def verify_loaded(config, query, units):
    """Check exact guard path is loaded; caller must also inspect full policy."""
    verify(config)
    if not set(units) <= set(tx.OLD + tx.NEW):
        raise Error("Unknown guarded unit")
    for unit in units:
        if query("show", unit, "-p", "LoadState", "--value") != "loaded":
            raise Error("Guarded unit not loaded: " + unit)
        paths = query("show", unit, "-p", "DropInPaths", "--value").split()
        if str(guard_path(config, unit)) not in paths:
            raise Error("Guard not loaded: " + unit)
        if query("show", unit, "-p", "NeedDaemonReload", "--value") != "no":
            raise Error("Guarded unit requires reload: " + unit)
    return True


def block_all(config):
    """Remove authorization; does not stop services or cancel queued jobs."""
    config = cfg.safe_dir(config)
    current = verify(config)
    if current is not None:
        active = selector_path(config) / "active"
        active.unlink()
        cfg.sync_dir(active.parent)
    if verify(config) is not None:
        raise Error("Both roles were not blocked")


def permit(config, role, verify_quiescent):
    """Only from blocked state, after caller verifies loaded fences and
    quiescence for BOTH deployments, including jobs and volume consumers.
    No automatic startup. Caller must keep lock and record intent first.
    """
    config = cfg.safe_dir(config)
    if role not in ROLES or verify(config) is not None:
        raise Error("Role change requires both roles blocked")
    if verify_quiescent() is not True or verify(config) is not None:
        raise Error("Quiescence or guard verification failed")
    active = selector_path(config) / "active"
    # Exclusive creation: do not replace an unexpected selector.
    active.symlink_to(role)
    cfg.sync_dir(active.parent)
    if verify(config) != role:
        raise Error("Deployment selector verification failed")
