# SPDX-License-Identifier: GPL-3.0-only
"""Read-only M3.2 image inventory and deterministic configuration preview."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = Path(__file__).resolve().parent / "templates"
COMPONENTS = ("inference", "webui", "execution")
DEFAULT_REFS = {
    "inference": "localhost/ai-contained-inference:m2-r2-candidate",
    "webui": "localhost/ai-contained-webui:m2-r2-candidate",
    "execution": "localhost/ai-contained-execution:m2-candidate",
}
ID = re.compile(r"(?:sha256:)?([0-9a-f]{64})")
REF = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/@-]{0,254}")
SAFE_PATH = re.compile(r"/[a-zA-Z0-9_./-]+")
TARGETS = {
    "ai-contained.network": "containers/systemd/",
    "ai-contained-inference.container": "containers/systemd/",
    "ai-contained-webui.container": "containers/systemd/",
    "ai-contained-execution.container": "containers/systemd/",
    "ai-contained-ipc.service": "systemd/user/",
    "ai-contained.target": "systemd/user/",
    "ipc-lifecycle.sh": "ai-contained/m3/",
}


class RenderError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalize_id(value):
    match = ID.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise RenderError("Expected full immutable image ID")
    return match.group(1)


def source_inputs():
    # Current source hashes are evidence of the preview inputs only.
    # They do not attest that an existing image came from these files.
    paths = sorted(list((ROOT / "core").glob("*.py"))
                   + list((ROOT / "core").glob("Containerfile.*"))
                   + [ROOT / "core/upstream.lock", ROOT / "core/execution_openapi_reviewed.json"]
                   + [ROOT / "execution" / n for n in
                      ("Containerfile", "acquire.sh", "install.sh", "apt.lock", "requirements.lock")])
    return {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in paths}


def collect(refs, inspect):
    if set(refs) != set(COMPONENTS):
        raise RenderError("Exactly three component references required")
    images = {}
    for component in COMPONENTS:
        ref = refs[component]
        if not isinstance(ref, str) or not REF.fullmatch(ref):
            raise RenderError("Invalid image reference")
        image, os_name, arch = inspect(ref)
        image = normalize_id(image)
        if (os_name, arch) != ("linux", "amd64"):
            raise RenderError("Expected linux/amd64 image: " + component)
        for probe in (image, ref):
            found, system, architecture = inspect(probe)
            if (normalize_id(found), system, architecture) != (image, os_name, arch):
                raise RenderError("Image identity changed: " + component)
        images[component] = {"reference": ref, "id": image, "platform": "linux/amd64"}
    if len({v["id"] for v in images.values()}) != len(COMPONENTS):
        raise RenderError("Component images must be distinct")
    return images


def render(images, mode, config):
    if mode not in ("cpu", "nvidia"):
        raise RenderError("Explicit CPU or NVIDIA mode required")
    if set(images) != set(COMPONENTS):
        raise RenderError("Missing or unexpected component")
    path = str(config)
    if not SAFE_PATH.fullmatch(path) or ".." in Path(path).parts:
        raise RenderError("Unsupported configuration path")
    values = {c.upper(): normalize_id(images[c]["id"]) for c in COMPONENTS}
    values.update(MODE=mode, RAM="24" if mode == "nvidia" else "20",
                  TOTAL="28" if mode == "nvidia" else "20",
                  GPU="AddDevice=nvidia.com/gpu=all" if mode == "nvidia" else "",
                  HELPER=str(Path(path) / "ai-contained/m3/ipc-lifecycle.sh"))
    units = {}
    for name, prefix in TARGETS.items():
        template = (TEMPLATES / name).read_text(encoding="utf-8")
        content = re.sub(r"@([A-Z]+)@", lambda m: values[m.group(1)], template)
        if re.search(r"@[A-Z]+@", content):
            raise RenderError("Unresolved template token")
        units[prefix + name] = {"content": content, "sha256": digest(content.encode()),
                                "mode": "0700" if name.endswith(".sh") else "0600"}
    return units


def preview(refs, inspect, mode, config):
    images = collect(refs, inspect)
    data = {"schema": 1, "kind": "fresh-install-preview", "apply_allowed": False,
            "provenance_verified": False, "mode": mode, "images": images,
            "source_inputs": source_inputs(), "files": render(images, mode, config),
            "volumes": ["ai-contained-" + s for s in ("models", "ollama-state", "ui", "cache", "workspace")],
            "secrets": ["ai-contained-" + s for s in ("webui-key", "admin-email", "admin-password", "execution-key")],
            "network": {"subnet": "10.203.71.0/29", "loopback_port": 18080},
            "limitations": ["Local image identity is not build provenance or approval.",
                            "No collision, hardware, port or subnet clearance is implied.",
                            "No files, services, volumes, credentials or images are modified."]}
    data["preview_sha256"] = digest(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())
    return data
