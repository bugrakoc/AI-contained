# SPDX-License-Identifier: GPL-3.0-only
"""Approval-bound WebUI build using the hosted-qualified security recipe."""
import importlib.util
from pathlib import Path
import re
import tempfile

from lifecycle import core_build, execution_build, preview

ERROR = core_build.BuildError
VERSION = "3.5.10-1~deb13u1"
NAMES = ("libssl-dev", "libssl3t64", "openssl", "openssl-provider-legacy")
LIMIT = 16 * 1024**2
INPUTS = {"archives.sha256": "core/webui-security.sha256",
          "acquire.sh": "core/webui-security-acquire.sh",
          "install.sh": "core/webui-security-install.sh",
          "python-requirements.txt": "core/webui-python-security.txt",
          "python-security.py": "core/webui-python-security.py"}

python_spec = importlib.util.spec_from_file_location(
    "webui_python_security", preview.ROOT / INPUTS["python-security.py"])
python_security = importlib.util.module_from_spec(python_spec)
python_spec.loader.exec_module(python_security)


def security_inputs():
    return {key: (preview.ROOT / path).read_bytes() for key, path in INPUTS.items()}


def security_plan(files):
    expected = {name + "_" + VERSION + "_amd64.deb" for name in NAMES}
    archives = {}
    for line in files["archives.sha256"].decode("ascii").splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  ([a-z0-9_.~+-]+\.deb)", line)
        if not m or m[2] not in expected or m[2] in archives:
            raise ERROR("Unexpected WebUI archive lock")
        archives[m[2]] = m[1]
    if set(archives) != expected:
        raise ERROR("Incomplete WebUI archive lock")
    return {"packages": dict.fromkeys(NAMES, VERSION), "archives": archives,
            "acquisition_network": "pasta", "archive_limit_bytes": LIMIT}


def prepare(inspect):
    plan, context = core_build.prepare("webui", inspect)
    files = security_inputs()
    marker = b"FROM ${BASE_IMAGE} AS core_base\n"
    if context["Containerfile"].count(marker) != 1:
        raise ERROR("Unexpected WebUI base recipe")
    context["Containerfile"] = context["Containerfile"].replace(
        marker, marker + b"USER 0:0\nRUN /bin/sh /bundle/install.sh && python -I /bundle/python-security.py install\n")
    plan.pop("candidate")
    plan.pop("plan_sha256")
    plan.update(security=security_plan(files),
                python_security=python_security.plan(files["python-requirements.txt"]))
    plan["inputs"].update({path: preview.digest(files[key]) for key, path in INPUTS.items()})
    plan["inputs"]["lifecycle/webui_core_build.py"] = preview.digest(Path(__file__).read_bytes())
    plan["context"] = {k: preview.digest(v) for k, v in context.items()}
    plan["candidate"] = "localhost/ai-contained-webui:m3-" + core_build.canonical(plan)[:24]
    plan["plan_sha256"] = core_build.canonical(plan)
    return plan, context


def verify_bundle(bundle, plan):
    execution_build.directory(bundle)
    if {p.name for p in bundle.iterdir()} != {*INPUTS, "debs", "wheels"}:
        raise ERROR("Unexpected WebUI bundle layout")
    for name, path in INPUTS.items():
        if preview.digest(execution_build.regular(bundle / name, 1024**2)) != plan["inputs"][path]:
            raise ERROR("WebUI bundle input changed")
    debs = bundle / "debs"
    execution_build.directory(debs)
    archives = plan["security"]["archives"]
    if {p.name for p in debs.iterdir()} != set(archives):
        raise ERROR("Unexpected WebUI archive inventory")
    total = 0
    for name, expected in sorted(archives.items()):
        digest, size = execution_build.archive_digest(debs / name, LIMIT - total)
        if digest != expected:
            raise ERROR("WebUI archive digest differs")
        total += size
    wheels = bundle / "wheels"
    execution_build.directory(wheels)
    reviewed = plan["python_security"]
    if {p.name for p in wheels.iterdir()} != set(reviewed["wheels"]):
        raise ERROR("Unexpected WebUI wheel inventory")
    total = 0
    for name, expected in sorted(reviewed["wheels"].items()):
        digest, size = execution_build.archive_digest(
            wheels / name, reviewed["archive_limit_bytes"] - total)
        if digest != expected:
            raise ERROR("WebUI wheel digest differs")
        total += size


def acquire_bundle(bundle, plan, execute):
    files = security_inputs()
    if (security_plan(files) != plan["security"]
            or python_security.plan(files["python-requirements.txt"]) != plan["python_security"]):
        raise ERROR("WebUI security lock changed after approval")
    for name, path in INPUTS.items():
        if preview.digest(files[name]) != plan["inputs"][path]:
            raise ERROR("WebUI security source changed after approval")
    bundle.mkdir(mode=0o755)
    (bundle / "debs").mkdir(mode=0o755)
    (bundle / "wheels").mkdir(mode=0o755)
    for name, data in files.items():
        (bundle / name).write_bytes(data)
    execute("run", "--rm", "--pull=never", "--user", "0:0",
            "--network=pasta", "--security-opt=no-new-privileges",
            "--http-proxy=false", "--env-host=false", "--image-volume=ignore",
            "--memory=2g", "--memory-swap=2g", "--pids-limit=128",
            "--volume", str(bundle)+":/bundle:rw,Z", "--entrypoint", "/bin/sh",
            plan["base"]["id"], "-c",
            "/bin/sh /bundle/acquire.sh && python -I /bundle/python-security.py acquire && chown -hR 0:0 /bundle")
    verify_bundle(bundle, plan)


def verify_plan(plan, inspect):
    current, context = prepare(inspect)
    if current != plan:
        raise ERROR("WebUI build inputs changed; review a new plan")
    return context


def build_one(plan, context, inspect, exists, execute, *, bundle=None):
    if verify_plan(plan, inspect) != context:
        raise ERROR("WebUI staged context differs from approved plan")
    if exists(plan["candidate"]):
        raise ERROR("Candidate tag already exists; refusing overwrite")
    if bundle is None:
        raise ERROR("Verified WebUI security bundle required")
    verify_bundle(bundle, plan)
    with tempfile.TemporaryDirectory(prefix="ai-contained-webui-build-") as directory:
        root = Path(directory)
        stage = root / "context"
        stage.mkdir(mode=0o700)
        if set(context) != {"Containerfile", *core_build.INPUTS["webui"]}:
            raise ERROR("Unexpected staged WebUI files")
        for name, data in context.items():
            (stage / name).write_bytes(data)
        iid = root / "image-id"
        execute("build", "--pull=never", "--network=none", "--http-proxy=false",
                "--no-cache", "--layers=false", "--rm=true", "--force-rm=true",
                "--platform", "linux/amd64", "--iidfile", str(iid),
                "--build-arg", "BASE_IMAGE="+plan["base"]["id"],
                "--volume", str(bundle)+":/bundle:ro,Z",
                "--label", "io.ai-contained.component=webui",
                "--label", "io.ai-contained.build-plan="+plan["plan_sha256"],
                "--tag", plan["candidate"], "--file", str(stage/"Containerfile"), str(stage))
        image = preview.normalize_id(iid.read_text().strip())
        found = inspect(plan["candidate"])
        if ((preview.normalize_id(found["id"]), found["os"], found["arch"]) !=
                (image, "linux", "amd64") or inspect(image) != found):
            raise ERROR("WebUI build output identity mismatch")
        verify_plan(plan, inspect)
        verify_bundle(bundle, plan)
    return {"schema": 1, "kind": "local-controlled-build-record", "plan": plan,
            "output_image_id": image, "platform": "linux/amd64",
            "runtime_validated": False, "independent_attestation": False,
            "deployment_authorized": False}
