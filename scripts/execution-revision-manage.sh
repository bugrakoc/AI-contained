#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Host-specific transition between the two reviewed M2 revisions. No builds or data deletion.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
umask 077
cd -- "$(dirname -- "$0")/.."
[[ $# == 1 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 2
[[ "$(getenforce)" == Enforcing ]]
case "$1" in
    activate|rollback) action=$1 ;;
    *) echo 'Usage: execution-revision-manage.sh activate|rollback' >&2; exit 2 ;;
esac
exec 9>"${XDG_RUNTIME_DIR:?}/ai-contained-m2-transition.lock"
flock -n 9 || { echo 'Another M2 transition is running.' >&2; exit 1; }
config="${XDG_CONFIG_HOME:-$HOME/.config}"
qdir="$config/containers/systemd"
backup="$config/ai-contained/m2/r2-original-quadlets"
i=ai-contained-m1-inference
w=ai-contained-m2-webui
e=ai-contained-m2-execution
oi=5f3659dfb7dbd4ce2b059c982f41c069a2f819890ae97bc65d63edf7e534e9ed
ow=0e87e578987cb9b6aa7fcf4b1bd352666d303a416c581e909f48c9f489d341e3
ni=9ce2de892423355d8c7882a42a4965688d8de5ea7ce82740a77a86049b6c076e
nw=f33f745a10b345b30a3b95cd8ea7c79e01fccae4c6395c18a79640c93cdbbb3f
ei=77505c6ad83a25c1d47a2397d81279890c7a49fb5d3f29c4abed0b11932684de
[[ "$(getsebool container_use_xserver_devices)" == 'container_use_xserver_devices --> on' ]] || {
    echo 'Required temporary NVIDIA permission is inactive; no transition performed.' >&2; exit 1;
}
[[ "$(getsebool container_use_devices)" == 'container_use_devices --> off' ]]
for image in "$oi" "$ow" "$ni" "$nw" "$ei"; do podman image exists "$image"; done
[[ "$(systemctl --user show ai-contained-m2.target -p ActiveState --value)" == active ]]
[[ "$(systemctl --user show ai-contained-m1.target -p ActiveState --value)" == inactive ]]
[[ "$(systemctl --user show ai-contained-m2-ipc.service -p ActiveState --value)" == active ]]
if podman container exists ai-contained-m1-webui; then echo 'M1 WebUI collision' >&2; exit 1; fi
image_of() { podman inspect --format '{{.Image}}' "$1" | sed 's/^sha256://'; }
id_of() { podman inspect --format '{{.Id}}' "$1"; }
[[ "$(image_of "$e")" == "$ei" ]]
execution_before=$(id_of "$e")
[[ "$(podman inspect --format '{{.State.Running}} {{.State.Health.Status}}' "$e")" == 'true healthy' ]]
if [[ $action == activate ]]; then
    bash scripts/execution-manage.sh verify
    [[ "$(image_of "$i")" == "$oi" && "$(image_of "$w")" == "$ow" ]]
else
    [[ -d "$backup" && ! -L "$backup" ]] || { echo 'Original R1 backup missing.' >&2; exit 1; }
fi
# Refuse unexpected live image ownership, including on interrupted transitions.
for name in "$i" "$w"; do
    if podman container exists "$name"; then
        actual=$(image_of "$name")
        if [[ $name == "$i" ]]; then [[ $actual == "$oi" || $actual == "$ni" ]]
        else [[ $actual == "$ow" || $actual == "$nw" ]]; fi
    fi
done
# Validate both existing Quadlets and exact original-to-revised transformation
# before touching services. Backup creation is explicit and never overwrites.
quadlets() {
    python3 - "$1" "$qdir" "$backup" "$oi" "$ow" "$ni" "$nw" <<'PY'
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
phase, qdir, backup, oi, ow, ni, nw = sys.argv[1:]
qdir, backup = Path(qdir), Path(backup)
names = ("ai-contained-m1-inference.container", "ai-contained-m2-webui.container")

def read(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise RuntimeError("Expected regular Quadlet: " + str(path))
    return path.read_bytes()

def replace_image(data, old, new):
    pattern = rb"(?m)^Image=(?:sha256:)?" + old.encode() + rb"$"
    result, n = re.subn(pattern, b"Image=" + new.encode(), data)
    if n != 1 or len(re.findall(rb"(?m)^Image=", data)) != 1:
        raise RuntimeError("Unexpected original image declaration")
    return result

def revised(original):
    i, w = original
    if (b"AddDevice=nvidia.com/gpu=all\n" not in i
        or b"PodmanArgs=--no-hosts --memory=24g --memory-swap=28g\n" not in i
        or b"PodmanArgs=--no-hosts --memory=2g --memory-swap=2g\n" not in w
        or b"AI_CONTAINED_INFERENCE_MODE" in i):
        raise RuntimeError("Unexpected original NVIDIA or resource profile")
    i = replace_image(i, oi, ni)
    i, count = re.subn(rb"(?m)^ContainerName=ai-contained-m1-inference$", 
                      b"ContainerName=ai-contained-m1-inference\nEnvironment=AI_CONTAINED_INFERENCE_MODE=nvidia", i)
    if count != 1:
        raise RuntimeError("Unexpected inference container declaration")
    return i, replace_image(w, ow, nw)

def atomic(path, data):
    fd, tmp = tempfile.mkstemp(prefix=".r2-quadlet-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), stat.S_IMODE(path.stat().st_mode))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def original_backup():
    st = backup.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
            or stat.S_IMODE(st.st_mode) != 0o700):
        raise RuntimeError("Invalid private original Quadlet backup")
    for name in names:
        st = (backup / name).lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or stat.S_IMODE(st.st_mode) & 0o077):
            raise RuntimeError("Invalid original Quadlet backup file")
    return tuple(read(backup / name) for name in names)

current = tuple(read(qdir / name) for name in names)
if phase in ("preflight", "backup"):
    revised(current)
    if not backup.parent.is_dir() or backup.parent.is_symlink():
        raise RuntimeError("Invalid private backup parent")
    if backup.exists() or backup.is_symlink():
        original = original_backup()
        if current != original:
            raise RuntimeError("Current Quadlets differ from original R1 backup; refusing reactivation")
        if phase == "backup":
            print("Reusing unchanged original Quadlet backup:", backup)
    elif phase == "backup":
        backup.mkdir(mode=0o700)
        for name, data in zip(names, current):
            with (backup / name).open("xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        print("Original Quadlets backed up:", backup)
else:
    if not backup.is_dir() or backup.is_symlink():
        raise RuntimeError("Missing original Quadlet backup")
    original = original_backup()
    new = revised(original)
    for current_data, old_data, new_data in zip(current, original, new):
        if current_data not in (old_data, new_data):
            raise RuntimeError("Quadlet differs from reviewed original/revision")
    if phase == "rollback-check":
        pass
    elif phase in ("activate-write", "rollback-write"):
        if phase == "activate-write" and current != original:
            raise RuntimeError("Unexpected change after backup")
        desired = new if phase == "activate-write" else original
        for name, data in zip(names, desired):
            atomic(qdir / name, data)
    else:
        raise RuntimeError("Unknown transition phase")
PY
}
if [[ $action == activate ]]; then
    quadlets preflight
    echo 'Stop WebUI then inference. Activate exact tested R2 image IDs; set explicit NVIDIA mode.'
    echo 'Preserve existing volumes, limits, secrets and running Execution. Back up original Quadlets or reuse the byte-identical private backup.'
    read -r -p 'Type ACTIVATE-R2 to continue: ' answer
    [[ "$answer" == ACTIVATE-R2 ]] || exit 1
    quadlets backup
else
    quadlets rollback-check
    echo 'Stop WebUI then inference. Restore original R1 Quadlets; keep all current data.'
    echo 'R1 does not have NVIDIA fail-closed startup protection or the file-transfer corrections.'
    read -r -p 'Type ROLLBACK-R2 to continue: ' answer
    [[ "$answer" == ROLLBACK-R2 ]] || exit 1
fi
trap 'echo "Transition interrupted or failed. Inspect output and backups; no automatic rollback or data deletion." >&2' ERR
systemctl --user stop "$w.service"
systemctl --user stop "$i.service"
for name in "$w" "$i"; do
    [[ "$(systemctl --user show "$name.service" -p ActiveState --value)" == inactive ]]
    if podman container exists "$name"; then echo "Container remains: $name" >&2; exit 1; fi
done
quadlets "$action-write"
systemctl --user daemon-reload
wait_healthy() {
    local name=$1 deadline=$((SECONDS + 420))
    while (( SECONDS < deadline )); do
        if systemctl --user is-active --quiet "$name.service" &&
           [[ "$(podman inspect --format '{{.State.Running}} {{.State.Health.Status}}' "$name" 2>/dev/null)" == 'true healthy' ]]; then
            return 0
        fi
        sleep 2
    done
    echo "Readiness failed: $name; original Quadlets retained." >&2
    return 1
}
systemctl --user start "$i.service"
wait_healthy "$i"
if [[ $action == activate ]]; then
    [[ "$(image_of "$i")" == "$ni" ]]
    podman exec "$i" python /opt/ai-contained/health.py
    podman logs "$i" 2>&1 | grep -F 'AI-contained: NVIDIA startup checks passed'
else
    [[ "$(image_of "$i")" == "$oi" ]]
    # Old image has no automatic gate. Confirm discovery before WebUI start.
    podman logs "$i" 2>&1 | grep -E 'msg="inference compute".*library=CUDA'
fi
systemctl --user start "$w.service"
wait_healthy "$w"
[[ "$(id_of "$e")" == "$execution_before" ]]
bash scripts/execution-manage.sh verify
echo 'PASS revision transition, unchanged Execution identity and runtime checks.'
echo 'Original Quadlets and all images retained. Browser/model tests still required.'
