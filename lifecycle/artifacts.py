# SPDX-License-Identifier: GPL-3.0-only
"""Private local artifact receipts; not independent supply-chain attestation."""
import os
from pathlib import Path
from lifecycle import core_build, lean_core_build, execution_build, preview, webui_core_build
import re
from lifecycle import migration_config as cfg, migration_registry as reg
from lifecycle import package_operations as ops, migration_diagnostics as diagnostic
from lifecycle import migration_commands as commands

Error = core_build.BuildError
PINS = dict(lean_core_build.PINS, execution=execution_build.PIN)


def base_references(component):
    return (PINS[component], lean_core_build.OLLAMA) if component == "inference" else (PINS[component],)


def verify_base(component, ref, inspect):
    if ref not in base_references(component):
        raise Error("Unexpected reviewed base reference")
    if component == "execution":
        return execution_build.base(inspect)
    if component == "inference":
        return lean_core_build.base(ref, inspect)
    return core_build.local_base(component, inspect)


def root_path():
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not base.is_absolute() or base.resolve() != base:
        raise Error("Canonical absolute XDG_DATA_HOME required")
    return base / "ai-contained"


def private_directory(path):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise Error("Unsafe artifact directory")
    if not path.exists():
        private_directory(path.parent) if not path.parent.exists() else cfg.safe_dir(path.parent)
        path.mkdir(mode=0o700)
        cfg.sync_dir(path.parent)
    return cfg.safe_dir(path, private=True)


def validate_record_metadata(record):
    fields = {"schema", "kind", "plan", "output_image_id", "platform",
              "runtime_validated", "independent_attestation", "deployment_authorized"}
    if (not isinstance(record, dict) or set(record) != fields
            or record["schema"] != 1 or record["kind"] != "local-controlled-build-record"
            or record["platform"] != "linux/amd64"
            or any(record[k] is not False for k in ("runtime_validated", "independent_attestation", "deployment_authorized"))):
        raise Error("Invalid local build receipt")
    plan = record["plan"]
    if not isinstance(plan, dict):
        raise Error("Invalid offline build plan")
    component = plan.get("component")
    image = record["output_image_id"]
    digest = plan.get("plan_sha256")
    if (component not in PINS or not reg.valid_digest(image) or not reg.valid_digest(digest)
            or core_build.canonical({k:v for k,v in plan.items() if k != "plan_sha256"}) != digest
            or plan.get("operation") != ("offline-execution-build" if component == "execution" else "offline-core-build")
            or plan.get("pull") != "never" or plan.get("network") != "none" or plan.get("deploy") is not False):
        raise Error("Invalid offline build plan")
    acquisition = plan.get("acquisition") if component == "execution" else plan
    base = acquisition.get("base") if isinstance(acquisition, dict) else None
    if not isinstance(base, dict):
        raise Error("Missing build base")
    # The recorded digest is immutable; future reviewed lock revisions can
    # differ from today's pins. At publication require the current pin.
    if not isinstance(base.get("reference"), str) or "@sha256:" not in base["reference"]:
        raise Error("Build base is not digest pinned")
    source = plan.get("ollama_source")
    if source is not None or base["reference"].startswith("docker.io/library/python@"):
        if (component != "inference" or not isinstance(source, dict)
                or set(source) != {"reference", "id", "platform"}
                or set(base) != {"reference", "id", "platform"}
                or not isinstance(source["reference"], str)
                or not re.fullmatch(r"docker\.io/ollama/ollama@sha256:[0-9a-f]{64}", source["reference"])
                or not re.fullmatch(r"docker\.io/library/python@sha256:[0-9a-f]{64}", base["reference"])
                or not all(reg.valid_digest(x["id"]) and x["platform"] == "linux/amd64" for x in (base, source))
                or base["id"] == source["id"]):
            raise Error("Invalid two-pin Inference build receipt")
    if component == "inference" and isinstance(source, dict) and source["reference"] == lean_core_build.OLLAMA:
        if plan.get("security") != lean_core_build.security_plan(lean_core_build.security_inputs()):
            raise Error("Inference security archive plan differs")
    return component, image


def validate_record(record, podman):
    component, image = validate_record_metadata(record)
    digest = record["plan"]["plan_sha256"]
    info = core_build.image_info(podman, image)
    labels = __import__("json").loads(podman("image", "inspect", "--format", "{{json .Labels}}", image))
    if ((preview.normalize_id(info["id"]), info["os"], info["arch"]) != (image, "linux", "amd64")
            or labels.get("io.ai-contained.component") != component
            or labels.get("io.ai-contained.build-plan") != digest):
        raise Error("Local artifact identity or build label differs")
    return component, image


def publish(record, podman, *, root=None):
    component, image = validate_record(record, podman)
    plan = record["plan"]
    base = plan["acquisition"]["base"] if component == "execution" else plan["base"]
    if (base["reference"] != PINS[component] or "experimental" in plan
            or (component == "inference" and
                plan.get("ollama_source", {}).get("reference") != lean_core_build.OLLAMA)):
        raise Error("New artifact receipt does not match reviewed base pins")
    if component == "webui":
        current, _ = webui_core_build.prepare(lambda ref: core_build.image_info(podman, ref))
        if plan != current:
            raise Error("New WebUI artifact receipt does not match current reviewed security plan")
    root = root_path() if root is None else root
    private_directory(root)
    directory = private_directory(root / "artifacts")
    path = directory / (image + ".json")
    if os.path.lexists(path):
        if reg.read(path) != record:
            raise Error("Conflicting local artifact receipt")
    else:
        reg.write(path, record)


def read(root, image, component, podman):
    if not reg.valid_digest(image):
        raise Error("Select a full immutable local artifact ID")
    directory = cfg.safe_dir(root / "artifacts", private=True)
    record = reg.read(directory / (image + ".json"))
    if validate_record(record, podman) != (component, image):
        raise Error("Artifact receipt component or image differs")
    return record


def list_records(root, podman):
    directory = root / "artifacts"
    if not os.path.lexists(directory):
        return []
    cfg.safe_dir(directory, private=True)
    result = []
    for path in sorted(directory.iterdir()):
        if path.suffix != ".json" or not reg.valid_digest(path.stem):
            raise Error("Unexpected artifact record path")
        record = reg.read(path)
        if record.get("output_image_id") != path.stem:
            raise Error("Artifact receipt name differs")
        component = record["plan"]["component"]
        # Retired/missing images stay documented, not silently rediscovered.
        result.append({"component": component, "image_id": path.stem,
                       "build_plan": record["plan"]["plan_sha256"],
                       "candidate": record["plan"]["candidate"]})
    return result


def pull_bases(podman, exists, host_check, ask, show, *, apply=False, interactive=False,
               lock=diagnostic.lock_runtime, run=commands.invoke):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    def current():
        host_check()
        wanted = []
        for component in PINS:
            for ref in base_references(component):
                if exists(ref):
                    verify_base(component, ref, lambda x: core_build.image_info(podman, x))
                else:
                    wanted.append({"component": component, "reference": ref})
        return ops.seal({"schema": 1, "operation": "pull-bases", "pulls": wanted,
                         "platform": "linux/amd64", "deployment_changes": False})
    with lock():
        reviewed = current()
    if not apply or not reviewed["pulls"]:
        show(reviewed)
        return 0
    ops.approve(reviewed, "PULL-BASES", ask, show, interactive=interactive)
    with lock():
        if current() != reviewed:
            raise Error("Base acquisition plan changed")
        root = private_directory(root_path())
        for item in reviewed["pulls"]:
            ref = item["reference"]
            run(("podman", "--remote=false", "pull", "--platform", "linux/amd64", ref), root, 1800)
            inspect = lambda x: core_build.image_info(podman, x)
            verify_base(item["component"], ref, inspect)
        show({"operation": "pull-bases", "outcome": "passed", "deployment_changes": False})
    return 0
