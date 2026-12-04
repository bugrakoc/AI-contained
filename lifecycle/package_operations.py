# SPDX-License-Identifier: GPL-3.0-only
"""M3.4 v1: approval-bound Python wheel acquisition and offline candidate builds.

No deployment operation is exposed. Only the trusted local CLI calls this
module. A TTY is an operator interaction boundary, not proof of humanity
against arbitrary code already running as the host user.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import time

from lifecycle import core_build, execution_build as old, migration_diagnostics, package_review, package_state, preview
from lifecycle import cache_ownership as ownership

Error = core_build.BuildError
MAX_BYTES = 2 * 1024**3
WHEEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+%-]{0,239}\.whl")
ROOT = preview.ROOT
RECIPE = b"""ARG BASE_IMAGE
FROM \x24{BASE_IMAGE}
USER 0:0
COPY install.py /opt/ai-contained/package-install-v1.py
RUN python -I /opt/ai-contained/package-install-v1.py
USER 1001:0
"""
# No changes to the runtime entrypoint, CMD, PATH, env, ports or mounts.
INSTALL = "execution/package-install-v1.py"


def read_review(path):
    # The operator supplies the file path explicitly. Request JSON cannot
    # name a filesystem object. Refuse all links and special files.
    path = Path(path).absolute()
    if path.resolve() != path:
        raise Error("Linked package review path refused")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o022):
            raise Error("Unsafe package review file")
        return package_review.decode(stream)


def cache_path():
    parent = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    path = parent / "ai-contained" / "packages-v1"
    if (not path.is_absolute() or not preview.SAFE_PATH.fullmatch(str(path))
            or ".." in path.parts or path.resolve() != path):
        raise Error("Unsafe package cache path")
    return path


def private_root(root, create=False):
    if root.resolve() != root or not root.is_absolute() or not preview.SAFE_PATH.fullmatch(str(root)):
        raise Error("Unsafe package cache path")
    if create:
        root.parent.parent.mkdir(mode=0o700, exist_ok=True)
    old.directory(root.parent.parent)
    old.private(root.parent, create)
    old.private(root, create)


def inputs():
    result = package_review.source_hashes()
    for path in ("lifecycle/package_operations.py", "lifecycle/package_cli.py",
                 "lifecycle/migration_status.py", "lifecycle/package_state.py",
                 "lifecycle/cache_ownership.py", "lifecycle/cache_cleanup.py",
                 "lifecycle/cache_reuse.py", "lifecycle/cache_retention.py",
                 "lifecycle/cache_inventory.py", "lifecycle/cache_eviction.py", "lifecycle/cache_images.py", "lifecycle/cache_diagnostics.py", INSTALL):
        result[path] = preview.digest((ROOT / path).read_bytes())
    result["recipe"] = preview.digest(RECIPE)
    return result


def seal(body):
    return dict(body, plan_sha256=core_build.canonical(body))


def acquisition_plan(value, evidence, observed, source=inputs):
    state = package_state.mode(observed)
    review = package_review.plan_report(value, evidence, inputs=source)
    if review["request"]["ecosystem"] != "python":
        raise Error("APT acquisition is not implemented; request review only")
    return seal({"schema": 1, "operation": "python-wheel-acquisition-v1",
                 "review": review, "transaction": observed["transaction"],
                 "deployment_state": state,
                 "acquisition": {"index": "https://pypi.org/simple", "binary_only": True,
                                 "dependencies": "operator-supplied complete exact lock; no online resolution",
                                 "wheel_policy": "No startup hooks, .data relocation or executable entry points",
                                 "network": "pasta", "pull": "never",
                                 "archive_limit_bytes": MAX_BYTES},
                 "activation_authorized": False})


def lock_bytes(plan):
    return "".join(row["name"] + "==" + row["version"] + " --hash=sha256:" +
                   row["sha256"] + "\n" for row in plan["review"]["lock"]).encode("ascii")


def verify_bundle(bundle, plan):
    old.directory(bundle)
    if {p.name for p in bundle.iterdir()} != {"requirements.lock", "wheels"}:
        raise Error("Incomplete or unexpected package bundle")
    if old.regular(bundle / "requirements.lock", package_review.MAX_INPUT) != lock_bytes(plan):
        raise Error("Package lock bytes changed")
    wheels = bundle / "wheels"
    old.directory(wheels)
    paths = list(wheels.iterdir())
    expected = sorted(row["sha256"] for row in plan["review"]["lock"])
    if len(paths) != len(expected):
        raise Error("Unexpected wheel count")
    inventory = {}
    total = 0
    for path in sorted(paths):
        if not WHEEL.fullmatch(path.name):
            raise Error("Unexpected wheel filename")
        digest, size = old.archive_digest(path, MAX_BYTES - total)
        inventory[path.name] = {"sha256": digest, "bytes": size}
        total += size
    if sorted(row["sha256"] for row in inventory.values()) != expected:
        raise Error("Wheel bytes differ from reviewed lock")
    return {"wheels": inventory, "archive_bytes": total}


def slot_path(root, plan):
    digest = plan["plan_sha256"]
    if not package_review.HASH.fullmatch(digest):
        raise Error("Invalid acquisition identity")
    return root / digest


def read_receipt(path):
    from lifecycle.cache_inventory import record
    return record(path)


def cached(root, plan):
    private_root(root)
    slot = slot_path(root, plan)
    old.private(slot)
    if {p.name for p in slot.iterdir()} - {"bundle", "acquisition.json", "build.json"}:
        raise Error("Unexpected package cache contents")
    evidence = verify_bundle(slot / "bundle", plan)
    if read_receipt(slot / "acquisition.json") != {
            "schema": 1, "plan": plan, "bundle": evidence}:
        raise Error("Acquisition receipt differs from verified bundle")
    return slot, evidence


def build_plan(root, plan):
    _, evidence = cached(root, plan)
    return build_plan_from_evidence(plan, evidence)


def build_plan_from_evidence(plan, evidence):
    body = {"schema": 1, "operation": "offline-python-derivative-v1",
            "acquisition": plan, "bundle": evidence,
            "network": "none", "pull": "never", "activation_authorized": False,
            "runtime_python": "unchanged; explicitly invoke /opt/ai-contained/packages-v1/bin/python"}
    body["candidate"] = "localhost/ai-contained-execution:pkg-v1-" + core_build.canonical(body)[:24]
    return seal(body)


def approve(plan, verb, ask, show, *, interactive, nonce=secrets.token_hex, clock=time.monotonic):
    if not interactive:
        raise Error("Interactive operator approval required")
    phrase = verb + " " + plan["plan_sha256"] + " " + nonce(16)
    show({"plan": plan, "approval_phrase": phrase, "approval_expires_seconds": 600,
          "activation_authorized": False})
    start = clock()
    if ask(phrase) != phrase or clock() - start > 600:
        raise Error("Package operation not authorized or approval expired")
    # No reusable token, no approval file, and no CLI yes option.


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def execute(*args):
    # Do not persist arbitrary package or builder output. A failed operation
    # leaves its unique staging directory for explicit inspection.
    env = {k: v for k, v in os.environ.items() if k.lower() not in (
        "http_proxy", "https_proxy", "all_proxy", "no_proxy")}
    try:
        result = subprocess.run(("podman", "--remote=false", *args), env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=1800, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise Error("Package Podman operation interrupted or unavailable") from None
    if result.returncode:
        raise ownership.RunnerFailed("Package Podman operation failed; use cache clean --dry-run")


def check_cleanup_binding(cleanup, scope):
    if (cleanup is None) != (scope is None):
        raise Error("Automatic cleanup requires a bound approval scope")


def approval_plan(plan, cleanup, reuse=None):
    if cleanup is None and reuse is None:
        return plan
    return seal({"schema": 1, "operation": "package-operation-with-cache-v1",
                 "package_plan": plan, "verified_bundle": reuse,
                 "automatic_cleanup": cleanup, "activation_authorized": False})


@contextmanager
def disposable(operation, cleanup, show):
    """Finish only this operation, under its existing approval and lock."""
    try:
        yield
    finally:
        if cleanup is not None:
            try:
                cleanup(operation)
            except Exception:
                # Never mask original package failure or misreport a completed
                # build as failed because its optional cleanup was blocked.
                show({"operation": "automatic-disposable-cleanup",
                      "operation_id": operation.record["id"], "cleanup_complete": False,
                      "reason": "Cleanup could not be verified; use cache clean --dry-run",
                      "activation_authorized": False})


def acquire(root, review, ask, show, *, interactive, runner=execute,
            lock=migration_diagnostics.lock_runtime, reuse=False, cleanup=None,
            cleanup_scope=None):
    check_cleanup_binding(cleanup, cleanup_scope)
    if not interactive:
        raise Error("Interactive operator approval required")
    plan = review()
    if reuse:
        from lifecycle import cache_reuse
        import sys
        with lock():
            if review() != plan:
                raise Error("Package acquisition plan changed before cache lookup")
            hit = cache_reuse.existing(root, plan, sys.modules[__name__])
            if hit is not None:
                show(hit)
                return
    approve(approval_plan(plan, cleanup_scope), "ACQUIRE-PACKAGES", ask, show, interactive=interactive)
    with lock():
        if review() != plan:
            raise Error("Package acquisition plan changed after approval")
        private_root(root, create=True)
        slot = slot_path(root, plan)
        if os.path.lexists(slot):
            raise Error("Package bundle already exists; no overwrite")
        operation = ownership.Operation(root, "python-acquire", plan)
        with disposable(operation, cleanup, show):
            stage = operation.stage
            bundle = stage / "bundle"
            bundle.mkdir(mode=0o700)
            (bundle / "wheels").mkdir(mode=0o700)
            (bundle / "requirements.lock").write_bytes(lock_bytes(plan))
            # No host workspace, credentials, engine socket or GPU mounted.
            # keep-id gives only the dedicated output directory write access.
            operation.run(runner, "run", "--rm", "--name", operation.record["container"],
                   "--pull=never", "--network=pasta", "--userns=keep-id:uid=1001,gid=0",
                   "--user=1001:0", "--read-only", "--cap-drop=all",
                   "--security-opt=no-new-privileges", "--http-proxy=false",
                   "--memory=2g", "--memory-swap=2g", "--pids-limit=128",
                   "--tmpfs", "/tmp:rw,nodev,nosuid,size=512m",
                   "--env", "HOME=/tmp", "--env", "PIP_CONFIG_FILE=/dev/null",
                   "--volume", str(bundle) + ":/bundle:rw,Z", "--entrypoint", "python",
                   plan["review"]["base"]["image_id"], "-I", "-m", "pip", "--isolated",
                   "--disable-pip-version-check", "--no-cache-dir", "download",
                   "--no-input", "--no-deps", "--only-binary=:all:", "--require-hashes",
                   "--index-url", "https://pypi.org/simple", "--dest", "/bundle/wheels",
                   "-r", "/bundle/requirements.lock")
            evidence = verify_bundle(bundle, plan)
            if review() != plan or os.path.lexists(slot):
                raise Error("Package acquisition inputs changed; staging retained")
            old.write_json(stage / "acquisition.json", {"schema": 1, "plan": plan, "bundle": evidence})
            for path in (bundle / "requirements.lock", *(bundle / "wheels").iterdir()):
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
            for path in (bundle / "wheels", bundle, stage):
                fsync_dir(path)
            stage.rename(slot)
            fsync_dir(root)
            operation.published()
            show({"acquisition_complete": True, "bundle": evidence,
                  "acquisition_plan_sha256": plan["plan_sha256"],
                  "activation_authorized": False})


def image_config(query, ref):
    data = json.loads(query("image", "inspect", "--format", "{{json .Config}}", ref))
    if not isinstance(data, dict) or data.get("User") != "1001:0":
        raise Error("Unexpected Execution image configuration")
    # Compare all inherited configuration except labels (the build adds
    # provenance labels). Do not print image environment or config.
    labels = data.pop("Labels", {}) or {}
    if not isinstance(labels, dict):
        raise Error("Malformed image labels")
    return data, labels


def build(root, review, ask, show, query, exists, *, interactive,
          runner=execute, lock=migration_diagnostics.lock_runtime, reuse=False,
          cleanup=None, cleanup_scope=None):
    check_cleanup_binding(cleanup, cleanup_scope)
    if not interactive:
        raise Error("Interactive operator approval required")
    acquisition = review()
    archive_policy = None
    if acquisition.get("archive_lifecycle") == "managed-v1":
        from lifecycle import cache_retention
        archive_policy = cache_retention.policy_from_scope(cleanup_scope)
    plan = build_plan(root, acquisition)
    hit = None
    if reuse:
        from lifecycle import cache_reuse
        import sys
        with lock():
            if review() != acquisition:
                raise Error("Package plan changed before cache verification")
            hit = cache_reuse.verified(root, acquisition, sys.modules[__name__])
    approve(approval_plan(plan, cleanup_scope, hit), "BUILD-PACKAGES", ask, show, interactive=interactive)
    with lock():
        if review() != acquisition or build_plan(root, acquisition) != plan:
            raise Error("Package build inputs changed after approval")
        if reuse and cache_reuse.verified(root, acquisition, sys.modules[__name__]) != hit:
            raise Error("Verified cache changed after build approval")
        slot, _ = cached(root, acquisition)
        if exists(plan["candidate"]) or os.path.lexists(slot / "build.json"):
            raise Error("Candidate or receipt exists; no overwrite")
        base = acquisition["review"]["base"]["image_id"]
        config, _ = image_config(query, base)
        operation = ownership.Operation(root, "python-build", plan)
        with disposable(operation, cleanup, show):
            tmp = operation.stage
            stage = Path(tmp) / "context"
            stage.mkdir(mode=0o700)
            script = (ROOT / INSTALL).read_bytes()
            if preview.digest(script) != acquisition["review"]["inputs"][INSTALL]:
                raise Error("Package installation source changed")
            (stage / "install.py").write_bytes(script)
            (stage / "Containerfile").write_bytes(RECIPE)
            iid = Path(tmp) / "image-id"
            operation.run(runner, "build", "--pull=never", "--network=none", "--http-proxy=false",
                   "--no-cache", "--layers=false", "--rm=true", "--force-rm=true",
                   "--platform", "linux/amd64", "--memory=2g", "--memory-swap=2g",
                   "--iidfile", str(iid), "--build-arg", "BASE_IMAGE=" + base,
                   "--volume", str(slot / "bundle") + ":/bundle:ro,Z",
                   "--label", "io.ai-contained.component=execution",
                   "--label", "io.ai-contained.package-plan=" + plan["plan_sha256"],
                   "--tag", plan["candidate"], "--file", str(stage / "Containerfile"), str(stage))
            image = preview.normalize_id(old.regular(iid, 256).decode("ascii").strip())
            info = core_build.image_info(query, plan["candidate"])
            if (preview.normalize_id(info["id"]), info["os"], info["arch"]) != (image, "linux", "amd64"):
                raise Error("Candidate output identity mismatch")
            if core_build.image_info(query, image) != info:
                raise Error("Candidate immutable identity mismatch")
            candidate_config, labels = image_config(query, image)
            if (candidate_config != config or labels.get("io.ai-contained.component") != "execution"
                    or labels.get("io.ai-contained.package-plan") != plan["plan_sha256"]
                    or labels.get(ownership.LABEL) != operation.record["id"]):
                raise Error("Candidate runtime configuration or labels differ")
            if (review() != acquisition or build_plan(root, acquisition) != plan
                    or image_config(query, base)[0] != config):
                raise Error("Package build inputs changed during build")
            record = {"schema": 1, "kind": "local-package-build-record", "plan": plan,
                      "output_image_id": image, "runtime_validated": False,
                      "independent_attestation": False, "activation_authorized": False}
            if archive_policy is not None:
                record["archive_policy"] = archive_policy
            old.write_json(slot / "build.json", record)
            fsync_dir(slot)
            operation.published(image)
            show(record)
