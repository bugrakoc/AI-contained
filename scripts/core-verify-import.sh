#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Read-only comparison of quiescent source and imported model stores.
set -euo pipefail
[[ $EUID != 0 && $# == 1 ]] || { echo 'Usage: core-verify-import.sh EXISTING_OLLAMA_VOLUME' >&2; exit 2; }
source_volume="$1"
target=ai-contained-m1-models
[[ "$source_volume" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ && "$source_volume" != "$target" ]] || exit 1
podman volume exists "$source_volume"
podman volume exists "$target"
[[ "$(podman volume inspect --format '{{index .Labels "io.ai-contained.milestone"}}' "$target")" == M1 ]] || exit 1
if podman container exists ai-contained-m1-core || podman container exists ai-contained-m1-inference; then
  echo 'Stop M1 before verifying; source must also be quiescent.' >&2; exit 1
fi
id=$(podman image inspect --format '{{.Id}}' localhost/ai-contained-inference:m1)
podman run --rm -i --pull=never --network=none --read-only --cap-drop=all --security-opt=no-new-privileges \
  -v "$source_volume:/source:ro" -v "$target:/dest:ro" \
  --entrypoint python "$id" - <<'PY'
import hashlib
import os
import re
import stat
from pathlib import Path

def inventory(root):
    entries = {}
    digests = {}
    def digest(path):
        if path not in digests:
            with path.open("rb") as f:
                digests[path] = hashlib.file_digest(f, "sha256").hexdigest()
        return digests[path]
    def visit(directory):
        for path in sorted(directory.iterdir()):
            relative = path.relative_to(root).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                target = os.readlink(path)
                resolved = path.resolve(strict=True)
                if not resolved.is_relative_to(root) or os.path.isabs(target):
                    raise ValueError(f"Unsafe symlink: {relative}")
                entries[relative] = ("symlink", target)
            elif stat.S_ISDIR(mode):
                entries[relative] = ("directory",)
                visit(path)
            elif stat.S_ISREG(mode):
                entries[relative] = ("file", digest(path))
            else:
                raise ValueError(f"Unsupported entry: {relative}")
            if re.fullmatch(r"blobs/sha256-[0-9a-f]{64}", relative):
                if not path.is_file() or digest(path.resolve()) != path.name[7:]:
                    raise ValueError(f"Blob digest mismatch: {relative}")
    if not (root / "blobs").is_dir() or not (root / "manifests").is_dir():
        raise ValueError("Missing model store directories")
    visit(root)
    if not any(re.fullmatch(r"blobs/sha256-[0-9a-f]{64}", p) for p in entries):
        raise ValueError("No content-addressed blobs found")
    return entries

source = inventory(Path("/source/models"))
destination = inventory(Path("/dest"))
if source != destination:
    different = sorted(k for k in source.keys() | destination.keys()
                       if source.get(k) != destination.get(k))
    raise SystemExit(f"Import verification failed: {different[:20]}")
print(f"Verified {len(source)} matching entries and content-addressed blob SHA-256 digests.")
PY
