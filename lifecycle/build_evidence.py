# SPDX-License-Identifier: GPL-3.0-only
"""Read-only historical local build evidence; never rebuild or pull.

Historical implementation hashes are read from exact local Git objects,
not regenerated using the latest CLI. No historical code is executed.
This is local operator-reviewed evidence, not an independent attestation
or a portable release signature.
"""
import os
from pathlib import Path
import subprocess
from lifecycle import core_build as core, execution_build as execution
from lifecycle import preview, adoption_preview as adoption

Error = core.BuildError
CORE_REV = "1d021fa55b69c7c4ea838a7aa15e5022a341b3e9"
EXEC_REV = "6bcaf687c4d8ad2d67a0cbec800eb1d7a68e823a"
CORE_APPROVAL = "2fb9a52fcdfeaa891ed5e1caca6228a265b3d690e668c8611a32a64fc21624f3"
ACQUISITION = "5e7c69993361407f96b28b086f0ef5ae3230bda3269cbeed7494f3bdf62fdb17"


def historical(revision, path):
    # No arbitrary refs, no checkout, no filters, no implicit network fetch.
    if revision not in (CORE_REV, EXEC_REV) or Path(path).is_absolute() or ".." in Path(path).parts:
        raise Error("Unexpected historical source identity")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(("git", "--no-replace-objects", "-C", str(preview.ROOT),
                             "cat-file", "blob", revision + ":" + path),
                            env=env, capture_output=True, timeout=30, check=False,
                            stdin=subprocess.DEVNULL)
    if result.returncode or not result.stdout or len(result.stdout) > 2*1024**2:
        raise Error("Historical build source unavailable: " + path)
    return result.stdout


def historical_hashes(revision, recorded, read=historical):
    out = {}
    for path, digest in sorted(recorded.items()):
        original = preview.digest(read(revision, path))
        # CLI evolved after the build. Every actual build input and builder
        # implementation must still match the reviewed historical bytes.
        if path != "ai-contained" and digest != original:
            raise Error("Current build source differs from historical source: " + path)
        out[path] = original
    return out


def core_plan(component, inspect, read=historical):
    plan, _ = core.prepare(component, inspect)
    plan["inputs"] = historical_hashes(CORE_REV, plan["inputs"], read)
    plan.pop("plan_sha256")
    plan.pop("candidate")
    plan["candidate"] = "localhost/ai-contained-" + component + ":m3-" + core.canonical(plan)[:24]
    plan["plan_sha256"] = core.canonical(plan)
    if plan["plan_sha256"] != adoption.REVIEWED[component][1]:
        raise Error("Historical Core build plan differs from reviewed digest: " + component)
    return plan


def acquisition_plan(inspect, read=historical):
    plan, files, _ = execution.prepare(inspect)
    plan["inputs"] = historical_hashes(EXEC_REV, plan["inputs"], read)
    plan["implementation"] = historical_hashes(EXEC_REV, plan["implementation"], read)
    plan.pop("plan_sha256")
    plan["plan_sha256"] = core.canonical(plan)
    if plan["plan_sha256"] != ACQUISITION:
        raise Error("Historical acquisition plan differs from reviewed digest")
    return plan, files


def verify_image(component, plan, podman):
    image, digest = adoption.REVIEWED[component]
    if plan["plan_sha256"] != digest:
        raise Error("Reviewed build plan mismatch: " + component)
    fmt = ('{{.Id}} {{.Os}} {{.Architecture}} '
           '{{index .Labels "io.ai-contained.component"}} '
           '{{index .Labels "io.ai-contained.build-plan"}}')
    for ref in (image, plan["candidate"]):
        fields = podman("image", "inspect", "--format", fmt, ref).split()
        if len(fields) != 5 or (preview.normalize_id(fields[0]), *fields[1:]) != (
                image, "linux", "amd64", component, digest):
            raise Error("Candidate image identity or label mismatch: " + component)
    return {"image_id": image, "plan_sha256": digest, "candidate": plan["candidate"],
            "platform": "linux/amd64", "base": plan.get("base", plan.get("acquisition", {}).get("base"))}


def check(podman, read=historical):
    inspect = lambda ref: core.image_info(podman, ref)
    plans = [core_plan(c, inspect, read) for c in core.CORE]
    if core.canonical(plans) != CORE_APPROVAL:
        raise Error("Historical combined Core approval differs")
    result = {c: verify_image(c, p, podman) for c, p in zip(core.CORE, plans)}
    acquisition, files = acquisition_plan(inspect, read)
    root = execution.cache_path()
    execution.cache_root(root)
    offline = execution.cached_plan(root, acquisition, files)
    image = adoption.REVIEWED["execution"][0]
    expected = {"schema": 1, "kind": "local-controlled-build-record",
                "plan": offline, "output_image_id": image, "platform": "linux/amd64",
                "runtime_validated": False, "independent_attestation": False,
                "deployment_authorized": False}
    if execution.read_json(root / "verified/build-record.json") != expected:
        raise Error("Retained Execution build receipt differs from reconstructed plan")
    result["execution"] = verify_image("execution", offline, podman)
    result["execution"]["verified_archive_count"] = len(offline["bundle"]["archives"])
    result["execution"]["verified_archive_bytes"] = offline["bundle"]["archive_bytes"]
    result["execution"]["acquisition_sha256"] = acquisition["plan_sha256"]
    return {"schema": 1, "historical_source_revisions": {"core": CORE_REV, "execution": EXEC_REV},
            "components": result, "combined_core_approval_sha256": CORE_APPROVAL,
            "local_reviewed_build_evidence_matches": True,
            "independent_attestation": False, "portable_release_provenance": False,
            "activation_authorized": False,
            "scope": "Historical plan reconstruction, local image identities, retained Execution archives and receipt; Core output identity from recorded operator evidence"}
