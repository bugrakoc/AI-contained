# SPDX-License-Identifier: GPL-3.0-only
"""Operator-only standard provisioning; no deployment or cache lifecycle."""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import stat
import sys
import tempfile

from lifecycle import artifacts, core_build, execution_build as execution
from lifecycle import lean_core_build as core, preview, webui_core_build as webui
from lifecycle.host import HostError

Error = core_build.BuildError
COMPONENTS = ("inference", "webui", "execution")


def select(component=None, without_execution=False):
    if component is not None:
        if component not in COMPONENTS or without_execution:
            raise HostError("Select either one component or an installation profile")
        return (component,)
    return COMPONENTS[:2] if without_execution else COMPONENTS


def image_exists(ref):
    result = subprocess.run(("podman", "--remote=false", "image", "exists", ref),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=60)
    if result.returncode not in (0, 1):
        raise HostError("Local image existence check failed")
    return result.returncode == 0


def inspect_base_plan(components, inspect, exists):
    rows = []
    for component in components:
        for ref in artifacts.base_references(component):
            local = artifacts.verify_base(component, ref, inspect) if exists(ref) else None
            rows.append({"component": component, "reference": ref, "local": local})
    return {"operation": "provision", "components": list(components), "bases": rows,
            "downloads": False, "acquisition_requires_approval": True,
            "build_network": "none", "deployment_changes": False}


def prepare(component, inspect):
    if component == "execution":
        plan, files, context = execution.prepare(inspect)
        return plan, files, context
    plan, context = core.prepare(component, inspect)
    return plan, None, context


def acquire_execution(bundle, plan, files, execute):
    bundle.mkdir(mode=0o700)
    for name in ("debs", "wheels"):
        (bundle / name).mkdir(mode=0o755)
    for name in ("apt.lock", "requirements.lock", "acquire.sh"):
        (bundle / name).write_bytes(files[name])
    execute("run", "--rm", "--pull=never", "--user", "0:0",
            "--network=pasta", "--security-opt=no-new-privileges",
            "--http-proxy=false", "--env-host=false", "--image-volume=ignore",
            "--memory=2g", "--memory-swap=2g", "--pids-limit=128",
            "--volume", str(bundle)+":/bundle:rw,Z", "--entrypoint", "/bin/bash",
            plan["base"]["id"], "-c",
            "/bin/bash /bundle/acquire.sh && chown -hR 0:0 /bundle")
    return execution.verify_bundle(bundle, files)


def verify_standard(stage, component, plan, prepared, inspect):
    if prepare(component, inspect) != prepared:
        raise HostError("Reviewed build inputs changed")
    if component == "execution":
        if execution.installation_plan(prepared[0], execution.verify_bundle(
                stage/component, prepared[1])) != plan:
            raise HostError("Execution bundle changed")
    else:
        if prepared[0] != plan:
            raise HostError("Core build plan changed")
        (core.verify_bundle if component == "inference" else webui.verify_bundle)(
            stage/component, plan)


def check_context(root, context):
    execution.directory(root)
    if ({p.name for p in root.iterdir()} != set(context)
            or any(execution.regular(root/name, 1024**2) != data
                   for name,data in context.items())):
        raise Error("Build context changed")


def build_standard(stage, plan, prepared, inspect, exists, execute):
    component = plan["component"]
    verify_standard(stage, component, plan, prepared, inspect)
    if exists(plan["candidate"]):
        raise HostError("Candidate already exists; no overwrite")
    acquisition, _, context = prepared
    root = stage/(component+"-context")
    root.mkdir(mode=0o700)
    for name,data in context.items():
        (root/name).write_bytes(data)
    check_context(root, context)
    iid = stage/(component+"-image-id")
    args = ["--build-arg","BASE_IMAGE="+acquisition["base"]["id"]]
    if component == "inference":
        args += ["--build-arg","OLLAMA_IMAGE="+plan["ollama_source"]["id"]]
    execute("build","--pull=never","--network=none","--http-proxy=false",
            "--no-cache","--layers=false","--rm=true","--force-rm=true",
            "--platform","linux/amd64","--iidfile",str(iid),*args,
            "--volume",str(stage/component)+":/bundle:ro,Z",
            "--label","io.ai-contained.component="+component,
            "--label","io.ai-contained.build-plan="+plan["plan_sha256"],
            "--tag",plan["candidate"],"--file",str(root/"Containerfile"),str(root))
    image = preview.normalize_id(execution.regular(iid,256).decode().strip())
    found = inspect(plan["candidate"])
    if ((preview.normalize_id(found["id"]),found["os"],found["arch"]) !=
            (image,"linux","amd64") or inspect(image) != found):
        raise HostError("Build output image identity differs")
    verify_standard(stage,component,plan,prepared,inspect)
    check_context(root,context)
    return {"schema":1,"kind":"local-controlled-build-record","plan":plan,
            "output_image_id":image,"platform":"linux/amd64",
            "runtime_validated":False,"independent_attestation":False,
            "deployment_authorized":False}


def existing(host, plan, inspect, exists):
    if not exists(plan["candidate"]):
        return None
    image = preview.normalize_id(inspect(plan["candidate"])["id"])
    record = artifacts.read(host.data, image, plan["component"], host.podman)
    if record["plan"] != plan:
        raise HostError("Existing candidate does not match reviewed build plan")
    return record


def temporary_root():
    parent = Path(os.environ.get("XDG_CACHE_HOME") or Path.home()/".cache")
    return artifacts.private_directory(parent/"ai-contained"/"provisioning")


def containers(host):
    # Include external Buildah containers; unknown new residue means keep inputs.
    return set(host.podman("ps", "--all", "--external", "--no-trunc",
                           "--format", "{{.ID}}").splitlines())


def stage_unmounted(host, stage, ids):
    # No speculative cleanup: a mount inspection failure leaves this stage.
    for identity in ids:
        mounts = json.loads(host.podman("container", "inspect", "--format",
                                       "{{json .Mounts}}", identity))
        if mounts is None:
            mounts = []
        if not isinstance(mounts, list):
            return False
        for mount in mounts:
            if not isinstance(mount, dict):
                return False
            if mount.get("Type") == "tmpfs":
                continue
            source = mount.get("Source")
            if not isinstance(source, str) or not Path(source).is_absolute():
                return False
            source = Path(source).resolve()
            if source == stage or source in stage.parents or stage in source.parents:
                return False
    # A same-filesystem bind mount is not reliably detected by ismount().
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        field = line.split()[4]
        mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), field))
        if mount == stage or stage in mount.parents:
            return False
    return True


def dispose_stage(host, stage, original, before, expected, counter, verify):
    """Remove only the current verified, unmounted operation directory."""
    residue = sorted(containers(host)-before)
    current = stage.lstat()
    if (residue or stage.is_symlink() or stage.resolve() != stage
            or (current.st_dev, current.st_ino) != (original.st_dev, original.st_ino)
            or not shutil.rmtree.avoids_symlink_attacks):
        return residue, "Uncertain temporary directory or new engine resources"
    try:
        if not stage_unmounted(host, stage, before):
            return residue, "Temporary inputs may still be mounted"
        expected = set(expected) | {"step-"+str(n)+".log" for n in range(1,counter+1)}
        if {x.name for x in stage.iterdir()} != expected:
            return residue, "Unexpected temporary directory entries"
        verify()
        for n in range(1,counter+1):
            info = (stage/("step-"+str(n)+".log")).lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or info.st_mode & 0o077):
                return residue, "Unexpected diagnostic file"
    except (OSError, ValueError, HostError, IndexError):
        return residue, "Could not verify temporary inputs for disposal"
    shutil.rmtree(stage)
    return residue, None


def dispose(host, stage, original, before, pending, plans, prepared, build, counter):
    expected = set(pending)
    for c in build:
        expected |= {c+"-context",c+"-image-id"}
    def verify():
        for c in pending:
            plan = plans[c]
            if c == "execution":
                if execution.verify_bundle(stage/c, prepared[c][1]) != plan["bundle"]:
                    raise Error("Execution bundle changed")
            else:
                (core.verify_bundle if c == "inference" else webui.verify_bundle)(stage/c, plan)
        for c in build:
            check_context(stage/(c+"-context"),prepared[c][2])
            execution.regular(stage/(c+"-image-id"),256)
    return dispose_stage(host, stage, original, before, expected, counter, verify)


def provision(host, components, *, apply, ask, show, exists=image_exists,
              lock=core_build.lock_runtime, staging=temporary_root, preferred=None):
    host.host_check()
    inspect = lambda ref: core_build.image_info(host.podman, ref)
    def selection():
        records = {c: record for c in components
                   if (record := artifacts.eligible(host.data, c, host.podman, exists,
                                                   artifacts.standard_matches,
                                                   preferred=(preferred or {}).get(c))) is not None}
        pending = tuple(c for c in components if c not in records)
        plan = inspect_base_plan(pending, inspect, exists)
        plan["components"] = list(components)
        plan["reused_images"] = {c: r["output_image_id"] for c,r in records.items()}
        plan["acquisition_requires_approval"] = bool(pending)
        return plan, records
    reviewed, reused = selection()
    show(reviewed)
    if not apply:
        return reviewed
    missing = [row for row in reviewed["bases"] if row["local"] is None]
    if missing and not ask("PULL"):
        raise HostError("Base acquisition not authorized")
    with lock():
        host.host_check()
        current, verified = selection()
        if current != reviewed or verified != reused:
            raise HostError("Base selection changed; review again")
        if len(reused) == len(components):
            return {"operation": "provision", "images": reviewed["reused_images"],
                    "built": [], "deployment_changes": False}
        for row in missing:
            host.podman("pull", "--platform", "linux/amd64", row["reference"], timeout=1800)
            artifacts.verify_base(row["component"], row["reference"], inspect)
        prepared = {c: prepare(c, inspect) for c in components if c not in reused}
        for c, item in prepared.items():
            if c != "execution":
                record = existing(host, item[0], inspect, exists)
                if record is not None:
                    reused[c] = record
        pending = [c for c in components if c not in reused]
        show({"operation": "acquire", "plans": [prepared[c][0] for c in pending],
              "reused_images": {c:r["output_image_id"] for c,r in reused.items()},
              "downloads": bool(pending), "deployment_changes": False})
        if not pending:
            return {"operation": "provision", "images": {
                c: reused[c]["output_image_id"] for c in components}, "built": [],
                "deployment_changes": False}
        if not ask("ACQUIRE"):
            raise HostError("Dependency acquisition not authorized")
        if any(prepare(c, inspect) != prepared[c] for c in prepared):
            raise HostError("Acquisition inputs changed; review again")
        before = containers(host)
        stage = Path(tempfile.mkdtemp(prefix="stage-", dir=staging()))
        original = stage.stat()
        prior = sorted(x.name for x in stage.parent.iterdir() if x != stage)
        if prior:
            show({"operation": "temporary-inputs", "retained_existing_entries": prior,
                  "adopted": False, "deleted": False})
        counter = 0

        def execute(*args):
            nonlocal counter
            counter += 1
            print("Provisioning: Podman "+args[0]+" (step "+str(counter)+")",
                  file=sys.stderr, flush=True)
            execution.execute_logged(stage/("step-"+str(counter)+".log"), *args)

        try:
            plans = {}
            for c in pending:
                plan, files, _ = prepared[c]
                bundle = stage/c
                if c == "execution":
                    evidence = acquire_execution(bundle, plan, files, execute)
                    plan = execution.installation_plan(plan, evidence)
                else:
                    (core.acquire_bundle if c == "inference" else webui.acquire_bundle)(
                        bundle, plan, execute)
                plans[c] = plan
            for c in pending:
                record = existing(host, plans[c], inspect, exists)
                if record is not None:
                    reused[c] = record
            build = [c for c in pending if c not in reused]
            show({"operation": "build", "plans": [plans[c] for c in build],
                  "downloads": False, "deployment_changes": False,
                  "temporary_inputs": str(stage), "dispose_after_success": True})
            if build and not ask("BUILD"):
                raise HostError("Offline build not authorized")
            for c in pending:
                if prepare(c, inspect) != prepared[c]:
                    raise HostError("Reviewed inputs changed before build")
                plan = plans[c]
                if c == "execution":
                    if execution.verify_bundle(stage/c, prepared[c][1]) != plan["bundle"]:
                        raise HostError("Execution bundle changed")
                else:
                    (core.verify_bundle if c == "inference" else webui.verify_bundle)(stage/c, plan)
            records = dict(reused)
            for c in build:
                record = build_standard(stage,plans[c],prepared[c],inspect,exists,execute)
                artifacts.publish(record, host.podman, root=host.data)
                records[c] = record
                show({"operation": "built", "component": c,
                      "image_id": record["output_image_id"], "deployment_authorized": False})
            residue, retention = dispose(host, stage, original, before, pending,
                                         plans, prepared, build, counter)
            return {"operation": "provision", "images": {
                c: records[c]["output_image_id"] for c in components},
                "built": build, "temporary_inputs_retained": str(stage) if stage.exists() else None,
                "new_container_residue": residue, "retention_reason": retention,
                "deployment_changes": False}
        finally:
            if stage.exists():
                print("Temporary provisioning inputs retained: "+str(stage),
                      file=sys.stderr, flush=True)
