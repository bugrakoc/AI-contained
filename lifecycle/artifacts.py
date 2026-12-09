# SPDX-License-Identifier: GPL-3.0-only
"""Private local artifact receipts; not independent supply-chain attestation."""
import json
import os
import stat
from pathlib import Path
from lifecycle import core_build, lean_core_build, execution_build, preview, webui_core_build
import re

Error = core_build.BuildError
PINS = dict(lean_core_build.PINS, execution=execution_build.PIN)


# Keep receipt I/O independent of historical migration records.
RECEIPT_LIMIT = 1024 * 1024


def safe_dir(path, private=False):
    path = Path(path)
    if not path.is_absolute():
        raise Error("Unsafe configuration directory: absolute path required")
    if path.resolve() != path:
        raise Error("Unsafe configuration directory: symbolic-link or noncanonical ancestors unsupported; review canonical path without modifying deployed configuration")
    for parent in (path, *path.parents):
        info = parent.lstat()
        # The sticky root-owned temporary directory is allowed only as an
        # ancestor, not a bundle root or writable configuration parent.
        sticky = parent != path and info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                or (info.st_mode & 0o022 and not sticky)):
            raise Error("Unsafe configuration ancestor")
    info = path.lstat()
    if info.st_uid != os.getuid() or (private and info.st_mode & 0o077):
        raise Error("Configuration directory ownership or permissions mismatch")
    return path

def read_file(path, private=False):
    safe_dir(path.parent, private)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_size > RECEIPT_LIMIT
                or info.st_mode & (0o7022 | (0o077 if private else 0))):
            raise Error("Unsafe configuration file")
        data = f.read(RECEIPT_LIMIT + 1)
        after = os.fstat(f.fileno())
        if len(data) > RECEIPT_LIMIT or (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise Error("Configuration changed during read")
    return data, stat.S_IMODE(info.st_mode)

def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def write_exclusive(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    sync_dir(path.parent)


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def read_receipt(path):
    raw, mode = read_file(path, private=True)
    if mode != 0o600:
        raise Error("Unsafe artifact receipt mode")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise Error("Duplicate artifact receipt field")
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        raise Error("Malformed artifact receipt") from None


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
        private_directory(path.parent) if not path.parent.exists() else safe_dir(path.parent)
        path.mkdir(mode=0o700)
        sync_dir(path.parent)
    return safe_dir(path, private=True)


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
    if (component not in PINS or not valid_digest(image) or not valid_digest(digest)
            or core_build.canonical({k:v for k,v in plan.items() if k != "plan_sha256"}) != digest
            or plan.get("operation") not in (("offline-execution-build", "offline-execution-customization") if component == "execution" else ("offline-core-build",))
            or plan.get("pull") != "never" or plan.get("network") != "none" or plan.get("deploy") is not False):
        raise Error("Invalid offline build plan")
    if plan.get("operation") == "offline-execution-customization":
        from lifecycle import customize
        customize.validate_plan(plan)
        return component, image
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
                or not all(valid_digest(x["id"]) and x["platform"] == "linux/amd64" for x in (base, source))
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
    root = root_path() if root is None else root
    if plan.get("operation") == "offline-execution-customization":
        from lifecycle import customize
        customize.verify_image(root, plan, image, podman)
    else:
        base = plan["acquisition"]["base"] if component == "execution" else plan["base"]
        if (base["reference"] != PINS[component] or "experimental" in plan
            or (component == "inference" and
                plan.get("ollama_source", {}).get("reference") != lean_core_build.OLLAMA)):
            raise Error("New artifact receipt does not match reviewed base pins")
    if component == "webui":
        current, _ = webui_core_build.prepare(lambda ref: core_build.image_info(podman, ref))
        if plan != current:
            raise Error("New WebUI artifact receipt does not match current reviewed security plan")
    private_directory(root)
    directory = private_directory(root / "artifacts")
    path = directory / (image + ".json")
    if os.path.lexists(path):
        if read_receipt(path) != record:
            raise Error("Conflicting local artifact receipt")
    else:
        write_exclusive(path, json.dumps(record, sort_keys=True).encode())


def read(root, image, component, podman):
    if not valid_digest(image):
        raise Error("Select a full immutable local artifact ID")
    directory = safe_dir(root / "artifacts", private=True)
    record = read_receipt(directory / (image + ".json"))
    if validate_record(record, podman) != (component, image):
        raise Error("Artifact receipt component or image differs")
    if record["plan"].get("operation") == "offline-execution-customization":
        from lifecycle import customize
        customize.verify_image(root, record["plan"], image, podman)
    return record


def list_records(root, podman):
    directory = root / "artifacts"
    if not os.path.lexists(directory):
        return []
    safe_dir(directory, private=True)
    result = []
    for path in sorted(directory.iterdir()):
        if path.suffix != ".json" or not valid_digest(path.stem):
            raise Error("Unexpected artifact record path")
        record = read_receipt(path)
        if record.get("output_image_id") != path.stem:
            raise Error("Artifact receipt name differs")
        component = record["plan"]["component"]
        # Retired/missing images stay documented, not silently rediscovered.
        result.append({"component": component, "image_id": path.stem,
                       "build_plan": record["plan"]["plan_sha256"],
                       "candidate": record["plan"]["candidate"]})
    return result


def material_plan(plan):
    """Compare build inputs, not historical CLI implementation hashes."""
    result = {k: v for k, v in plan.items() if k not in
              ("candidate", "plan_sha256", "implementation")}
    if "inputs" in result:
        result["inputs"] = {k: v for k, v in result["inputs"].items()
                            if k not in ("ai-contained", "lifecycle/core_build.py",
                                         "lifecycle/lean_core_build.py",
                                         "lifecycle/webui_core_build.py")}
    return result


def standard_matches(plan, component):
    """Match reviewed inputs using recorded base facts, without base pulls.

    This is local controlled-build evidence, not fresh base inspection or
    independent attestation. Verify the output and receipt separately.
    """
    if plan.get("component") != component or "experimental" in plan:
        return False
    standard = plan.get("acquisition") if component == "execution" else plan
    if not isinstance(standard, dict):
        return False
    if plan.get("operation") != ("offline-execution-build" if component == "execution"
                                 else "offline-core-build"):
        return False
    bases = [standard.get("base")]
    if component == "inference":
        bases.append(standard.get("ollama_source"))
    if any(not isinstance(b, dict) or set(b) != {"reference", "id", "platform"}
           or not valid_digest(b["id"]) or b["platform"] != "linux/amd64" for b in bases):
        return False
    if tuple(b["reference"] for b in bases) != base_references(component):
        return False

    def recorded(ref):
        for b in bases:
            if ref in (b["reference"], b["id"]):
                return {"id": b["id"], "os": "linux", "arch": "amd64",
                        "repo_digests": [b["reference"]]}
        raise Error("Receipt lacks reviewed base")

    try:
        if component == "execution":
            current, files, _ = execution_build.prepare(recorded)
            if material_plan(standard) != material_plan(current):
                return False
            if core_build.canonical({k:v for k,v in standard.items()
                                     if k != "plan_sha256"}) != standard.get("plan_sha256"):
                return False
            bundle = plan.get("bundle")
            if not isinstance(bundle, dict) or set(bundle) != {"archives", "archive_bytes"}:
                return False
            archives = bundle["archives"]
            apt, wheels = execution_build.locks(files)
            return (isinstance(archives, dict)
                    and type(bundle["archive_bytes"]) is int
                    and 0 < bundle["archive_bytes"] <= execution_build.MAX_BYTES
                    and all(execution_build.ARCHIVE.fullmatch(k) and valid_digest(v)
                            for k,v in archives.items())
                    and sum(k.startswith("debs/") for k in archives) == len(apt)
                    and sorted(v for k,v in archives.items() if k.startswith("wheels/")) == sorted(wheels))
        current, _ = lean_core_build.prepare(component, recorded)
        return material_plan(plan) == material_plan(current)
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def eligible(root, component, podman, exists, matches, *, preferred=None):
    """Scan existing private receipts; no registry, tag adoption, or acquisition."""
    directory = root / "artifacts"
    if not os.path.lexists(directory):
        return None
    safe_dir(directory, private=True)
    candidates = []
    for path in sorted(directory.iterdir()):
        if path.suffix != ".json" or not valid_digest(path.stem):
            continue
        try:
            record = read_receipt(path)
            plan = record["plan"]
            if record["output_image_id"] != path.stem or not matches(plan, component):
                continue
            if not exists(path.stem):
                continue
            record = read(root, path.stem, component, podman)
            if matches(record["plan"], component):
                candidates.append(record)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    if preferred:
        for record in candidates:
            if record["output_image_id"] == preferred:
                return record
    if not candidates:
        return None
    def identity(record):
        plan = record["plan"]
        body = material_plan(plan)
        if "acquisition" in body:
            body["acquisition"] = material_plan(body["acquisition"])
        if plan.get("operation") == "offline-execution-customization":
            # An explicit version and an unversioned request may resolve to
            # identical bytes. Preserve requested package names and exact lock.
            from lifecycle import customize
            body["request"] = {kind: sorted(row["name"] for row in req["packages"])
                               for kind, req in customize.selections(plan["request"]).items()}
        return core_build.canonical(body)
    if len({identity(r) for r in candidates}) != 1:
        raise Error("Multiple reviewed artifacts with different inputs; select an exact version or image")
    return candidates[0]
