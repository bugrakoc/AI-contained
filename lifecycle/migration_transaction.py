# SPDX-License-Identifier: GPL-3.0-only
"""Migration transaction protocol. No production mutation adapter exists."""
import json
import os
from pathlib import Path
import stat
import tempfile
from lifecycle import core_build, preview

OLD = ("ai-contained-m2.target", "ai-contained-m1.target",
       "ai-contained-m2-webui.service", "ai-contained-m2-execution.service",
       "ai-contained-m1-inference.service", "ai-contained-m2-ipc.service",
       "ai-contained-m1-webui.service")
NEW = ("ai-contained.target", "ai-contained-webui.service",
       "ai-contained-execution.service", "ai-contained-inference.service",
       "ai-contained-ipc.service")
KEEP = "ai-contained-m1-network.service"
STEPS = ("capture_configuration", "fence_legacy", "stop_legacy",
         "verify_quiescent", "backup_writable", "verify_disposable_restore",
         "install_fenced_configuration", "verify_effective_units",
         "unfence_new", "start_new", "validate_new")
# No rollback is automatic. Once new services are unfenced, an external start may modify writable data.
# Even a failed start can mutate a database.
DATA_RISK = STEPS.index("unfence_new")


def digest_record(record):
    body = dict(record)
    body.pop("plan_sha256", None)
    return core_build.canonical(body)


def proposal(adoption, preflight, backup):
    if (preflight["preview_sha256"] != adoption["plan_sha256"]
            or digest_record(adoption) != adoption["plan_sha256"]):
        raise core_build.BuildError("Adoption plan digest mismatch")
    blockers = sorted(set(preflight["blockers"] + backup["blockers"]))
    if not blockers and (backup["adoption_preview_sha256"] != adoption["plan_sha256"]
                         or digest_record(backup) != backup["plan_sha256"]):
        raise core_build.BuildError("Backup plan digest mismatch")
    data = {
        "schema": 1, "operation": "migration-transaction-preview",
        "apply_allowed": False, "adoption_preview_sha256": adoption["plan_sha256"],
        "preflight_sha256": core_build.canonical(preflight),
        "backup_preview_sha256": backup.get("plan_sha256"),
        "legacy_fence_units": list(OLD), "new_fence_units": list(NEW),
        "keep_network_unit": KEEP,
        "steps": list(STEPS),
        "configuration_hashes": {k: v["sha256"] for k, v in adoption["files"].items()},
        "rollback_policy": {
            "before_new_unfence": "Verify no new consumers; restore old config/fences; restart legacy only after checks.",
            "after_new_unfence_attempt": "Fence and stop new services; require explicit data reconciliation or verified backup restoration before legacy restart.",
            "interrupted_step": "Inspect and reconcile actual state; never infer completion or replay automatically.",
        },
        "preliminary_blockers": blockers,
        "remaining_gates": ["Production backup and restore adapters", "Persistent fencing and native systemd validation",
                            "Durable provenance and explicit approval binding", "Failure injection and controlled migration"],
    }
    data["plan_sha256"] = digest_record(data)
    return data


def validate_state(state, plan_digest):
    if not isinstance(state, dict) or set(state) != {"schema", "plan_sha256", "completed", "pending"}:
        raise core_build.BuildError("Invalid transaction record")
    if state["schema"] != 1 or state["plan_sha256"] != plan_digest or not preview.ID.fullmatch(plan_digest):
        raise core_build.BuildError("Transaction plan mismatch")
    completed = state["completed"]
    if not isinstance(completed, list) or completed != list(STEPS[:len(completed)]):
        raise core_build.BuildError("Invalid transaction step order")
    pending = state["pending"]
    if pending is not None and (len(completed) >= len(STEPS) or pending != STEPS[len(completed)]):
        raise core_build.BuildError("Invalid pending step")
    return state


def recovery_class(state):
    count = len(state["completed"])
    if state["pending"] is not None:
        return "manual-reconciliation-required"
    if count == len(STEPS):
        return "validation-recorded-operator-acceptance-required"
    if count > DATA_RISK:
        return "new-writes-possible"
    return "before-new-start"


def _private_directory(root):
    info = root.lstat()
    if (root.resolve() != root or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise core_build.BuildError("Unsafe transaction directory")


def _sync_directory(root):
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read(root):
    _private_directory(root)
    fd = os.open(root / "journal.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 65536):
            raise core_build.BuildError("Unsafe transaction journal")
        try:
            return json.loads(stream.read(65537))
        except (ValueError, UnicodeError) as exc:
            raise core_build.BuildError("Malformed forward transaction journal; inspect without mutation") from exc


def _write(root, state, initial=False):
    _private_directory(root)
    fd, name = tempfile.mkstemp(prefix=".journal-", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        target = root / "journal.json"
        if initial:
            # Exclusive publication, no overwrite.
            os.link(name, target)
            os.unlink(name)
        else:
            _read(root)
            os.replace(name, target)
        _sync_directory(root)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


class Journal:
    """Internal protocol, called only while the caller holds lifecycle lock.

    The current CLI does not expose journal creation or execution. Tests use
    private synthetic directories and mock callbacks, not real services.
    """
    def __init__(self, root, plan_digest):
        self.root = Path(root)
        self.plan_digest = plan_digest

    def initialize(self):
        state = {"schema": 1, "plan_sha256": self.plan_digest, "completed": [], "pending": None}
        validate_state(state, self.plan_digest)
        _write(self.root, state, initial=True)
        return state

    def read(self):
        return validate_state(_read(self.root), self.plan_digest)

    def reconcile_pending(self, step, observed, verify):
        # Only caller with lock and durable reconciliation intent may use.
        # Never invoke or replay the pending mutation.
        state = self.read()
        if step not in ("stop_legacy", "backup_writable", "verify_effective_units") or state != observed or state["pending"] != step:
            raise core_build.BuildError("Pending reconciliation mismatch")
        if verify() is not True or self.read() != state:
            raise core_build.BuildError("Reconciled step postcondition not verified")
        state["completed"].append(step)
        state["pending"] = None
        _write(self.root, state)
        return state

    def advance(self, step, operation, verify):
        state = self.read()
        count = len(state["completed"])
        if state["pending"] is not None:
            raise core_build.BuildError("Interrupted transaction requires manual reconciliation")
        if count >= len(STEPS) or step != STEPS[count]:
            raise core_build.BuildError("Unexpected transaction step")
        # Persist intent before invoking any mutation. Exceptions, interrupts
        # and failed postconditions leave the intent unresolved.
        state["pending"] = step
        _write(self.root, state)
        operation()
        if verify() is not True:
            raise core_build.BuildError("Transaction postcondition not verified")
        if self.read() != state:
            raise core_build.BuildError("Journal changed during operation")
        state["completed"].append(step)
        state["pending"] = None
        _write(self.root, state)
        return state
