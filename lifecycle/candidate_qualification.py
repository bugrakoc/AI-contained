# SPDX-License-Identifier: GPL-3.0-only
"""Explicitly approved, isolated candidate smoke; no deployment authority."""
import json
import os
from pathlib import Path
import secrets
import subprocess

from lifecycle import cache_inventory, candidate_review, core_build, migration_config as cfg
from lifecycle import migration_diagnostics as diagnostic, migration_registry as registry
from lifecycle import package_operations as ops, package_review, preview

Error = core_build.BuildError
ROOT = Path(__file__).resolve().parent.parent
LABEL = "io.ai-contained.qualification"
PREFIX = "ai-contained-qualify-"
FLAGS = ("--pull=never", "--network=none", "--read-only", "--image-volume=ignore",
         "--cap-drop=all", "--security-opt=no-new-privileges", "--http-proxy=false",
         "--env-host=false", "--user=1001:0", "--init", "--memory=2g",
         "--memory-swap=2g", "--pids-limit=128", "--pid=private", "--ipc=private",
         "--uts=private", "--cgroupns=private", "--restart=no", "--no-healthcheck", "--log-driver=none",
         "--tmpfs", "/home/user:rw,nosuid,nodev,noexec,size=256m,mode=1777",
         "--entrypoint", "python")
PROBE = "lifecycle/candidate_probe.py"


def source_hashes():
    return {p: preview.digest((ROOT / p).read_bytes()) for p in (
        PROBE, "lifecycle/candidate_qualification.py", "lifecycle/candidate_review.py",
        "ai-contained", "lifecycle/cache_inventory.py", "lifecycle/cache_ownership.py",
        "lifecycle/package_operations.py", "lifecycle/package_review.py",
        "lifecycle/package_state.py", "lifecycle/build_evidence.py", "lifecycle/core_build.py",
        "lifecycle/migration_config.py", "lifecycle/migration_registry.py",
        "lifecycle/migration_status.py", "lifecycle/migration_diagnostics.py", "lifecycle/preview.py")}


def plan(slot, root, legacy_root, observed, query, podman):
    if not isinstance(slot, str) or not package_review.HASH.fullmatch(slot):
        raise Error("Select an exact candidate slot digest")
    report = candidate_review.report(root, legacy_root, observed, query, podman)
    matches = [row for row in report["candidates"] if row["slot"] == slot]
    if report["blockers"] or len(matches) != 1:
        raise Error("Candidate review blocked or selected slot unavailable; inspect candidates")
    row = matches[0]
    if row["image_review"] != "local-identity-and-config-verified":
        raise Error("Candidate review not verified")
    build = cache_inventory.record(root / slot / "build.json")
    acquisition = cache_inventory.record(root / slot / "acquisition.json")
    if (build["output_image_id"] != row["image_id"]
            or cache_inventory.checked_digest(build["plan"]) != row["build_plan_sha256"]
            or cache_inventory.checked_digest(acquisition["plan"]) != slot):
        raise Error("Candidate receipts changed during qualification planning")
    review = acquisition["plan"]["review"]
    request, locked = package_review.parse_review({"schema": 1, "request": review["request"],
                                                   "lock": review["lock"]})
    if request["ecosystem"] != row["ecosystem"]:
        raise Error("Candidate ecosystem changed")
    return ops.seal({"schema": 1, "operation": "disposable-candidate-smoke-v1",
                     "candidate": row, "deployment_state": report["deployment_state"],
                     "transaction": report["transaction"], "lock": locked,
                     "build_receipt_sha256": core_build.canonical(build),
                     "acquisition_receipt_sha256": core_build.canonical(acquisition),
                     "sources": source_hashes(), "container_flags": list(FLAGS),
                     "scope": "Installed lock metadata, confinement and synthetic authenticated IPC only",
                     "deployment_changes": False, "activation_authorized": False,
                     "network": "none", "pull": "never", "timeout_seconds": 180})


def start(cid):
    try:
        result = subprocess.run(("podman", "--remote=false", "start", "--attach", cid),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise Error("Qualification runner unavailable or interrupted; retain exact attempt") from None
    return result.returncode


def inspect(podman, cid, name, image, identity):
    if not package_review.HASH.fullmatch(cid):
        raise Error("Invalid disposable container identity")
    raw = podman("container", "inspect", cid)
    if len(raw) > 1024 * 1024:
        raise Error("Oversized container inspection")
    data = json.loads(raw, object_pairs_hook=package_review.unique_object)
    if not isinstance(data, list) or len(data) != 1:
        raise Error("Unexpected disposable container inspection")
    item = data[0]
    host = item["HostConfig"]
    config = item["Config"]
    if (item["Id"] != cid or item["Name"] != name
            or preview.normalize_id(item["Image"]) != image
            or config["Labels"].get(LABEL) != identity
            or config["User"] != "1001:0"):
        raise Error("Disposable container identity differs")
    mounts = item["Mounts"] or []
    if (not isinstance(mounts, list)
            or any(m.get("Type") != "tmpfs" or m.get("Destination") not in
                   ("/home/user", "/tmp", "/run", "/var/tmp") for m in mounts)
            or host.get("Binds") or host.get("Devices") or host.get("DeviceRequests")
            or host.get("PortBindings") or host.get("VolumesFrom")
            or host.get("Memory") != 2 * 1024**3 or host.get("MemorySwap") != 2 * 1024**3
            or host.get("PidsLimit") != 128
            or (host.get("RestartPolicy") or {}).get("Name") not in ("", "no")
            or host.get("PublishAllPorts")
            or set((host.get("Tmpfs") or {})) - {"/home/user", "/tmp", "/run", "/var/tmp"}
            or host["NetworkMode"] != "none" or host["Privileged"] is not False
            or host["ReadonlyRootfs"] is not True
            or "no-new-privileges" not in (host["SecurityOpt"] or [])
            or any("unconfined" in opt or opt == "label=disable" for opt in (host["SecurityOpt"] or []))
            or any(host.get(k) == "host" for k in ("PidMode", "IpcMode", "UTSMode", "UsernsMode"))
            or not item.get("ProcessLabel") or "container_t:" not in item["ProcessLabel"]):
        raise Error("Disposable container isolation differs; do not start")
    if item.get("EffectiveCaps") not in (None, []) or item.get("BoundingCaps") not in (None, []):
        raise Error("Unexpected disposable container capabilities")
    return item["State"]


def verify_history(root, exists):
    cfg.safe_dir(root.parent, private=True)
    if not os.path.lexists(root):
        return
    cfg.safe_dir(root, private=True)
    # Incomplete attempts are retained, not replayed or overwritten.
    with os.scandir(root) as entries:
        for i, entry in enumerate(entries):
            if i >= 1024:
                raise Error("Qualification journal exceeds limit")
            if not registry.ID.fullmatch(entry.name):
                raise Error("Unknown qualification journal entry")
            directory = cfg.safe_dir(root / entry.name, private=True)
            if not os.path.lexists(directory / "terminal.json"):
                raise Error("Unresolved qualification attempt: " + entry.name)
            if {p.name for p in directory.iterdir()} != {"intent.json", "container.json", "terminal.json"}:
                raise Error("Unexpected qualification journal layout")
            terminal = registry.read(directory / "terminal.json")
            intent = registry.read(directory / "intent.json")
            container = registry.read(directory / "container.json")
            if (set(intent) != {"schema", "attempt", "container", "plan"}
                    or type(intent["schema"]) is not int or intent["schema"] != 1
                    or intent["attempt"] != entry.name or intent["container"] != PREFIX + entry.name
                    or set(container) != {"schema", "attempt", "id"}
                    or type(container["schema"]) is not int or container["schema"] != 1
                    or container["attempt"] != entry.name
                    or not isinstance(container["id"], str) or not package_review.HASH.fullmatch(container["id"])):
                raise Error("Unverified qualification intent or container record")
            plan = intent["plan"]
            cache_inventory.checked_digest(plan)
            expected = terminal_record(entry.name, plan, container["id"], terminal.get("outcome"))
            if terminal != expected:
                raise Error("Unverified qualification terminal record")
            if exists(container["id"]) or exists(intent["container"]):
                raise Error("Recorded disposable container still present")


def terminal_record(identity, plan, cid, outcome):
    if outcome not in ("passed", "failed"):
        raise Error("Invalid qualification outcome")
    receipt = {"schema": 1, "attempt": identity, "plan_sha256": plan["plan_sha256"],
               "image_id": plan["candidate"]["image_id"],
               "build_plan_sha256": plan["candidate"]["build_plan_sha256"],
               "container_id": cid, "container_removed": True,
               "outcome": outcome, "scope": plan["scope"], "runtime_validated": False,
               "activation_authorized": False, "independent_attestation": False}
    receipt["receipt_sha256"] = core_build.canonical(receipt)
    return receipt


def prepare_directory(root, identity, exists):
    verify_history(root, exists)
    if not os.path.lexists(root):
        root.mkdir(mode=0o700)
        cfg.sync_dir(root.parent)
    cfg.safe_dir(root, private=True)
    directory = root / identity
    directory.mkdir(mode=0o700)
    cfg.sync_dir(root)
    return directory


def run(current, journal_root, podman, exists, ask, show, *, apply=False,
        interactive=False, lock=diagnostic.lock_runtime, runner=start,
        nonce=secrets.token_hex):
    with lock():
        verify_history(journal_root, exists)
        reviewed = current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed, "QUALIFY-CANDIDATE", ask, show, interactive=interactive)
    with lock():
        if current() != reviewed:
            raise Error("Candidate qualification plan changed after approval")
        identity = nonce(16)
        if not registry.ID.fullmatch(identity):
            raise Error("Invalid qualification attempt identity")
        name = PREFIX + identity
        if exists(name):
            raise Error("Disposable container name collision")
        script = (ROOT / PROBE).read_bytes()
        if preview.digest(script) != reviewed["sources"][PROBE]:
            raise Error("Qualification probe changed")
        directory = prepare_directory(journal_root, identity, exists)
        registry.write(directory / "intent.json", {"schema": 1, "attempt": identity,
                                                     "container": name, "plan": reviewed})
        image = reviewed["candidate"]["image_id"]
        try:
            cid = podman("create", *FLAGS, "--name", name, "--label", LABEL + "=" + identity,
                         image, "-I", "-B", "-c", script.decode("utf-8"),
                         reviewed["candidate"]["ecosystem"], json.dumps(reviewed["lock"]))
            if not package_review.HASH.fullmatch(cid):
                raise Error("Disposable container identity unavailable")
            registry.write(directory / "container.json", {"schema": 1, "attempt": identity, "id": cid})
            state = inspect(podman, cid, name, image, identity)
            if state["Status"] not in ("created", "configured") or state["Running"] is not False:
                raise Error("Disposable container is not safely stopped")
            # No start if the candidate or deployment changed during creation.
            if current() != reviewed:
                raise Error("Qualification inputs changed before start")
            code = runner(cid)
            state = inspect(podman, cid, name, image, identity)
            if (state["Status"] not in ("exited", "stopped") or state["Running"] is not False
                    or type(state["ExitCode"]) is not int or state["ExitCode"] != code):
                raise Error("Disposable probe completion unverified")
            # Exact nonforced removal, no volumes/images/pruning.
            podman("rm", cid)
            if exists(cid) or exists(name):
                raise Error("Disposable container removal unverified")
            if current() != reviewed:
                raise Error("Qualification inputs changed after probe")
            receipt = terminal_record(identity, reviewed, cid, "passed" if code == 0 else "failed")
            registry.write(directory / "terminal.json", receipt)
            show(receipt)
            return 0 if code == 0 else 1
        except BaseException as error:
            diagnostic.note(error, "Qualification attempt retained: " + identity +
                            "; no automatic recovery or forced removal")
            raise
