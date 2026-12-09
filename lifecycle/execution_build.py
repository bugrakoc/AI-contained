# SPDX-License-Identifier: GPL-3.0-only
"""Execution build plans and archive verification; no deployment authority."""
import hashlib
import os
from pathlib import Path
import re
import stat

from lifecycle import core_build, preview

ROOT = preview.ROOT
PIN = "ghcr.io/open-webui/open-terminal@sha256:ca62c2b612c1c9a9ff269fc53502352c779a3e05d4e185350232be04fa76ec29"
INPUTS = ("Containerfile", "acquire.sh", "install.sh", "apt.lock", "requirements.lock")
MAX_BYTES = 2 * 1024**3
ARCHIVE = re.compile(r"(?:debs/[A-Za-z0-9][A-Za-z0-9._+%~-]*\.deb|wheels/[A-Za-z0-9][A-Za-z0-9._+%-]*\.whl)")
HASH = re.compile(r"[0-9a-f]{64}")
APT = re.compile(r"[a-z0-9][a-z0-9+.-]*=[A-Za-z0-9.+:~_-]+")
WHEEL = re.compile(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+) --hash=sha256:([0-9a-f]{64})")


def base(inspect):
    data = inspect(PIN)
    if not isinstance(data, dict) or set(data) != {"id", "os", "arch", "repo_digests"}:
        raise core_build.BuildError("Invalid Execution base inspection")
    image = preview.normalize_id(data["id"])
    if (data["os"], data["arch"]) != ("linux", "amd64"):
        raise core_build.BuildError("Execution base must be linux/amd64")
    if not isinstance(data["repo_digests"], list) or PIN not in data["repo_digests"]:
        raise core_build.BuildError("Execution base lacks pinned manifest digest")
    if inspect(image) != data:
        raise core_build.BuildError("Execution base identity changed")
    return {"reference": PIN, "id": image, "platform": "linux/amd64"}


def locks(files):
    apt = files["apt.lock"].decode().splitlines()
    wheels = files["requirements.lock"].decode().splitlines()
    if not apt or not all(APT.fullmatch(line) for line in apt):
        raise core_build.BuildError("Invalid Debian lock")
    if apt != sorted(set(apt)) or len({line.split("=")[0] for line in apt}) != len(apt):
        raise core_build.BuildError("Duplicate or unsorted Debian package lock")
    parsed = [WHEEL.fullmatch(line) for line in wheels]
    if not parsed or not all(parsed):
        raise core_build.BuildError("Invalid wheel lock")
    names = [re.sub(r"[-_.]+", "-", p[1]).lower() for p in parsed]
    hashes = [p[3] for p in parsed]
    if len(set(names)) != len(names) or len(set(hashes)) != len(hashes):
        raise core_build.BuildError("Duplicate wheel lock entry")
    return apt, hashes


def prepare(inspect):
    files = {name: (ROOT / "execution" / name).read_bytes() for name in INPUTS}
    apt, wheels = locks(files)
    recipe = files["Containerfile"]
    original = ("FROM " + PIN + "\n").encode()
    if recipe.count(original) != 1:
        raise core_build.BuildError("Execution recipe does not match reviewed pin")
    recipe = recipe.replace(original, b"ARG BASE_IMAGE\nFROM " + b"\x24{BASE_IMAGE}\n")
    context = {"Containerfile": recipe, "install.sh": files["install.sh"]}
    body = {
        "schema": 1, "operation": "execution-acquisition-plan", "component": "execution",
        "base": base(inspect),
        "inputs": {"execution/" + k: preview.digest(v) for k, v in files.items()},
        "context": {k: preview.digest(v) for k, v in context.items()},
        "debian_packages": len(apt), "python_wheels": len(wheels),
        "debian_source_policy": "Reviewed base APT sources; signed metadata, exact versions; no substitutions",
        "python_source": "https://pypi.org/simple",
        "acquisition_network": "pasta", "installation_network": "none",
        "pull": "never", "deploy": False, "archive_limit_bytes": MAX_BYTES,
    }
    body["plan_sha256"] = core_build.canonical(body)
    return body, files, context


def regular(path, limit):
    # Staging is private and operator-owned. Reject links, devices and
    # nonregular files before reading, and never follow a final symlink.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or info.st_mode & 0o022
                or info.st_size > limit):
            raise core_build.BuildError("Unsafe or oversized bundle file: " + path.name)
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            return stream.read(limit + 1)
    finally:
        if fd != -1:
            os.close(fd)


def directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o022):
        raise core_build.BuildError("Unsafe bundle directory: " + path.name)


def archive_digest(path, remaining):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or info.st_mode & 0o022
                or not 0 < info.st_size <= remaining):
            raise core_build.BuildError("Unsafe archive or bundle exceeds size limit")
        h = hashlib.sha256()
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            size = 0
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > info.st_size:
                    raise core_build.BuildError("Archive grew during verification")
                h.update(chunk)
            if size != info.st_size:
                raise core_build.BuildError("Archive changed during verification")
        return h.hexdigest(), size
    finally:
        if fd != -1:
            os.close(fd)


def verify_bundle(root, files):
    directory(root)
    if {p.name for p in root.iterdir()} != {"debs", "wheels", "apt.lock", "requirements.lock", "acquire.sh", "archives.sha256"}:
        raise core_build.BuildError("Incomplete or unexpected bundle layout")
    for name in ("apt.lock", "requirements.lock", "acquire.sh"):
        if regular(root / name, 1024 * 1024) != files[name]:
            raise core_build.BuildError("Bundle input differs from reviewed source: " + name)
    apt, wheels = locks(files)
    manifest = {}
    for line in regular(root / "archives.sha256", 1024 * 1024).decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match or not ARCHIVE.fullmatch(match[2]) or match[2] in manifest:
            raise core_build.BuildError("Invalid or duplicate archive manifest entry")
        manifest[match[2]] = match[1]
    actual = set()
    for name in ("debs", "wheels"):
        directory(root / name)
        for path in (root / name).iterdir():
            relative = name + "/" + path.name
            if not ARCHIVE.fullmatch(relative):
                raise core_build.BuildError("Unexpected archive filename")
            actual.add(relative)
    if actual != set(manifest):
        raise core_build.BuildError("Archive inventory differs from manifest")
    if sum(p.startswith("debs/") for p in actual) != len(apt):
        raise core_build.BuildError("Debian archive count differs from lock")
    if sorted(v for k, v in manifest.items() if k.startswith("wheels/")) != sorted(wheels):
        raise core_build.BuildError("Wheel digests differ from reviewed lock")
    total = 0
    for name in sorted(actual):
        digest, size = archive_digest(root / name, MAX_BYTES - total)
        if digest != manifest[name]:
            raise core_build.BuildError("Archive digest mismatch: " + name)
        total += size
    return {"archives": manifest, "archive_bytes": total}


def installation_plan(acquisition, evidence):
    body = {"schema": 1, "operation": "offline-execution-build", "component": "execution",
            "acquisition": acquisition, "bundle": evidence, "pull": "never",
            "network": "none", "deploy": False}
    body["candidate"] = "localhost/ai-contained-execution:m3-" + core_build.canonical(body)[:24]
    body["plan_sha256"] = core_build.canonical(body)
    return body


def execute_logged(log, *args):
    # Private logs, no shell on host, no host proxy injection.
    import subprocess
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        try:
            result = subprocess.run(("podman", "--remote=false", *args),
                                    stdin=subprocess.DEVNULL, stdout=stream,
                                    stderr=subprocess.STDOUT, check=False, timeout=1800)
        except (OSError, subprocess.TimeoutExpired):
            raise core_build.BuildError("Podman operation interrupted; retain staging and inspect " + str(log)) from None
    if result.returncode:
        raise core_build.BuildError("Podman operation failed; inspect " + str(log))
