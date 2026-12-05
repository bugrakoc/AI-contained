#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Hosted-only experiment: official Ollama runtime on a small Python base.

No change to installer pins, no local artifact publication, no GPU claim.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifecycle import artifacts, core_build, preview

spec = importlib.util.spec_from_file_location("release_ci_build",
    Path(__file__).with_name("release-ci-build.py"))
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

# Official Docker Hub index digests, reviewed 2026-12-05.
OLLAMA = "docker.io/ollama/ollama@sha256:1cabd20e1762a7a8444bf4a7110b346d923cd77ab6c97c984434140638c913ec"
PYTHON = "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
VERSION = "0.40.18"
ERROR = core_build.BuildError


def base(ref):
    info = core_build.image_info(builder.podman, ref)
    image = preview.normalize_id(info["id"])
    if (info["os"], info["arch"]) != ("linux", "amd64") or ref not in info["repo_digests"]:
        raise ERROR("Experimental base identity differs")
    if core_build.image_info(builder.podman, image) != info:
        raise ERROR("Experimental base identity changed")
    return {"reference": ref, "id": image, "platform": "linux/amd64"}


def context():
    files, staged = core_build.snapshot("inference")
    recipe = staged["Containerfile"]
    prefix = b"ARG BASE_IMAGE\nFROM ${BASE_IMAGE} AS core_base\n"
    if recipe.count(prefix) != 1:
        raise ERROR("Unexpected Inference recipe")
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


def plan_and_context():
    files, staged = context()
    plan = {"schema":1, "operation":"offline-core-build",
            "component":"inference", "experimental":True,
            "base":base(PYTHON), "ollama_source":base(OLLAMA),
            "inputs":{**{"core/"+k:preview.digest(v) for k,v in files.items()},
                      "scripts/release-ci-lean.py":preview.digest(Path(__file__).read_bytes()),
                      "lifecycle/core_build.py":preview.digest((preview.ROOT/"lifecycle/core_build.py").read_bytes())},
            "context":{k:preview.digest(v) for k,v in staged.items()},
            "network":"none","pull":"never","deploy":False}
    plan["candidate"] = "localhost/ai-contained-inference:lean-"+core_build.canonical(plan)[:24]
    plan["plan_sha256"] = core_build.canonical(plan)
    return plan, staged


def smoke(image):
    # No external network, no model pulls, no host mounts, no GPU devices.
    # Only loopback API and a disposable Ollama state tmpfs.
    name = "ai-contained-lean-ci-"+os.environ["GITHUB_RUN_ID"]+"-"+os.environ["GITHUB_RUN_ATTEMPT"]
    if builder.podman("container","ls","-a","--filter","name=^"+name+"$","--format","{{.ID}}"):
        raise ERROR("Experimental container name collision")
    container = preview.normalize_id(builder.podman("run","--detach","--name",name,
        "--pull=never","--network=none","--read-only","--image-volume=ignore",
        "--cap-drop=all","--security-opt=no-new-privileges","--http-proxy=false",
        "--env-host=false","--init","--memory=2g","--memory-swap=2g",
        "--pids-limit=128","--tmpfs","/root/.ollama:rw,nosuid,nodev,noexec,size=64m,mode=0700",
        "--env","INFERENCE_BIND=127.0.0.1","--env","AI_CONTAINED_INFERENCE_MODE=cpu",image))
    try:
        deadline = time.monotonic()+120
        while time.monotonic()<deadline:
            if builder.podman("container","inspect","--format","{{.State.Running}}",container)!="true":
                raise ERROR("Experimental Inference exited")
            result = subprocess.run(("podman","--remote=false","exec",container,"python",
                "/opt/ai-contained/health.py"), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
            if result.returncode==0:
                break
            time.sleep(2)
        else:
            raise ERROR("Experimental Inference readiness timed out")
        probe = """import json, urllib.request, urllib.error
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
base='http://127.0.0.1:11435'
with opener.open(base+'/api/version', timeout=5) as r:
    assert json.load(r)['version']=='0.40.18'
with opener.open(base+'/api/tags', timeout=5) as r:
    assert json.load(r)['models']==[]
for path in ('/api/pull','/api/create','/api/delete'):
    try:
        opener.open(urllib.request.Request(base+path, data=b'{}', method='POST'), timeout=5)
    except urllib.error.HTTPError as e:
        assert e.code==403
    else:
        raise AssertionError('Mutation was not blocked')
print('PASS CPU startup, exact Ollama version, empty model inventory, mutation filter')
"""
        print(builder.podman("exec",container,"python","-I","-c",probe),flush=True)
        return {"cpu_startup":True,"proxy_verified":True,"empty_inventory":True,
                "model_generation_tested":False,"nvidia_tested":False}
    finally:
        try:
            print(builder.podman("logs","--tail","60",container),flush=True)
        finally:
            builder.podman("rm","--force",container)


def main():
    source = builder.require_runner()
    for ref in (PYTHON, OLLAMA):
        builder.podman("pull","--platform","linux/amd64",ref)
    plan, staged = plan_and_context()
    print(json.dumps({"operation":"experimental-lean-inference-build","plan":plan},sort_keys=True),flush=True)
    if builder.exists(plan["candidate"]):
        raise ERROR("Experimental candidate collision")
    with core_build.lock_runtime(), tempfile.TemporaryDirectory(prefix="lean-inference-",
            dir=os.environ["RUNNER_TEMP"]) as tmp:
        if plan_and_context()!=(plan,staged):
            raise ERROR("Experimental inputs changed")
        root=Path(tmp)
        ctx=root/"context"
        ctx.mkdir(mode=0o700)
        for key,data in staged.items():
            (ctx/key).write_bytes(data)
        iid=root/"image-id"
        subprocess.run(("podman","--remote=false","build","--pull=never",
            "--network=none","--http-proxy=false","--no-cache","--layers=false",
            "--rm=true","--force-rm=true","--platform","linux/amd64",
            "--iidfile",str(iid),"--build-arg","BASE_IMAGE="+plan["base"]["id"],
            "--build-arg","OLLAMA_IMAGE="+plan["ollama_source"]["id"],
            "--label","io.ai-contained.component=inference",
            "--label","io.ai-contained.build-plan="+plan["plan_sha256"],
            "--label","io.ai-contained.experimental=lean-inference",
            "--tag",plan["candidate"],"--file",str(ctx/"Containerfile"),str(ctx)),
            stdin=subprocess.DEVNULL,check=True,timeout=1200)
        image=preview.normalize_id(iid.read_text().strip())
        if plan_and_context()!=(plan,staged):
            raise ERROR("Experimental inputs changed during build")
    record={"schema":1,"kind":"local-controlled-build-record","plan":plan,
            "output_image_id":image,"platform":"linux/amd64","runtime_validated":False,
            "independent_attestation":False,"deployment_authorized":False}
    if artifacts.validate_record(record,builder.podman)!=("inference",image):
        raise ERROR("Experimental image identity differs")
    if preview.normalize_id(core_build.image_info(builder.podman,plan["candidate"])["id"])!=image:
        raise ERROR("Experimental candidate tag differs")
    evidence=Path(os.environ["RUNNER_TEMP"])/"ai-contained-release-audit"
    evidence.mkdir(mode=0o700)
    (evidence/"build-record.json").write_text(json.dumps(record,sort_keys=True)+"\n")
    result=smoke(image)
    (evidence/"lean-smoke.json").write_text(json.dumps(result,sort_keys=True)+"\n")
    print(json.dumps({"operation":"lean-inference-experiment","source_commit":source,
        "image_id":image,"image_size_bytes":int(builder.podman("image","inspect","--format","{{.Size}}",image)),
        "smoke":result,"published":False},sort_keys=True),flush=True)


if __name__=="__main__":
    main()
