# SPDX-License-Identifier: GPL-3.0-only
"""Approval-bound, local-only Core candidate builds (no deployment authority)."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat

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
                       **{"core/" + name: preview.digest(data) for name, data in files.items()}},
            "context": {name: preview.digest(data) for name, data in context.items()},
            "network": "none", "pull": "never", "deploy": False}
    # No tag from an operator or agent is accepted. A plan has one unique
    # candidate name; no existing tag may be replaced.
    body["candidate"] = "localhost/ai-contained-" + component + ":m3-" + canonical(body)[:24]
    body["plan_sha256"] = canonical(body)
    return body, context


def image_info(query, ref):
    fields = query("image", "inspect", "--format",
                   "{{.Id}} {{.Os}} {{.Architecture}} {{json .RepoDigests}}", ref).split(None, 3)
    if len(fields) != 4:
        raise BuildError("Unexpected image inspection output")
    return {"id": fields[0], "os": fields[1], "arch": fields[2],
            "repo_digests": json.loads(fields[3])}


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
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise BuildError("Unsafe build lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BuildError("Another lifecycle operation holds the lock") from None
        return os.fdopen(fd, "r+")
    except BaseException:
        os.close(fd)
        raise
