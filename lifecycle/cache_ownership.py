# SPDX-License-Identifier: GPL-3.0-only
"""M3.5 operation journal. Call only inside the canonical lifecycle lock.

A record identifies a resource; it is not by itself deletion authority.
The journal is outside all container mounts. Unknown or partially recorded
resources stay protected. No historical receipt is edited.
"""
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile

from lifecycle import core_build, execution_build as old, package_review

Error = core_build.BuildError
LABEL = "io.ai-contained.cache-operation"
DIRECTORY = "operations-v1"
IDENTITY = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
PREFIX = {"python-acquire": "stage-", "apt-acquire": "apt-stage-",
          "apt-resolve": "apt-resolve-", "python-build": "build-stage-",
          "apt-build": "build-stage-"}
MAX_OPERATIONS = 1024
PHASES = ("intent", "staged", "running", "returned", "published", "failed")
BOOT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class RunnerFailed(Error):
    """A synchronous Podman subprocess returned a nonzero exit status."""


def boot_id():
    value = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not BOOT.fullmatch(value):
        raise Error("Unable to establish current boot identity")
    return value


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def identity(path):
    old.private(path)
    info = path.lstat()
    return [info.st_dev, info.st_ino]


def image_identity(stage, expected, sync=False):
    fd = os.open(stage / "image-id", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > 256):
            raise Error("Unsafe retained image ID")
        image = stream.read(257).decode("ascii").strip().removeprefix("sha256:")
        if image != expected or not HASH.fullmatch(image):
            raise Error("Retained image ID differs from operation")
        if sync:
            os.fsync(stream.fileno())


def journal(root, create=False):
    old.private(root)
    path = root / DIRECTORY
    if create:
        old.private(path, create=True)
        fsync_dir(root)
    else:
        old.private(path)
    return path


def seal(body):
    return dict(body, record_sha256=core_build.canonical(body))


def validate(record, operation_id):
    fields = {"schema", "id", "kind", "phase", "plan_sha256", "stage",
              "stage_identity", "slot", "container", "candidate", "image_id",
              "record_sha256"}
    if not isinstance(record, dict) or type(record.get("schema")) is not int:
        raise Error("Invalid operation record fields")
    schema = record["schema"]
    if schema == 2:
        fields |= {"boot_id", "stage_cleanup"}
    if schema not in (1, 2) or set(record) != fields:
        raise Error("Invalid operation record fields")
    if schema == 2 and (not isinstance(record["boot_id"], str) or not BOOT.fullmatch(record["boot_id"])
                        or record["stage_cleanup"] not in ("none", "started", "done")):
        raise Error("Invalid operation cleanup metadata")
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    if record != seal(body):
        raise Error("Invalid operation record digest or schema")
    if not isinstance(operation_id, str) or not IDENTITY.fullmatch(operation_id) or record["id"] != operation_id:
        raise Error("Invalid operation identity")
    kind, phase = record["kind"], record["phase"]
    if kind not in PREFIX or phase not in PHASES:
        raise Error("Invalid operation kind or phase")
    if record["stage"] != PREFIX[kind] + operation_id:
        raise Error("Invalid operation stage")
    if not isinstance(record["plan_sha256"], str) or not HASH.fullmatch(record["plan_sha256"]):
        raise Error("Invalid operation plan identity")
    if phase == "intent":
        if record["stage_identity"] is not None:
            raise Error("Premature stage identity")
    elif (not isinstance(record["stage_identity"], list) or len(record["stage_identity"]) != 2
          or any(type(x) is not int or x < 0 for x in record["stage_identity"])
          or record["stage_identity"][1] == 0):
        raise Error("Invalid stage filesystem identity")
    if kind.endswith("-build"):
        candidate = record["candidate"]
        prefix = "pkg" if kind == "python-build" else "apt"
        if (not isinstance(record["slot"], str) or not HASH.fullmatch(record["slot"])
                or record["container"] is not None or not isinstance(candidate, str)
                or not re.fullmatch(r"localhost/ai-contained-execution:" + prefix + r"-v1-[0-9a-f]{24}", candidate)):
            raise Error("Invalid build resource identity")
        if phase == "published":
            if not isinstance(record["image_id"], str) or not HASH.fullmatch(record["image_id"]):
                raise Error("Invalid published image identity")
        elif record["image_id"] is not None:
            raise Error("Premature published image identity")
    else:
        slot = record["plan_sha256"] if kind.endswith("-acquire") else None
        if (record["slot"] != slot or record["container"] != "ai-contained-op-" + operation_id
                or record["candidate"] is not None or record["image_id"] is not None):
            raise Error("Invalid acquisition or resolution resource identity")
    if schema == 2 and record["stage_cleanup"] != "none":
        if phase == "intent" or (phase == "published" and not kind.endswith("-build")):
            raise Error("Invalid disposable-stage cleanup phase")
    return record


def read(path, operation_id):
    raw = old.regular(path, 32768)
    try:
        data = json.loads(raw, object_pairs_hook=package_review.unique_object,
                          parse_constant=lambda _: package_review.fail("Invalid operation JSON constant"))
        return validate(data, operation_id)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise Error("Invalid operation record") from None


def write(path, record, previous=None):
    # All writers hold the existing lifecycle lock. Never adopt an existing
    # operation or overwrite a record that changed unexpectedly.
    if previous is None:
        if os.path.lexists(path):
            raise Error("Operation identity already exists")
    elif read(path, previous["id"]) != previous:
        raise Error("Operation record changed")
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        fsync_dir(path.parent)
    finally:
        if os.path.lexists(tmp):
            tmp.unlink()


class Operation:
    def __init__(self, root, kind, plan):
        self.root = root
        self.directory = journal(root, create=True)
        operation_id = secrets.token_hex(16)
        build = kind.endswith("-build")
        digest = plan["plan_sha256"]
        self.record = seal({"schema": 2, "boot_id": boot_id(), "stage_cleanup": "none",
                            "id": operation_id, "kind": kind,
                            "phase": "intent", "plan_sha256": digest,
                            "stage": PREFIX[kind] + operation_id, "stage_identity": None,
                            "slot": plan["acquisition"]["plan_sha256"] if build else
                                    digest if kind.endswith("-acquire") else None,
                            "container": None if build else "ai-contained-op-" + operation_id,
                            "candidate": plan["candidate"] if build else None,
                            "image_id": None})
        validate(self.record, operation_id)
        self.path = self.directory / (operation_id + ".json")
        self.stage = root / self.record["stage"]
        self.cidfile = self.directory / (operation_id + ".cid")
        if os.path.lexists(self.stage) or os.path.lexists(self.cidfile):
            raise Error("Operation resource collision")
        # Publish and sync intent BEFORE creating the disposable stage.
        write(self.path, self.record)
        self.stage.mkdir(mode=0o700)
        fsync_dir(root)
        self.advance("staged", stage_identity=identity(self.stage))

    def advance(self, phase, **changes):
        if (self.record["phase"], phase) not in {
                ("intent", "staged"), ("staged", "running"), ("running", "returned"),
                ("running", "failed"), ("returned", "published")}:
            raise Error("Invalid operation transition")
        body = {k: v for k, v in self.record.items() if k != "record_sha256"}
        body.update(changes, phase=phase)
        updated = validate(seal(body), self.record["id"])
        write(self.path, updated, self.record)
        self.record = updated

    def run(self, runner, *args):
        if identity(self.stage) != self.record["stage_identity"]:
            raise Error("Operation stage identity changed")
        label = LABEL + "=" + self.record["id"]
        if args[0] == "run" and self.record["container"] is not None:
            if args[args.index("--name") + 1] != self.record["container"]:
                raise Error("Operation container name mismatch")
            args = (args[0], "--label", label, "--cidfile", str(self.cidfile), *args[1:])
        elif args[0] == "build" and self.record["candidate"] is not None:
            if args[args.index("--tag") + 1] != self.record["candidate"]:
                raise Error("Operation candidate name mismatch")
            args = (args[0], "--label", label, *args[1:])
        else:
            raise Error("Operation runner mismatch")
        self.advance("running")
        try:
            runner(*args)
        except RunnerFailed:
            self.advance("failed")
            raise
        self.advance("returned")

    def published(self, image=None):
        target = (self.root / self.record["slot"] if self.record["kind"].endswith("-acquire")
                  else self.stage)
        if identity(target) != self.record["stage_identity"]:
            raise Error("Published operation stage identity changed")
        if self.record["kind"].endswith("-build"):
            image_identity(self.stage, image, sync=True)
            fsync_dir(self.stage)
        self.advance("published", image_id=image)


def records(root, *, slot=None, operation_id=None, candidate=None, image_id=None,
            receipt_only=False):
    """Observe only the selected resources, or all for explicit inventory.

    Validate record headers before using their scope. A sealed record for a
    different slot need not have surviving disposable resources. Invalid or
    unreadable headers cannot establish scope and remain blockers in a slot
    scan. Exact-operation observation does not inspect unrelated records.
    Never infer deletion authority from scope alone.

    receipt_only is for non-destructive verification of completed evidence.
    Published records are validated as sealed metadata, not as live
    disposable resources. In particular st_dev can change across reboot
    (including Btrfs subvolumes). Actual receipts, archive bytes and image
    labels must be checked by the caller. Unfinished operations retain
    normal resource checks. Never use receipt-only rows to authorize deletion.
    """
    if slot is not None and (not isinstance(slot, str) or not HASH.fullmatch(slot)):
        raise Error("Invalid ownership slot scope")
    if operation_id is not None and (
            not isinstance(operation_id, str) or not IDENTITY.fullmatch(operation_id)
            or slot is not None or candidate is not None or image_id is not None):
        raise Error("Invalid ownership operation scope")
    if slot is None and (candidate is not None or image_id is not None):
        raise Error("Candidate scope requires a slot")
    if candidate is not None and (not isinstance(candidate, str) or not
            re.fullmatch(r"localhost/ai-contained-execution:(?:pkg|apt)-v1-[0-9a-f]{24}", candidate)):
        raise Error("Invalid ownership candidate scope")
    if image_id is not None and (not isinstance(image_id, str) or not HASH.fullmatch(image_id)):
        raise Error("Invalid ownership image scope")
    directory = root / DIRECTORY
    if not os.path.lexists(directory):
        return [], []
    journal(root)
    entries = []
    if operation_id is not None:
        # Direct lookup, with the same strict regular-file and identity checks.
        entries = [operation_id + ".json"]
    else:
        with os.scandir(directory) as iterator:
            for entry in iterator:
                if len(entries) >= MAX_OPERATIONS * 2:
                    raise Error("Operation journal exceeds entry limit")
                entries.append(entry.name)
    rows, blockers = [], []
    names = set(entries)
    for name in sorted(entries):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", name):
            if re.fullmatch(r"[0-9a-f]{32}\.cid", name) and name[:-4] + ".json" in names:
                continue
            blockers.append("Unrecognized operation journal entry; retained")
            continue
        operation_id = name[:-5]
        try:
            row = read(directory / name, operation_id)
            if slot is not None and not (
                    row["slot"] == slot
                    or candidate is not None and row["candidate"] == candidate
                    or image_id is not None and row["image_id"] == image_id):
                continue
            if receipt_only and row["phase"] == "published":
                rows.append(dict(row, observation="receipt-only", container_id=None,
                                 cleanup_eligible=False))
                continue
            stage = root / row["stage"]
            if row["phase"] == "published" and row["kind"].endswith("-acquire"):
                stage = root / row["slot"]
                if os.path.lexists(root / row["stage"]):
                    raise Error("Unexpected duplicate published stage")
            cid = directory / (operation_id + ".cid")
            container_id = None
            if os.path.lexists(cid):
                container_id = old.regular(cid, 128).decode("ascii").strip()
                if (row["container"] is None or not HASH.fullmatch(container_id)
                        or row["phase"] in ("intent", "staged")):
                    raise Error("Invalid operation container identity")
            state = "intent-only"
            cleanup = row.get("stage_cleanup", "none")
            if cleanup == "done":
                if os.path.lexists(stage):
                    raise Error("Cleaned stage path reappeared")
                state = "stage-cleaned"
            elif cleanup == "started" and not os.path.lexists(stage):
                state = "cleanup-pending"
            elif row["stage_identity"] is not None:
                if os.path.lexists(stage):
                    if identity(stage) != row["stage_identity"]:
                        raise Error("Operation stage identity changed")
                    state = "identity-matches"
                elif row["kind"].endswith("-acquire") and row["phase"] == "returned" and os.path.lexists(root / row["slot"]):
                    if identity(root / row["slot"]) != row["stage_identity"]:
                        raise Error("Interrupted publication identity changed")
                    state = "publication-pending"
                else:
                    raise Error("Operation stage missing")
            elif os.path.lexists(stage):
                state = "unbound-stage"
            if (row["phase"] == "published" and row["kind"].endswith("-build")
                    and cleanup == "none"):
                image_identity(stage, row["image_id"])
            result = dict(row, observation=state, container_id=container_id,
                          cleanup_eligible=False)
            rows.append(result)
            if row["phase"] != "published" and cleanup != "done":
                blockers.append("Unresolved owned operation: " + operation_id)
        except (OSError, Error, ValueError, TypeError, UnicodeError, RecursionError):
            blockers.append("Invalid operation record or resource: " + operation_id)
    return rows, blockers


def mark_stage_cleanup(root, row, state):
    """Persist cleanup intent/result, never advance a failed operation."""
    path = journal(root) / (row["id"] + ".json")
    previous = read(path, row["id"])
    if previous["record_sha256"] != row["record_sha256"]:
        raise Error("Operation changed before cleanup")
    if previous["schema"] != 2 or (previous["stage_cleanup"], state) not in {
            ("none", "started"), ("started", "done")}:
        raise Error("Invalid cleanup transition")
    body = {k: v for k, v in previous.items() if k != "record_sha256"}
    updated = validate(seal(dict(body, stage_cleanup=state)), row["id"])
    write(path, updated, previous)
    return updated
