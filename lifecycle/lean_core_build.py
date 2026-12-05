# SPDX-License-Identifier: GPL-3.0-only
"""Current Core build entry point; preserve historical core_build evidence."""
from pathlib import Path
import tempfile
import re

from lifecycle import core_build as legacy, preview, execution_build, webui_core_build

ROOT = preview.ROOT
Error = legacy.BuildError
PYTHON = "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
OLLAMA = "docker.io/ollama/ollama@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd"
PINS = dict(legacy.PINS, inference=PYTHON)
LOCK = "core/lean-inference.lock"
VERSION = "0.40.21"
SECURITY_VERSION = "3.5.10-1~deb13u1"
SECURITY_NAMES = ("libssl3t64", "openssl", "openssl-provider-legacy")
SECURITY_INPUTS = {
    "archives.sha256": "core/inference-security.sha256",
    "acquire.sh": "core/inference-security-acquire.sh",
    "install.sh": "core/inference-security-install.sh",
}
MAX_SECURITY_BYTES = 8 * 1024**2


def security_inputs():
    return {name: (ROOT / path).read_bytes() for name, path in SECURITY_INPUTS.items()}


def security_plan(files):
    expected = {name + "_" + SECURITY_VERSION + "_amd64.deb" for name in SECURITY_NAMES}
    archives = {}
    for line in files["archives.sha256"].decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([a-z0-9_.~+-]+\.deb)", line)
        if not match or match[2] not in expected or match[2] in archives:
            raise Error("Invalid Inference security archive lock")
        archives[match[2]] = match[1]
    if set(archives) != expected:
        raise Error("Incomplete Inference security archive lock")
    return {"packages": {name: SECURITY_VERSION for name in SECURITY_NAMES},
            "archives": archives, "acquisition_network": "pasta",
            "archive_limit_bytes": MAX_SECURITY_BYTES}


def verify_bundle(bundle, plan):
    execution_build.directory(bundle)
    if {p.name for p in bundle.iterdir()} != {*SECURITY_INPUTS, "debs"}:
        raise Error("Unexpected Inference security bundle layout")
    for name, path in SECURITY_INPUTS.items():
        if preview.digest(execution_build.regular(bundle / name, 1024**2)) != plan["inputs"][path]:
            raise Error("Inference security bundle input changed")
    debs = bundle / "debs"
    execution_build.directory(debs)
    archives = plan["security"]["archives"]
    if {p.name for p in debs.iterdir()} != set(archives):
        raise Error("Unexpected Inference security archive inventory")
    total = 0
    for name, expected in sorted(archives.items()):
        digest, size = execution_build.archive_digest(debs / name, MAX_SECURITY_BYTES - total)
        if digest != expected:
            raise Error("Inference security archive digest differs")
        total += size


def acquire_bundle(bundle, plan, execute):
    files = security_inputs()
    if security_plan(files) != plan["security"]:
        raise Error("Inference security lock changed after approval")
    for name, path in SECURITY_INPUTS.items():
        if preview.digest(files[name]) != plan["inputs"][path]:
            raise Error("Inference security source changed after approval")
    bundle.mkdir(mode=0o755)
    (bundle / "debs").mkdir(mode=0o755)
    for name, data in files.items():
        (bundle / name).write_bytes(data)
    execute("run", "--rm", "--pull=never", "--user", "0:0",
            "--network=pasta", "--security-opt=no-new-privileges",
            "--http-proxy=false", "--env-host=false", "--image-volume=ignore",
            "--memory=2g", "--memory-swap=2g", "--pids-limit=128",
            "--volume", str(bundle) + ":/bundle:rw,Z", "--entrypoint", "/bin/sh",
            plan["base"]["id"], "-c",
            "/bin/sh /bundle/acquire.sh && chown -hR 0:0 /bundle")
    verify_bundle(bundle, plan)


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
    if component == "webui":
        return webui_core_build.prepare(inspect)
    if component != "inference":
        raise Error("Unsupported Core component")
    lock = (ROOT / LOCK).read_bytes()
    refs = [line for line in lock.decode().splitlines() if line and not line.startswith("#")]
    if refs != [PYTHON, OLLAMA]:
        raise Error("Lean Inference lock differs from reviewed pins")
    files, context = snapshot()
    security = security_inputs()
    marker = b"FROM ${BASE_IMAGE} AS core_base\n"
    if context["Containerfile"].count(marker) != 1:
        raise Error("Unexpected lean security recipe")
    context["Containerfile"] = context["Containerfile"].replace(
        marker, marker + b"RUN /bin/sh /bundle/install.sh\n")
    plan = {"schema": 1, "operation": "offline-core-build", "component": component,
            "base": base(PYTHON, inspect), "ollama_source": base(OLLAMA, inspect),
            "security": security_plan(security),
            "inputs": {LOCK: preview.digest(lock),
                       **{path: preview.digest(security[name]) for name, path in SECURITY_INPUTS.items()},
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


def build_one(plan, context, inspect, exists, execute, *, bundle=None):
    if plan["component"] == "webui":
        return webui_core_build.build_one(plan, context, inspect, exists, execute, bundle=bundle)
    if plan["component"] != "inference":
        raise Error("Unsupported Core component")
    if verify_plan(plan, "inference", inspect) != context:
        raise Error("Staged context differs from approved plan")
    if exists(plan["candidate"]):
        raise Error("Candidate tag already exists; refusing overwrite")
    if bundle is None:
        raise Error("Verified Inference security bundle required")
    verify_bundle(bundle, plan)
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
                "--volume", str(bundle) + ":/bundle:ro,Z",
                "--label", "io.ai-contained.component=inference",
                "--label", "io.ai-contained.build-plan=" + plan["plan_sha256"],
                "--tag", plan["candidate"], "--file", str(stage / "Containerfile"), str(stage))
        image = preview.normalize_id(iid.read_text().strip())
        found = inspect(plan["candidate"])
        if ((preview.normalize_id(found["id"]), found["os"], found["arch"]) !=
                (image, "linux", "amd64") or inspect(image) != found):
            raise Error("Build output identity mismatch")
        verify_plan(plan, "inference", inspect)
        verify_bundle(bundle, plan)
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
    digest = legacy.canonical(plans)
    first = "ACQUIRE " + digest
    show({"plans": plans, "approval_phrase": first,
          "downloads": True, "no_deployment_changes": True})
    if plan_only:
        return
    if read_answer() != first:
        raise Error("Operation not authorized")
    with legacy.lock_runtime(), tempfile.TemporaryDirectory(prefix="ai-contained-security-") as tmp:
        contexts = [verify_plan(p, c, inspect) for p, c in zip(plans, components)]
        if any(exists(p["candidate"]) for p in plans):
            raise Error("Candidate tag collision after approval")
        bundles = {}
        for plan in plans:
            component = plan["component"]
            bundle = Path(tmp) / component
            acquire = acquire_bundle if component == "inference" else webui_core_build.acquire_bundle
            acquire(bundle, plan, execute)
            bundles[component] = bundle
        contexts = [verify_plan(p, c, inspect) for p, c in zip(plans, components)]
        show({"plans": plans, "approval_phrase": "BUILD " + digest,
              "downloads": False, "verified_security_archives": True,
              "no_deployment_changes": True})
        legacy.authorize(plans, read_answer())
        contexts = [verify_plan(p, c, inspect) for p, c in zip(plans, components)]
        if any(exists(p["candidate"]) for p in plans):
            raise Error("Candidate tag collision after approval")
        for plan in plans:
            component = plan["component"]
            verify = verify_bundle if component == "inference" else webui_core_build.verify_bundle
            verify(bundles[component], plan)
        for plan, context in zip(plans, contexts):
            show(build_one(plan, context, inspect, exists, execute,
                           bundle=bundles[plan["component"]]))
