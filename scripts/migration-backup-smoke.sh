#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Synthetic-only rootless archive/restore experiment. No production mounts.
set -euo pipefail
[[ $# == 0 && $EUID != 0 && -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
source "$(dirname -- "${BASH_SOURCE[0]}")/m3-smoke-image.sh"
image=$(m3_execution_image)
command -v tar >/dev/null
command -v python3 >/dev/null
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
umask 077
work=$(mktemp -d "${XDG_RUNTIME_DIR:?}/ai-contained-backup-test.XXXXXXXX")
token="${work##*.}"
src="ai-contained-backup-src-$token"
dst="ai-contained-backup-dst-$token"
probe="ai-contained-backup-probe-$token"
label="io.ai-contained.test=$token"
cleanup() {
    local rc=$? v
    trap - EXIT
    if podman container exists "$probe"; then
        if [[ "$(podman inspect --format '{{index .Config.Labels "io.ai-contained.test"}}' "$probe")" == "$token" ]]; then
            podman rm -f "$probe" >/dev/null || rc=1
        else
            rc=1
        fi
    else
        [[ $? == 1 ]] || rc=1
    fi
    for v in "$src" "$dst"; do
        if podman volume exists "$v"; then
            if [[ "$(podman volume inspect --format '{{index .Labels "io.ai-contained.test"}}' "$v")" == "$token" ]]; then
                podman volume rm "$v" >/dev/null || rc=1
            else
                rc=1
            fi
        else
            [[ $? == 1 ]] || rc=1
        fi
    done
    if [[ $rc == 0 ]]; then
        rm -rf -- "$work"
    else
        echo "Test failed or cleanup incomplete; private synthetic evidence retained at $work" >&2
    fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for v in "$src" "$dst"; do
    if podman volume exists "$v"; then
        echo "Unexpected disposable volume collision" >&2
        exit 1
    else
        [[ $? == 1 ]]
    fi
    podman volume create --label "$label" "$v" >/dev/null
done
store=$(podman info --format '{{.Store.VolumePath}}')
volume_path() {
    local name=$1 path
    [[ "$(podman volume inspect --format '{{index .Labels "io.ai-contained.test"}}' "$name")" == "$token" ]]
    [[ "$(podman volume inspect --format '{{.Driver}}' "$name")" == local ]]
    path=$(podman volume inspect --format '{{.Mountpoint}}' "$name")
    [[ $store == /* && "$path" == "$store/$name/_data" ]]
    podman unshare python3 -B -c 'from pathlib import Path; import sys; p=Path(sys.argv[1]); assert p.resolve()==p and p.is_dir() and not p.is_symlink() and not any(p.iterdir())' "$path"
    printf '%s\n' "$path"
}
source_path=$(volume_path "$src")
restore_path=$(volume_path "$dst")
# Synthetic fixture: mapped root + runtime UID, file modes, links, sparse file,
# user xattr and access ACL. No device nodes or data from existing volumes.
podman unshare python3 -B - "$source_path" <<'PY'
import os, struct, sys
from pathlib import Path
p = Path(sys.argv[1])
assert os.getuid() == 0
(p/"nested").mkdir(mode=0o750)
(p/"nested"/"data").write_bytes(b"AI-contained backup fixture\x00\xff\n")
os.chown(p/"nested", 1001, 0)
data=p/"nested"/"data"
os.chown(data,1001,0)
data.chmod(0o640)
os.setxattr(data,"user.ai-contained",b"fixture metadata")
# Linux POSIX access ACL, numeric namespace IDs; include a named user.
acl=struct.pack("<I",2)+b"".join(struct.pack("<HHI",tag,perm,uid) for tag,perm,uid in
    ((1,6,0xffffffff),(2,4,1002),(4,4,0xffffffff),(16,4,0xffffffff),(32,0,0xffffffff)))
os.setxattr(data,"system.posix_acl_access",acl)
os.setxattr(p/"nested","system.posix_acl_default",acl)
os.link(data,p/"hardlink")
(p/"relative-link").symlink_to("nested/data")
os.lchown(p/"relative-link",1001,0)
with (p/"sparse").open("wb") as f:
    f.seek(1024*1024); f.write(b"end")
os.chown(p/"sparse",1001,0)
(p/"sparse").chmod(0o600)
(p/"root-only").write_bytes(b"root owned")
(p/"root-only").chmod(0o600)
# Set deterministic mtime (including nanoseconds) after fixture creation.
for item in (data,p/"nested",p/"relative-link",p/"sparse",p/"root-only",p):
    os.utime(item,ns=(1700000000123456789,1700000000123456789),follow_symlinks=False)
print("PASS synthetic rootless ownership, ACL and xattr fixture")
PY
# Use the reusable adapter within the same mapped namespace. Both
# disposable volumes must still be unconsumed.
for v in "$src" "$dst"; do
    [[ -z "$(podman ps --all --filter "volume=$v" --format '{{.Names}}')" ]]
done
podman unshare python3 -B - "$source_path" "$restore_path" "$work" <<'PY'
from pathlib import Path
import json, os, shutil, sys
from lifecycle import migration_archive as archive
source, target, work = map(Path, sys.argv[1:])
original = work / "backup.tar"
receipt = archive.create(source, original)
fd = os.open(work / "receipt.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, "w") as stream:
    json.dump(receipt, stream, indent=2)
print("PASS reusable archive adapter and receipt")
bad = work / "tampered.tar"
fd = os.open(bad, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, "wb") as stream, original.open("rb") as source_stream:
    shutil.copyfileobj(source_stream, stream)
    stream.write(b"x")
assert bad.stat().st_mode & 0o777 == 0o600
try:
    archive.restore_empty(target, bad, receipt)
except archive.Error as e:
    assert "digest or size mismatch" in str(e)
else:
    raise AssertionError("Tampered archive accepted")
assert not any(target.iterdir())
print("PASS archive tamper rejected before extraction")
try:
    archive.restore_empty(target, original, receipt)
except archive.Error:
    # All filenames and contents here belong to the synthetic test only.
    for log in sorted(work.glob("tar-failure-*.log")):
        print(log.read_bytes()[-6000:].decode(errors="replace"), file=sys.stderr)
    raise
print("PASS reusable restore and complete metadata/content inventory")
PY
# Verify fresh SELinux relabeling and runtime UID access under confinement.
podman run --rm --name "$probe" --label "$label" --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --memory=1g --memory-swap=1g \
    --pids-limit=96 -v "$dst:/fixture:ro,Z,nocopy" --entrypoint python "$image" -B -c '
import os
from pathlib import Path
p=Path("/fixture")
assert os.getuid()==1001 and os.getgid()==0
assert os.statvfs(p).f_flag & os.ST_RDONLY
assert (p/"nested/data").read_bytes()==b"AI-contained backup fixture\x00\xff\n"
assert (p/"relative-link").read_bytes()==(p/"hardlink").read_bytes()
assert not os.access(p/"root-only",os.R_OK)
print("PASS restored volume readable as confined runtime UID; root-only file denied")
'
echo 'PASS synthetic backup and restore; no live volumes or services touched'
