# SPDX-License-Identifier: GPL-3.0-only
"""Approval-bound, local-only Core candidate builds (no deployment authority)."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from lifecycle import preview

ROOT = preview.ROOT
CORE = ("inference", "webui")
PINS = {
    "inference": "docker.io/openwebui/open-webui@sha256:fd46d1d97c6b71d23de366735607f4bdfd0278d69e1bdf588bbd44a00cdbf36a",
    "webui": "docker.io/openwebui/open-webui@sha256:e0dc5a8bf5c71cadf339d1e7b9408b357da75fb2854f82cad57a1609fadf2a22",
}
INPUTS = {
    "inference": ("supervisor.py", "inference_proxy.py", "health.py", "gpu_policy.py"),
    "webui": ("webui_start.py", "execution_webui_start.py", "execution_relay.py",
              "execution_guard.py", "execution_paths.py", "execution_response_policy.py",
              "execution_limits.py", "execution_http_policy.py", "execution_config_policy.py",
              "execution_optional.py", "execution_schema_policy.py", "execution_openapi_reviewed.json"),
}


class BuildError(ValueError):
    pass


def canonical(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def snapshot(component):
    if component not in CORE:
        raise BuildError("Unsupported Core component")
    first = "Containerfile." + component
    second = first + "-m2"
    names = (first, second, *INPUTS[component])
    files = {name: (ROOT / "core" / name).read_bytes() for name in names}
    # Compose the two reviewed recipes without a mutable intermediate tag.
    # Keep the original M1 environment and the R2 entrypoint/policy layer.
    prefix = b"ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\n"
    if files[first].count(prefix) != 1 or files[second].count(prefix) != 1:
        raise BuildError("Unexpected Core recipe base declarations")
    recipe = (files[first].replace(prefix, b"ARG BASE_IMAGE\nFROM ${BASE_IMAGE} AS core_base\n")
              + b"\n" + files[second].replace(prefix, b"FROM core_base\n"))
    context = {name: files[name] for name in INPUTS[component]}
    context["Containerfile"] = recipe
    return files, context


def local_base(component, inspect):
    ref = PINS[component]
    raw = inspect(ref)
    if not isinstance(raw, dict) or set(raw) != {"id", "os", "arch", "repo_digests"}:
        raise BuildError("Malformed base image inspection")
    image = preview.normalize_id(raw["id"])
    if (raw["os"], raw["arch"]) != ("linux", "amd64"):
        raise BuildError("Base platform must be linux/amd64")
    if not isinstance(raw["repo_digests"], list) or ref not in raw["repo_digests"]:
        raise BuildError("Pinned digest not recorded on local base: " + component)
    by_id = inspect(image)
    if by_id != raw:
        raise BuildError("Local base identity changed: " + component)
    return {"reference": ref, "id": image, "platform": "linux/amd64"}


def prepare(component, inspect):
    lock = (ROOT / "core/upstream.lock").read_bytes()
    refs = [line for line in lock.decode().splitlines() if line and not line.startswith("#")]
    if refs != list(PINS.values()):
        raise BuildError("Upstream lock differs from reviewed Core pins")
    files, context = snapshot(component)
    body = {"schema": 1, "operation": "offline-core-build", "component": component,
            "base": local_base(component, inspect),
            "inputs": {"core/upstream.lock": preview.digest(lock),
                       **{"core/" + name: preview.digest(data) for name, data in files.items()},
                       "lifecycle/core_build.py": preview.digest(Path(__file__).read_bytes()),
                       "ai-contained": preview.digest((ROOT / "ai-contained").read_bytes())},
            "context": {name: preview.digest(data) for name, data in context.items()},
            "network": "none", "pull": "never", "deploy": False}
    # No tag from an operator or agent is accepted. A plan has one unique
    # candidate name; no existing tag may be replaced.
    body["candidate"] = "localhost/ai-contained-" + component + ":m3-" + canonical(body)[:24]
    body["plan_sha256"] = canonical(body)
    return body, context


def verify_plan(plan, component, inspect):
    current, context = prepare(component, inspect)
    if current != plan:
        raise BuildError("Build inputs changed; review a new plan")
    return context


def authorize(plans, answer):
    expected = "BUILD " + canonical(plans)
    if answer != expected:
        raise BuildError("Build not authorized; no build performed")


def image_info(query, ref):
    fields = query("image", "inspect", "--format",
                   "{{.Id}} {{.Os}} {{.Architecture}} {{json .RepoDigests}}", ref).split(None, 3)
    if len(fields) != 4:
        raise BuildError("Unexpected image inspection output")
    return {"id": fields[0], "os": fields[1], "arch": fields[2],
            "repo_digests": json.loads(fields[3])}


def build_one(plan, context, inspect, exists, execute):
    if exists(plan["candidate"]):
        raise BuildError("Candidate tag already exists; refusing overwrite")
    if {name: preview.digest(data) for name, data in context.items()} != plan["context"]:
        raise BuildError("Staged context differs from approved plan")
    if local_base(plan["component"], inspect) != plan["base"]:
        raise BuildError("Local base changed before build")
    with tempfile.TemporaryDirectory(prefix="ai-contained-core-build-") as directory:
        root = Path(directory)
        stage = root / "context"
        stage.mkdir(mode=0o700)
        for name, data in context.items():
            if name not in ("Containerfile", *INPUTS[plan["component"]]):
                raise BuildError("Unexpected staged filename")
            (stage / name).write_bytes(data)
        iid = root / "image-id"
        # The build context contains only approved files, not the repository,
        # home directory, credentials, models or persistent workspace.
        execute("build", "--pull=never", "--network=none", "--http-proxy=false",
                "--no-cache", "--layers=false", "--rm=true", "--force-rm=true",
                "--platform", "linux/amd64", "--iidfile", str(iid),
                "--build-arg", "BASE_IMAGE=" + plan["base"]["id"],
                "--label", "io.ai-contained.component=" + plan["component"],
                "--label", "io.ai-contained.build-plan=" + plan["plan_sha256"],
                "--tag", plan["candidate"], "--file", str(stage / "Containerfile"), str(stage))
        result_id = preview.normalize_id(iid.read_text().strip())
        found = inspect(plan["candidate"])
        if (preview.normalize_id(found["id"]), found["os"], found["arch"]) != (
                result_id, "linux", "amd64") or inspect(result_id) != found:
            raise BuildError("Build output identity mismatch")
        if local_base(plan["component"], inspect) != plan["base"]:
            raise BuildError("Base identity changed during build")
    return {"schema": 1, "kind": "local-controlled-build-record", "plan": plan,
            "output_image_id": result_id, "platform": "linux/amd64",
            "runtime_validated": False, "independent_attestation": False,
            "deployment_authorized": False}


def lock_runtime():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime or not Path(runtime).is_absolute():
        raise BuildError("Private XDG_RUNTIME_DIR required")
    info = Path(runtime).lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise BuildError("Unsafe runtime directory")
    fd = os.open(Path(runtime) / "ai-contained-build.lock",
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise BuildError("Unsafe build lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return os.fdopen(fd, "r+")
    except BaseException:
        os.close(fd)
        raise


def execute_podman(*args):
    # No shell, no untrusted command parameters, no secret values in output.
    # Stream only a generic error here; reviewed build diagnostics may be
    # collected separately if needed. No automatic image or global pruning.
    result = subprocess.run(("podman", "--remote=false", *args),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, check=False, timeout=1200)
    if result.returncode:
        raise BuildError("Offline Podman build failed; inspect owned candidate artifacts before retry")


def run_build(components, inspect, exists, execute, read_answer, show, plan_only=False):
    plans = [prepare(c, inspect)[0] for c in components]
    if len({p["base"]["id"] for p in plans}) != len(plans):
        raise BuildError("Core bases must be distinct")
    for plan in plans:
        if exists(plan["candidate"]):
            raise BuildError("Candidate tag already exists: " + plan["candidate"])
    report = {"plans": plans, "approval_phrase": "BUILD " + canonical(plans),
              "no_downloads": True, "no_deployment_changes": True}
    show(report)
    if plan_only:
        return
    authorize(plans, read_answer())
    # Lock and regenerate plans after human confirmation. No saved approval
    # token, no blanket --yes and no noninteractive execution in this stage.
    with lock_runtime():
        contexts = [verify_plan(p, c, inspect) for p, c in zip(plans, components)]
        if any(exists(p["candidate"]) for p in plans):
            raise BuildError("Candidate tag collision after approval")
        for plan, context in zip(plans, contexts):
            show(build_one(plan, context, inspect, exists, execute))
