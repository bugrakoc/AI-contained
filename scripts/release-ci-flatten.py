#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Hosted-only WebUI distribution experiment, never a local build receipt."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

DIGEST = re.compile(r"[a-f0-9]{64}")


def comparable_config(config):
    return {key: value for key, value in config.items()
            if key not in ("created", "history", "rootfs")}


def inventory(root):
    """Hash the visible filesystem without following symlinks or executing it."""
    digest = hashlib.sha256()
    links = {}
    count = 0

    def visit(path, relative):
        nonlocal count
        info = path.lstat()
        mode = info.st_mode
        row = [relative, mode, info.st_uid, info.st_gid,
               sorted((name, os.getxattr(path, name, follow_symlinks=False).hex())
                      for name in os.listxattr(path, follow_symlinks=False))]
        if stat.S_ISREG(mode):
            with path.open("rb") as stream:
                row += [info.st_size, hashlib.file_digest(stream, "sha256").hexdigest()]
            if info.st_nlink > 1:
                row.append(links.setdefault((info.st_dev, info.st_ino), relative))
            else:
                row.append(None)
        elif stat.S_ISLNK(mode):
            row.append(os.readlink(path))
        elif stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
            row.append(info.st_rdev)
        elif not (stat.S_ISDIR(mode) or stat.S_ISFIFO(mode)):
            raise RuntimeError("Unexpected filesystem entry type")
        # Directory timestamps, inode numbers and subsecond precision
        # are not compared; compare non-directory mtime to seconds.
        if not stat.S_ISDIR(mode):
            row.append(info.st_mtime_ns // 1_000_000_000)
        digest.update(json.dumps(row, ensure_ascii=True,
                                 separators=(",", ":")).encode() + b"\n")
        count += 1
        if stat.S_ISDIR(mode):
            for child in sorted(path.iterdir(), key=lambda item: item.name):
                visit(child, relative + "/" + child.name)

    visit(Path(root), ".")
    return {"entries": count, "inventory_sha256": digest.hexdigest()}


def mounted_inventory(image):
    if not DIGEST.fullmatch(image):
        raise RuntimeError("Invalid immutable image ID")
    def podman(*args):
        return subprocess.check_output(("podman", "--remote=false", *args),
                                       text=True, timeout=120).strip()
    root = podman("image", "mount", image)
    try:
        if not Path(root).is_absolute() or not Path(root).is_dir():
            raise RuntimeError("Invalid mounted image root")
        return inventory(root)
    finally:
        podman("image", "unmount", image)


def prepare(builder, record, work):
    source = builder.require_runner()
    component, original = builder.artifacts.validate_record(record, builder.podman)
    if component != "webui" or record["plan"].get("experimental"):
        raise RuntimeError("Flatten experiment requires a standard WebUI receipt")
    context = work / "flatten-context"
    context.mkdir()
    (context / "Containerfile").write_text("FROM " + original + "\n")
    iid = work / "flatten-id"
    builder.execute_reviewed("build", "--pull=never", "--network=none",
        "--no-cache", "--squash-all", "--format=oci", "--iidfile", str(iid),
        "--file", str(context / "Containerfile"), str(context))
    flattened = iid.read_text().strip().removeprefix("sha256:")
    if not DIGEST.fullmatch(flattened) or flattened == original:
        raise RuntimeError("Expected a distinct immutable flattened image")
    def inspect(image):
        raw = subprocess.check_output(("podman", "--remote=false", "unshare",
            sys.executable, str(Path(__file__).resolve()), "--inventory", image),
            text=True, timeout=1200)
        return json.loads(raw)
    before, after = inspect(original), inspect(flattened)
    if before != after:
        raise RuntimeError("Flattened root filesystem inventory differs")
    if builder.artifacts.validate_record(record, builder.podman) != (component, original):
        raise RuntimeError("Original build identity changed")
    return {"operation": "hosted-flatten-experiment", "source_commit": source,
            "original_image_id": original, "flattened_image_id": flattened,
            "original_plan_sha256": record["plan"]["plan_sha256"],
            "filesystem_inventory": before,
            "published": False, "installation_authorized": False}


def smoke(image, plan):
    spec = importlib.util.spec_from_file_location("flatten_smoke",
        Path(__file__).with_name("release-ci-webui-security.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.smoke(image, plan)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--inventory" or (
            os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.environ.get("GITHUB_REPOSITORY") != "bugrakoc/AI-contained"):
        raise SystemExit("Hosted inventory worker only")
    print(json.dumps(mounted_inventory(sys.argv[2]), sort_keys=True))
