#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Build one component on a disposable GitHub-hosted runner; never publish.

Manual workflow dispatch is the authorization for this CI-only rehearsal.
The user-facing interactive build CLI is unchanged.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifecycle import artifacts, core_build, lean_core_build, execution_build, preview
import importlib.util
from lifecycle.release_manifest import REPOSITORY, COMMIT


def command(*args, timeout=1800):
    return subprocess.check_output(args, text=True, stdin=subprocess.DEVNULL,
                                   timeout=timeout).strip()


def podman(*args):
    return command("podman", "--remote=false", *args)


def exists(ref):
    status = subprocess.run(("podman", "--remote=false", "image", "exists", ref),
                            stdin=subprocess.DEVNULL, timeout=60).returncode
    if status not in (0, 1):
        raise core_build.BuildError("Unexpected image existence check")
    return status == 0


def require_runner():
    source = os.environ.get("GITHUB_SHA", "")
    workflow = os.environ.get("GITHUB_WORKFLOW_REF", "")
    if (os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or not workflow.startswith(REPOSITORY+"/.github/workflows/release-build-preview.yml@")
            or not COMMIT.fullmatch(source) or os.getuid() == 0
            or os.environ.get("CONTAINER_HOST") or os.environ.get("CONTAINER_CONNECTION")
            or command("git", "rev-parse", "HEAD") != source
            or command("git", "status", "--porcelain", "--untracked-files=no")):
        raise core_build.BuildError("Only the manually dispatched clean hosted build rehearsal is supported")
    if podman("info", "--format", "{{.Host.Security.Rootless}}") != "true":
        raise core_build.BuildError("Rootless Podman required")
    return source


def execute_reviewed(*args):
    # The hosted runner contains no operator data; retain diagnostics.
    subprocess.run(("podman", "--remote=false", *args),
                   stdin=subprocess.DEVNULL, check=True, timeout=1200)


def build(component):
    source = require_runner()
    for reference in artifacts.base_references(component):
        podman("pull", "--platform", "linux/amd64", reference)
    inspect = lambda ref: core_build.image_info(podman, ref)
    result = []
    approval = []
    def show(data):
        print(json.dumps(data, sort_keys=True), flush=True)
        if "approval_phrase" in data:
            approval[:] = [data["approval_phrase"]]
        if data.get("kind") == "local-controlled-build-record":
            if artifacts.validate_record(data, podman)[0] != component:
                raise core_build.BuildError("Unexpected build component")
            result.append(data)
    def approve():
        if len(approval) != 1:
            raise core_build.BuildError("CI build plan unavailable")
        # Dispatch authorized only this component's current pinned build.
        return approval.pop()
    if component in core_build.CORE:
        lean_core_build.run_build((component,), inspect, exists,
                             execute_reviewed, approve, show)
    else:
        with tempfile.TemporaryDirectory(prefix="release-execution-",
                                         dir=os.environ["RUNNER_TEMP"]) as tmp:
            root = Path(tmp) / "cache"
            execution_build.acquire(root, inspect, execution_build.execute_logged, approve, show)
            execution_build.build_cached(root, inspect, exists,
                                         execution_build.execute_logged, approve, show)
    if len(result) != 1:
        raise core_build.BuildError("Expected one verified build record")
    evidence = Path(os.environ["RUNNER_TEMP"]) / "ai-contained-release-audit"
    evidence.mkdir(mode=0o700)
    (evidence / "build-record.json").write_text(json.dumps(result[0], sort_keys=True)+"\n")
    if component == "inference":
        spec = importlib.util.spec_from_file_location("lean_smoke",
            Path(__file__).with_name("release-ci-lean.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        smoke = module.smoke(result[0]["output_image_id"], lean_core_build.VERSION, security=True)
        (evidence / "lean-smoke.json").write_text(json.dumps(smoke, sort_keys=True)+"\n")
    if component == "webui":
        spec = importlib.util.spec_from_file_location("webui_smoke",
            Path(__file__).with_name("release-ci-webui-security.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        smoke = module.smoke(result[0]["output_image_id"], result[0]["plan"])
        (evidence / "webui-security-smoke.json").write_text(json.dumps(smoke, sort_keys=True)+"\n")
    print(json.dumps({"operation": "hosted-release-build-rehearsal",
                      "source_commit": source, "component": component,
                      "image_id": result[0]["output_image_id"],
                      "build_plan_sha256": result[0]["plan"]["plan_sha256"],
                      "image_size_bytes": int(podman("image","inspect","--format","{{.Size}}",
                                                   result[0]["output_image_id"])),
                      "published": False, "runtime_validated": False}, sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=preview.COMPONENTS)
    args = parser.parse_args()
    build(args.component)
