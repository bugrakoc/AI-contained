#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Hosted-only WebUI OpenSSL remediation experiment; never deploy or publish."""
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifecycle import artifacts, core_build, execution_build, preview

spec = importlib.util.spec_from_file_location(
    "release_ci_build", Path(__file__).with_name("release-ci-build.py"))
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
ERROR = core_build.BuildError
VERSION = "3.5.10-1~deb13u1"
NAMES = ("libssl-dev", "libssl3t64", "openssl", "openssl-provider-legacy")
LIMIT = 16 * 1024**2
INPUTS = {"archives.sha256": "core/webui-security.sha256",
          "acquire.sh": "core/webui-security-acquire.sh",
          "install.sh": "core/webui-security-install.sh"}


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
    files = {key: (preview.ROOT / path).read_bytes() for key, path in INPUTS.items()}
    marker = b"FROM ${BASE_IMAGE} AS core_base\n"
    if context["Containerfile"].count(marker) != 1:
        raise ERROR("Unexpected WebUI base recipe")
    context["Containerfile"] = context["Containerfile"].replace(
        marker, marker + b"USER 0:0\nRUN /bin/sh /bundle/install.sh\n")
    plan.pop("candidate")
    plan.pop("plan_sha256")
    plan.update(experimental=True, security=security_plan(files))
    plan["inputs"].update({path: preview.digest(files[key]) for key, path in INPUTS.items()})
    plan["inputs"]["scripts/release-ci-webui-security.py"] = preview.digest(Path(__file__).read_bytes())
    plan["context"] = {k: preview.digest(v) for k, v in context.items()}
    plan["candidate"] = "localhost/ai-contained-webui:security-" + core_build.canonical(plan)[:24]
    plan["plan_sha256"] = core_build.canonical(plan)
    return plan, context, files


def verify_bundle(bundle, plan):
    execution_build.directory(bundle)
    if {p.name for p in bundle.iterdir()} != {*INPUTS, "debs"}:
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


def main():
    source = builder.require_runner()
    builder.podman("pull", "--platform", "linux/amd64", core_build.PINS["webui"])
    inspect = lambda ref: core_build.image_info(builder.podman, ref)
    plan, context, files = prepare(inspect)
    print(json.dumps({"operation": "experimental-webui-security", "plan": plan}, sort_keys=True), flush=True)
    with core_build.lock_runtime(), tempfile.TemporaryDirectory(
            prefix="webui-security-", dir=os.environ["RUNNER_TEMP"]) as tmp:
        if prepare(inspect) != (plan, context, files) or builder.exists(plan["candidate"]):
            raise ERROR("WebUI plan changed or candidate exists")
        root = Path(tmp)
        bundle = root / "bundle"
        bundle.mkdir(mode=0o755)
        (bundle / "debs").mkdir(mode=0o755)
        for name, data in files.items():
            (bundle / name).write_bytes(data)
        builder.execute_reviewed("run", "--rm", "--pull=never", "--user", "0:0",
            "--network=pasta", "--security-opt=no-new-privileges", "--http-proxy=false",
            "--env-host=false", "--image-volume=ignore", "--memory=2g", "--memory-swap=2g",
            "--pids-limit=128", "--volume", str(bundle)+":/bundle:rw,Z", "--entrypoint", "/bin/sh",
            plan["base"]["id"], "-c", "/bin/sh /bundle/acquire.sh && chown -hR 0:0 /bundle")
        verify_bundle(bundle, plan)
        if prepare(inspect) != (plan, context, files) or builder.exists(plan["candidate"]):
            raise ERROR("WebUI plan changed during acquisition")
        stage = root / "context"
        stage.mkdir(mode=0o700)
        for name, data in context.items():
            (stage / name).write_bytes(data)
        iid = root / "image-id"
        builder.execute_reviewed("build", "--pull=never", "--network=none", "--http-proxy=false",
            "--no-cache", "--layers=false", "--rm=true", "--force-rm=true", "--platform", "linux/amd64",
            "--iidfile", str(iid), "--build-arg", "BASE_IMAGE="+plan["base"]["id"],
            "--volume", str(bundle)+":/bundle:ro,Z",
            "--label", "io.ai-contained.component=webui",
            "--label", "io.ai-contained.build-plan="+plan["plan_sha256"],
            "--label", "io.ai-contained.experimental=webui-security",
            "--tag", plan["candidate"], "--file", str(stage/"Containerfile"), str(stage))
        image = preview.normalize_id(iid.read_text().strip())
        if prepare(inspect) != (plan, context, files) or inspect(image) != inspect(plan["candidate"]):
            raise ERROR("WebUI build identity changed")
        verify_bundle(bundle, plan)
    record = {"schema": 1, "kind": "local-controlled-build-record", "plan": plan,
              "output_image_id": image, "platform": "linux/amd64", "runtime_validated": False,
              "independent_attestation": False, "deployment_authorized": False}
    if artifacts.validate_record(record, builder.podman) != ("webui", image):
        raise ERROR("WebUI artifact identity differs")
    evidence = Path(os.environ["RUNNER_TEMP"])/"ai-contained-release-audit"
    evidence.mkdir(mode=0o700)
    (evidence/"build-record.json").write_text(json.dumps(record, sort_keys=True)+"\n")
    probe = """import ssl, subprocess, sys
for name in sys.argv[2:]:
    assert subprocess.check_output(['dpkg-query','-W','-f=${Version}',name],text=True)==sys.argv[1]
import aiohttp, uvicorn, yarl, multidict
print(ssl.OPENSSL_VERSION)
print('PASS exact OpenSSL package versions and relay imports')
"""
    output = builder.podman("run", "--rm", "--pull=never", "--network=none", "--read-only",
        "--cap-drop=all", "--security-opt=no-new-privileges", "--http-proxy=false", "--env-host=false",
        "--image-volume=ignore", "--memory=2g", "--memory-swap=2g", "--pids-limit=128",
        "--entrypoint", "python", image, "-I", "-c", probe, VERSION, *NAMES)
    print(output, flush=True)
    (evidence/"webui-security-smoke.json").write_text(json.dumps({
        "exact_debian_versions": True, "relay_imports": True, "application_startup_tested": False,
        "published": False, "output": output}, sort_keys=True)+"\n")
    print(json.dumps({"operation": "webui-security-experiment", "source_commit": source,
        "image_id": image, "image_size_bytes": int(builder.podman(
            "image", "inspect", "--format", "{{.Size}}", image)), "published": False}, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
