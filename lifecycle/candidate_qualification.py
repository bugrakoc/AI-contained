# SPDX-License-Identifier: GPL-3.0-only
"""Explicitly approved, isolated candidate smoke; no deployment authority."""
import json
from pathlib import Path
import secrets
import subprocess
import time

from lifecycle import cache_inventory, cache_ownership, candidate_review, core_build
from lifecycle import migration_diagnostics as diagnostic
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


def probe_hash():
    return preview.digest((ROOT / PROBE).read_bytes())


def plan(slot, root, podman, *, installation=None):
    if not isinstance(slot, str) or not package_review.HASH.fullmatch(slot):
        raise Error("Select an exact candidate slot digest")
    # A disposable smoke never touches deployment resources. Review only its
    # own receipt and local image; unrelated abandoned stages are not a gate.
    ops.private_root(root)
    summary = cache_inventory.acquisition(root / slot)
    if summary["build_record"] != "verified":
        raise Error("Selected slot has no verified completed build")
    operations, blockers = cache_ownership.records(
        root, slot=slot, candidate=summary["candidate"], image_id=summary["image_id"],
        receipt_only=True)
    if any(not b.startswith("Unresolved owned operation: ") for b in blockers):
        raise Error("Candidate ownership records invalid")
    if installation is None:
        _, base_config = candidate_review.reviewed_base(podman)
    else:
        from lifecycle import package_state
        package_state.portable_binding(installation)
        base_config = ops.image_config(podman, installation["base"]["image_id"])[0]
    ownership = candidate_review.inspect_candidate(summary, operations, podman, base_config)
    row = {"slot": slot, "ecosystem": summary["kind"], "image_id": summary["image_id"],
           "candidate": summary["candidate"], "build_plan_sha256": summary["build_plan_sha256"],
           "bundle_integrity": summary["bundle_integrity"], "ownership": ownership,
           "image_review": "local-identity-and-config-verified"}
    build = cache_inventory.record(root / slot / "build.json")
    acquisition = cache_inventory.record(root / slot / "acquisition.json")
    if (build["output_image_id"] != row["image_id"]
            or cache_inventory.checked_digest(build["plan"]) != row["build_plan_sha256"]
            or cache_inventory.checked_digest(acquisition["plan"]) != slot):
        raise Error("Candidate receipts changed during qualification planning")
    if acquisition["plan"].get("installation") != installation:
        raise Error("Candidate belongs to a different installation or Execution base")
    review = acquisition["plan"]["review"]
    if installation is not None and review["base"] != installation["base"]:
        raise Error("Candidate base differs from portable selection")
    request, locked = package_review.parse_review({"schema": 1, "request": review["request"],
                                                   "lock": review["lock"]})
    if request["ecosystem"] != row["ecosystem"]:
        raise Error("Candidate ecosystem changed")
    return ops.seal({"schema": 1, "operation": "disposable-candidate-smoke-v1",
                     "candidate": row, "lock": locked,
                     "probe_sha256": probe_hash(), "container_flags": list(FLAGS),
                     "scope": "Installed lock metadata, confinement and synthetic authenticated IPC only",
                     "deployment_changes": False, "activation_authorized": False,
                     "network": "none", "pull": "never", "timeout_seconds": 180})


def start(cid):
    try:
        result = subprocess.run(("podman", "--remote=false", "start", "--attach", cid),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise Error("Qualification runner unavailable or interrupted") from None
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


def remove(podman, exists, cid, name, image, identity):
    if not exists(cid):
        if exists(name):
            raise Error("Disposable container name still present")
        return
    state = inspect(podman, cid, name, image, identity)
    # Only a verified, isolated, uniquely owned disposable container.
    # No --volumes, no image deletion, no host path removal.
    if state["Running"] is True:
        podman("rm", "--force", cid)
    elif state["Running"] is False and state["Status"] in ("configured", "created", "exited", "stopped"):
        podman("rm", cid)
    else:
        raise Error("Disposable container state unverified")
    if exists(cid) or exists(name):
        raise Error("Disposable container removal unverified")


def run(current, podman, exists, ask, show, *, apply=False,
        interactive=False, lock=diagnostic.lock_runtime, runner=start,
        nonce=secrets.token_hex, clock=time.monotonic):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    with lock():
        reviewed = current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed, "QUALIFY", ask, show, interactive=interactive, clock=clock)
    with lock():
        if current() != reviewed:
            raise Error("Candidate qualification plan changed after approval")
        return smoke(reviewed, podman, exists, show, runner=runner, nonce=nonce)


def smoke(reviewed, podman, exists, show, *, runner=start, nonce=secrets.token_hex):
    """Run a fixed probe inside an already explicitly approved, locked operation."""
    identity = nonce(16)
    if not isinstance(identity, str) or len(identity) != 32 or any(c not in "0123456789abcdef" for c in identity):
        raise Error("Invalid qualification identity")
    name = PREFIX + identity
    if exists(name):
        raise Error("Disposable container name collision")
    script = (ROOT / PROBE).read_bytes()
    if preview.digest(script) != reviewed["probe_sha256"]:
        raise Error("Qualification probe changed")
    image = reviewed["candidate"]["image_id"]
    cid = None
    try:
        cid = podman("create", *FLAGS, "--name", name, "--label", LABEL + "=" + identity,
                     image, "-I", "-B", "-c", script.decode("utf-8"),
                     reviewed["candidate"]["ecosystem"], json.dumps(reviewed["lock"]))
        if not package_review.HASH.fullmatch(cid):
            cid = None
            raise Error("Disposable container identity unavailable")
        state = inspect(podman, cid, name, image, identity)
        if state["Status"] not in ("created", "configured") or state["Running"] is not False:
            raise Error("Disposable container is not safely stopped")
        code = runner(cid)
        state = inspect(podman, cid, name, image, identity)
        if (state["Status"] not in ("exited", "stopped") or state["Running"] is not False
                or type(state["ExitCode"]) is not int or state["ExitCode"] != code):
            raise Error("Disposable probe completion unverified")
    except BaseException as error:
        try:
            if cid is not None:
                remove(podman, exists, cid, name, image, identity)
            elif exists(name):
                raise Error("Unknown disposable container identity")
        except BaseException:
            diagnostic.note(error, "Disposable cleanup unverified: " + name +
                            "; inspect manually; no recovery journal blocks a fresh retry")
        raise
    try:
        remove(podman, exists, cid, name, image, identity)
    except BaseException as error:
        diagnostic.note(error, "Disposable cleanup unverified: " + name + "; inspect manually")
        raise
    show({"schema": 1, "operation": "disposable-candidate-smoke",
          "image_id": image, "build_plan_sha256": reviewed["candidate"]["build_plan_sha256"],
          "container_id": cid, "container_removed": True,
          "outcome": "passed" if code == 0 else "failed",
          "scope": reviewed["scope"], "runtime_validated": False,
          "activation_authorized": False, "independent_attestation": False})
    return 0 if code == 0 else 1
