# SPDX-License-Identifier: GPL-3.0-only
"""Current Core build entry point; preserve historical core_build evidence."""
from pathlib import Path
import tempfile

from lifecycle import core_build as legacy, preview

ROOT = preview.ROOT
Error = legacy.BuildError
PYTHON = "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
OLLAMA = "docker.io/ollama/ollama@sha256:1cabd20e1762a7a8444bf4a7110b346d923cd77ab6c97c984434140638c913ec"
PINS = dict(legacy.PINS, inference=PYTHON)
LOCK = "core/lean-inference.lock"


def base(ref, inspect):
    info = inspect(ref)
    if not isinstance(info, dict) or set(info) != {"id", "os", "arch", "repo_digests"}:
        raise Error("Malformed lean base inspection")
    image = preview.normalize_id(info["id"])
    if ((info["os"], info["arch"]) != ("linux", "amd64")
            or not isinstance(info["repo_digests"], list)
            or ref not in info["repo_digests"] or inspect(image) != info):
        raise Error("Lean base digest, platform or local identity differs")
    return {"reference": ref, "id": image, "platform": "linux/amd64"}


def snapshot():
    files, staged = legacy.snapshot("inference")
    recipe = staged["Containerfile"]
    prefix = b"ARG BASE_IMAGE\nFROM ${BASE_IMAGE} AS core_base\n"
    if recipe.count(prefix) != 1:
        raise Error("Unexpected Inference recipe")
    staged["Containerfile"] = recipe.replace(prefix, b"""ARG BASE_IMAGE
ARG OLLAMA_IMAGE
FROM ${OLLAMA_IMAGE} AS ollama_source
FROM ${BASE_IMAGE} AS core_base
COPY --from=ollama_source /usr/bin/ollama /usr/bin/ollama
COPY --from=ollama_source /usr/lib/ollama/ /usr/lib/ollama/
ENV LD_LIBRARY_PATH=/usr/local/nvidia/lib:/usr/local/nvidia/lib64
ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility
RUN mkdir -p /models/blobs /models/manifests /models/manifests-v2 /root/.ollama
""")
    return files, staged


def prepare(component, inspect):
    if component != "inference":
        return legacy.prepare(component, inspect)
    lock = (ROOT / LOCK).read_bytes()
    refs = [line for line in lock.decode().splitlines() if line and not line.startswith("#")]
    if refs != [PYTHON, OLLAMA]:
        raise Error("Lean Inference lock differs from reviewed pins")
    files, context = snapshot()
    plan = {"schema": 1, "operation": "offline-core-build", "component": component,
            "base": base(PYTHON, inspect), "ollama_source": base(OLLAMA, inspect),
            "inputs": {LOCK: preview.digest(lock),
                       **{"core/" + name: preview.digest(data) for name, data in files.items()},
                       "lifecycle/lean_core_build.py": preview.digest(Path(__file__).read_bytes()),
                       "lifecycle/core_build.py": preview.digest((ROOT / "lifecycle/core_build.py").read_bytes()),
                       "ai-contained": preview.digest((ROOT / "ai-contained").read_bytes())},
            "context": {name: preview.digest(data) for name, data in context.items()},
            "network": "none", "pull": "never", "deploy": False}
    if plan["base"]["id"] == plan["ollama_source"]["id"]:
        raise Error("Lean Inference bases must be distinct")
    plan["candidate"] = "localhost/ai-contained-inference:m3-" + legacy.canonical(plan)[:24]
    plan["plan_sha256"] = legacy.canonical(plan)
    return plan, context


def verify_plan(plan, component, inspect):
    current, context = prepare(component, inspect)
    if current != plan:
        raise Error("Build inputs changed; review a new plan")
    return context


def build_one(plan, context, inspect, exists, execute):
    if plan["component"] != "inference":
        return legacy.build_one(plan, context, inspect, exists, execute)
    if verify_plan(plan, "inference", inspect) != context:
        raise Error("Staged context differs from approved plan")
    if exists(plan["candidate"]):
        raise Error("Candidate tag already exists; refusing overwrite")
    with tempfile.TemporaryDirectory(prefix="ai-contained-lean-build-") as directory:
        root = Path(directory)
        stage = root / "context"
        stage.mkdir(mode=0o700)
        if set(context) != {"Containerfile", *legacy.INPUTS["inference"]}:
            raise Error("Unexpected staged files")
        for name, data in context.items():
            (stage / name).write_bytes(data)
        iid = root / "image-id"
        execute("build", "--pull=never", "--network=none", "--http-proxy=false",
                "--no-cache", "--layers=false", "--rm=true", "--force-rm=true",
                "--platform", "linux/amd64", "--iidfile", str(iid),
                "--build-arg", "BASE_IMAGE=" + plan["base"]["id"],
                "--build-arg", "OLLAMA_IMAGE=" + plan["ollama_source"]["id"],
                "--label", "io.ai-contained.component=inference",
                "--label", "io.ai-contained.build-plan=" + plan["plan_sha256"],
                "--tag", plan["candidate"], "--file", str(stage / "Containerfile"), str(stage))
        image = preview.normalize_id(iid.read_text().strip())
        found = inspect(plan["candidate"])
        if ((preview.normalize_id(found["id"]), found["os"], found["arch"]) !=
                (image, "linux", "amd64") or inspect(image) != found):
            raise Error("Build output identity mismatch")
        verify_plan(plan, "inference", inspect)
    return {"schema": 1, "kind": "local-controlled-build-record", "plan": plan,
            "output_image_id": image, "platform": "linux/amd64",
            "runtime_validated": False, "independent_attestation": False,
            "deployment_authorized": False}


def run_build(components, inspect, exists, execute, read_answer, show, plan_only=False):
    plans = [prepare(c, inspect)[0] for c in components]
    sources = [p[key]["id"] for p in plans for key in ("base", "ollama_source") if key in p]
    if len(set(sources)) != len(sources):
        raise Error("Core bases must be distinct")
    if any(exists(p["candidate"]) for p in plans):
        raise Error("Candidate tag already exists")
    show({"plans": plans, "approval_phrase": "BUILD " + legacy.canonical(plans),
          "no_downloads": True, "no_deployment_changes": True})
    if plan_only:
        return
    legacy.authorize(plans, read_answer())
    with legacy.lock_runtime():
        contexts = [verify_plan(p, c, inspect) for p, c in zip(plans, components)]
        if any(exists(p["candidate"]) for p in plans):
            raise Error("Candidate tag collision after approval")
        for plan, context in zip(plans, contexts):
            show(build_one(plan, context, inspect, exists, execute))
