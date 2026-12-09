# SPDX-License-Identifier: GPL-3.0-only
"""S3 customization: reviewed standard base, one offline derivative, ordinary receipts."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from lifecycle import artifacts, core_build, execution_build as files, package_review, preview, provision
from lifecycle.host import HostError

Error = core_build.BuildError
OPERATION = "offline-execution-customization"
INSTALLER = "execution/package-install-v1.py"
RECIPE = b"""ARG BASE_IMAGE
FROM \x24{BASE_IMAGE}
USER 0:0
COPY install.py /opt/ai-contained/package-install-v1.py
RUN python -I /opt/ai-contained/package-install-v1.py
USER 1001:0
"""
WHEEL = re.compile(r"([A-Za-z0-9_]+)-([A-Za-z0-9.!+_]+)(?:-[0-9][A-Za-z0-9_]*)?-[A-Za-z0-9_.]+-[A-Za-z0-9_.]+-[A-Za-z0-9_.]+\.whl")


def request(specs):
    rows = []
    for spec in specs:
        name, sep, version = spec.partition("==")
        rows.append({"name": name, "version": version if sep else None})
    return package_review.request({"schema": 1, "ecosystem": "python", "packages": rows})


def image_config(podman, image):
    config = json.loads(podman("image", "inspect", "--format", "{{json .Config}}", image))
    if not isinstance(config, dict) or config.get("User") != "1001:0":
        raise Error("Unexpected Execution image configuration")
    labels = config.pop("Labels", {}) or {}
    if not isinstance(labels, dict):
        raise Error("Unexpected image labels")
    return config


def standard_base(root, image, podman):
    if not artifacts.valid_digest(image):
        raise Error("Select a full standard Execution image ID")
    path = artifacts.safe_dir(root/"artifacts", private=True)/(image+".json")
    record = artifacts.read_receipt(path)
    if record.get("plan", {}).get("operation") != "offline-execution-build":
        raise Error("Customization requires a standard Execution base, not a derivative")
    if artifacts.validate_record(record, podman) != ("execution", image):
        raise Error("Standard base receipt differs")
    plan = record["plan"]
    inputs = plan.get("acquisition", {}).get("inputs", {})
    if ("experimental" in plan or any(inputs.get(path) != preview.digest((preview.ROOT/path).read_bytes())
            for path in ("execution/Containerfile", "execution/install.sh"))):
        raise Error("Standard base runtime policy differs")
    return {"image_id": image, "build_plan": plan["plan_sha256"]}


def source_inputs():
    return {INSTALLER: preview.digest((preview.ROOT/INSTALLER).read_bytes()),
            "Containerfile": preview.digest(RECIPE)}


def lock_bytes(rows):
    return "".join(row["name"]+"=="+row["version"]+" --hash=sha256:"+row["sha256"]+"\n"
                   for row in rows).encode("ascii")


def wheel_rows(directory, requested):
    files.directory(directory)
    paths = sorted(directory.iterdir())
    if not 1 <= len(paths) <= package_review.MAX_LOCK:
        raise Error("Unexpected wheel count")
    rows = []
    total = 0
    for path in paths:
        match = WHEEL.fullmatch(path.name)
        if match is None:
            raise Error("Unexpected wheel filename")
        digest, size = files.archive_digest(path, files.MAX_BYTES-total)
        total += size
        rows.append({"name": package_review.name(match[1].lower(), "python"),
                     "version": match[2], "sha256": digest})
    rows = package_review.review_lock(rows, requested)
    if {row["name"] for row in rows} != {row["name"] for row in requested["packages"]}:
        raise Error("Unrequested wheels")
    return rows


def plan_for(base, requested, rows, inputs):
    plan = {"schema": 1, "operation": OPERATION, "component": "execution",
            "base": base, "request": requested, "lock": rows, "inputs": inputs,
            "pull": "never", "network": "none", "deploy": False}
    plan["candidate"] = "localhost/ai-contained-execution:custom-"+core_build.canonical(plan)[:24]
    plan["plan_sha256"] = core_build.canonical(plan)
    return plan


def validate_plan(plan):
    if not isinstance(plan, dict) or set(plan) != {"schema","operation","component","base",
            "request","lock","inputs","pull","network","deploy","candidate","plan_sha256"}:
        raise Error("Invalid customization plan fields")
    base = plan["base"]
    if (not isinstance(base, dict) or set(base) != {"image_id","build_plan"}
            or not all(artifacts.valid_digest(v) for v in base.values())):
        raise Error("Invalid customization base")
    requested = package_review.request(plan["request"])
    if requested["ecosystem"] != "python":
        raise Error("Unsupported customization ecosystem")
    rows = package_review.review_lock(plan["lock"], requested)
    if {r["name"] for r in rows} != {r["name"] for r in requested["packages"]}:
        raise Error("Unrequested Python lock entry")
    if plan != plan_for(base, requested, rows, source_inputs()):
        raise Error("Customization plan or reviewed installer differs")


def verify_image(root, plan, image, podman):
    validate_plan(plan)
    base = plan["base"]
    if (image == base["image_id"]
            or standard_base(root, base["image_id"], podman) != base
            or image_config(podman, image) != image_config(podman, base["image_id"])):
        raise Error("Customization base or inherited runtime configuration differs")


def verify_bundle(bundle, plan):
    files.directory(bundle)
    if ({p.name for p in bundle.iterdir()} != {"wheels","requirements.lock"}
            or wheel_rows(bundle/"wheels", plan["request"]) != plan["lock"]
            or files.regular(bundle/"requirements.lock", 65536) != lock_bytes(plan["lock"])):
        raise Error("Customization bundle differs from reviewed inputs")


def acquire(bundle, base, requested, execute):
    bundle.mkdir(mode=0o700)
    (bundle/"wheels").mkdir(mode=0o700)
    specs = [r["name"]+("=="+r["version"] if r["version"] is not None else "")
             for r in requested["packages"]]
    execute("run", "--rm", "--pull=never", "--network=pasta",
            "--userns=keep-id:uid=1001,gid=0", "--user=1001:0", "--read-only",
            "--cap-drop=all", "--security-opt=no-new-privileges", "--http-proxy=false",
            "--env-host=false", "--image-volume=ignore", "--memory=2g",
            "--memory-swap=2g", "--pids-limit=128",
            "--tmpfs", "/tmp:rw,nodev,nosuid,size=512m", "--env", "HOME=/tmp",
            "--env", "PIP_CONFIG_FILE=/dev/null", "--volume", str(bundle)+":/bundle:rw,Z",
            "--entrypoint", "python", base["image_id"], "-I", "-m", "pip", "--isolated",
            "--disable-pip-version-check", "--no-cache-dir", "download", "--no-input",
            "--no-deps", "--only-binary=:all:", "--index-url", "https://pypi.org/simple",
            "--dest", "/bundle/wheels", *specs)
    rows = wheel_rows(bundle/"wheels", requested)
    (bundle/"requirements.lock").write_bytes(lock_bytes(rows))
    return rows


def smoke(image, rows, execute):
    # No workspace or credentials; metadata check under the runtime user.
    script = ("import importlib.metadata as m,json,sys;"
              "assert all(m.version(n)==v for n,v in json.loads(sys.argv[1]).items())")
    execute("run", "--rm", "--pull=never", "--network=none", "--read-only",
            "--user=1001:0", "--cap-drop=all", "--security-opt=no-new-privileges",
            "--http-proxy=false", "--env-host=false", "--image-volume=ignore",
            "--memory=2g", "--memory-swap=2g", "--pids-limit=128",
            "--tmpfs", "/tmp:rw,nodev,nosuid,size=64m",
            "--entrypoint", "/opt/ai-contained/packages-v1/bin/python", image,
            "-I", "-c", script, json.dumps({r["name"]:r["version"] for r in rows}))


def customize(host, image, specs, *, apply, ask, show, exists=provision.image_exists,
              lock=core_build.lock_runtime, staging=provision.temporary_root):
    host.host_check()
    requested = request(specs)
    base = standard_base(host.data, image, host.podman)
    inputs = source_inputs()
    config = image_config(host.podman, image)
    reviewed = {"operation": "customize-execution", "base":base, "request":requested,
                "inputs":inputs, "downloads":False, "acquisition_requires_approval":True,
                "dependency_policy":"Explicit wheels only; missing dependencies refused",
                "deployment_changes":False}
    show(reviewed)
    if not apply:
        return reviewed
    if not ask("ACQUIRE"):
        raise HostError("Customization acquisition not authorized")
    def unchanged():
        if (standard_base(host.data,image,host.podman)!=base or source_inputs()!=inputs
                or image_config(host.podman,image)!=config):
            raise Error("Customization base or sources changed")
    with lock():
        host.host_check()
        unchanged()
        before = provision.containers(host)
        stage = Path(tempfile.mkdtemp(prefix="stage-",dir=staging()))
        original = stage.stat()
        count = 0
        def execute(*args):
            nonlocal count
            count += 1
            print("Customization: Podman "+args[0]+" (step "+str(count)+")",file=sys.stderr,flush=True)
            files.execute_logged(stage/("step-"+str(count)+".log"),*args)
        try:
            bundle = stage/"bundle"
            rows = acquire(bundle,base,requested,execute)
            plan = plan_for(base,requested,rows,inputs)
            validate_plan(plan)
            verify_bundle(bundle,plan)
            inspect = lambda ref: core_build.image_info(host.podman,ref)
            record = provision.existing(host,plan,inspect,exists)
            built = record is None
            show({"operation":"build","plans":[plan] if built else [],
                  "reused_image":None if built else record["output_image_id"],
                  "downloads":False,"deployment_changes":False,
                  "temporary_inputs":str(stage),"dispose_after_success":True})
            if built and not ask("BUILD"):
                raise HostError("Customization build not authorized")
            unchanged()
            verify_bundle(bundle,plan)
            if built:
                if exists(plan["candidate"]):
                    raise Error("Candidate already exists")
                context = stage/"context"
                context.mkdir(mode=0o700)
                script = (preview.ROOT/INSTALLER).read_bytes()
                if preview.digest(script)!=inputs[INSTALLER]:
                    raise Error("Installer source changed")
                (context/"install.py").write_bytes(script)
                (context/"Containerfile").write_bytes(RECIPE)
                iid = stage/"image-id"
                execute("build","--pull=never","--network=none","--http-proxy=false",
                        "--no-cache","--layers=false","--rm=true","--force-rm=true",
                        "--platform","linux/amd64","--memory=2g","--memory-swap=2g",
                        "--iidfile",str(iid),"--build-arg","BASE_IMAGE="+image,
                        "--volume",str(bundle)+":/bundle:ro,Z",
                        "--label","io.ai-contained.component=execution",
                        "--label","io.ai-contained.build-plan="+plan["plan_sha256"],
                        "--tag",plan["candidate"],"--file",str(context/"Containerfile"),str(context))
                output = preview.normalize_id(files.regular(iid,256).decode().strip())
                if inspect(output)!=inspect(plan["candidate"]):
                    raise Error("Customization output identity differs")
                verify_image(host.data,plan,output,host.podman)
                smoke(output,rows,execute)
                unchanged()
                verify_bundle(bundle,plan)
                record={"schema":1,"kind":"local-controlled-build-record","plan":plan,
                        "output_image_id":output,"platform":"linux/amd64","runtime_validated":False,
                        "independent_attestation":False,"deployment_authorized":False}
                artifacts.publish(record,host.podman,root=host.data)
            # Same conservative, single-operation disposal principle as standard provisioning.
            residue=sorted(provision.containers(host)-before)
            current=stage.lstat()
            expected={"bundle"}|{"step-"+str(n)+".log" for n in range(1,count+1)}
            if built:
                expected|={"context","image-id"}
            if (not residue and stage.resolve()==stage and
                    (current.st_dev,current.st_ino)==(original.st_dev,original.st_ino)
                    and shutil.rmtree.avoids_symlink_attacks
                    and {p.name for p in stage.iterdir()}==expected
                    and provision.stage_unmounted(host,stage,before)):
                verify_bundle(bundle,plan)
                if built:
                    files.directory(context)
                    if ({p.name for p in context.iterdir()}!={"install.py","Containerfile"}
                            or files.regular(context/"install.py",1024**2)!=script
                            or files.regular(context/"Containerfile",1024**2)!=RECIPE):
                        raise Error("Unexpected customization context; retain stage")
                    files.regular(iid,256)
                for n in range(1,count+1):
                    # Check metadata only; logs can be large.
                    log=stage/("step-"+str(n)+".log")
                    info=log.lstat()
                    import stat
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                            or info.st_uid!=os.getuid() or info.st_mode&0o077):
                        raise Error("Unexpected customization log; retain stage")
                shutil.rmtree(stage)
            return {"operation":"customize-execution","image_id":record["output_image_id"],
                    "built":built,"deployment_changes":False,"new_container_residue":residue,
                    "temporary_inputs_retained":str(stage) if stage.exists() else None}
        finally:
            if stage.exists():
                print("Temporary customization inputs retained: "+str(stage),file=sys.stderr,flush=True)
