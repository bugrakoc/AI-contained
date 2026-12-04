# SPDX-License-Identifier: GPL-3.0-only
"""Private local artifact receipts; not independent supply-chain attestation."""
import os
from pathlib import Path
from lifecycle import core_build, execution_build, preview
from lifecycle import migration_config as cfg, migration_registry as reg
from lifecycle import package_operations as ops, migration_diagnostics as diagnostic
from lifecycle import migration_commands as commands

Error = core_build.BuildError
PINS = dict(core_build.PINS, execution=execution_build.PIN)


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
    if base["reference"] != PINS[component]:
        raise Error("New artifact receipt does not match reviewed base pin")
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
        for component, ref in PINS.items():
            if exists(ref):
                (execution_build.base if component == "execution" else
                 lambda inspect: core_build.local_base(component, inspect))(
                    lambda x: core_build.image_info(podman, x))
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
            if item["component"] == "execution":
                execution_build.base(inspect)
            else:
                core_build.local_base(item["component"], inspect)
        show({"operation": "pull-bases", "outcome": "passed", "deployment_changes": False})
    return 0
