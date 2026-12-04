#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# One-time operator trial on the reviewed Fedora/NVIDIA M2 deployment.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
umask 077
cd -- "$(dirname -- "$0")/.."
[[ $# == 0 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
exec 9>"${XDG_RUNTIME_DIR:?}/ai-contained-m2-transition.lock"
flock -n 9 || { echo 'Another M2 transition is running.' >&2; exit 1; }
inference=ai-contained-m1-inference
webui=ai-contained-m2-webui
execution=ai-contained-m2-execution
config="${XDG_CONFIG_HOME:-$HOME/.config}"
qdir="$config/containers/systemd"
bdir="$config/ai-contained/m2"
[[ -d "$bdir" && ! -L "$bdir" ]]
bash scripts/execution-manage.sh verify
limits() { podman inspect --format '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "$1"; }
[[ "$(limits "$inference")" == '21474836480 21474836480' ]]
[[ "$(limits "$webui")" == '4294967296 4294967296' ]]
old_i='PodmanArgs=--no-hosts --memory=20g --memory-swap=20g'
new_i='PodmanArgs=--no-hosts --memory=24g --memory-swap=28g'
old_w='PodmanArgs=--no-hosts --memory=4g --memory-swap=4g'
new_w='PodmanArgs=--no-hosts --memory=2g --memory-swap=2g'
ib="$bdir/inference-before-memory-trial.backup"
wb="$bdir/webui-before-memory-trial.backup"
preflight() {
    local unit="$qdir/$1.container" backup=$2 old=$3
    [[ -f "$unit" && ! -L "$unit" && ! -e "$backup" && ! -L "$backup" ]]
    [[ "$(grep -Fxc -- "$old" "$unit")" == 1 && "$(grep -c '^PodmanArgs=' "$unit")" == 1 ]]
}
preflight "$inference" "$ib" "$old_i"
preflight "$webui" "$wb" "$old_w"
awk '/^MemTotal:/ {m=$2} /^SwapTotal:/ {s=$2} END {exit !(m>=28*1024*1024 && s>=4*1024*1024)}' /proc/meminfo
free -h
printf '%s\n' 'Trial: M2 WebUI 2 GiB RAM, inference 24 GiB RAM + up to 4 GiB swap.' \
    'Execution unchanged at 2 GiB; limits are ceilings, not reservations.' \
    'Restart WebUI first, then inference. Back up both original Quadlets. No model, image, volume or secret changes.'
read -r -p 'Type TUNE to apply both adjustments: ' answer
[[ "$answer" == TUNE ]] || exit 1
id() { podman inspect --format '{{.Id}}' "$1"; }
before_execution=$(id "$execution")
before_inference=$(id "$inference")
before_webui=$(id "$webui")
apply() {
    local name=$1 unit="$qdir/$1.container" backup=$2 old=$3 new=$4
    python3 - "$unit" "$backup" "$old" "$new" <<'PY'
import os
import stat
import sys
import tempfile
from pathlib import Path
unit, backup = map(Path, sys.argv[1:3])
old, new = (s.encode() + b"\n" for s in sys.argv[3:5])
original = unit.read_bytes()
assert original.count(old) == 1
mode = stat.S_IMODE(unit.stat().st_mode)
with backup.open("xb") as f:
    f.write(original)
    f.flush()
    os.fsync(f.fileno())
fd, path = tempfile.mkstemp(prefix=".inference-memory-", dir=unit.parent)
try:
    with os.fdopen(fd, "wb") as f:
        f.write(original.replace(old, new))
        f.flush()
        os.fsync(f.fileno())
        os.fchmod(f.fileno(), mode)
    assert unit.read_bytes() == original, "Quadlet changed concurrently"
    os.replace(path, unit)
finally:
    if os.path.exists(path):
        os.unlink(path)
PY
    echo "Original Quadlet backed up: $backup"
    systemctl --user daemon-reload
    systemctl --user restart "$name.service"
    local deadline=$((SECONDS + 420))
    while (( SECONDS < deadline )); do
        if systemctl --user is-active --quiet "$name.service" &&
            [[ "$(podman inspect --format '{{.State.Running}} {{.State.Health.Status}}' "$name" 2>/dev/null)" == 'true healthy' ]]; then
            return 0
        fi
        sleep 2
    done
    echo "Readiness timed out: $name; backup retained, no automatic rollback." >&2
    return 1
}
check_limits() {
    local name=$1 ram=$2 combined=$3 swap=$4 pid cg
    [[ "$(limits "$name")" == "$ram $combined" ]]
    pid=$(podman inspect --format '{{.State.Pid}}' "$name")
    cg=$(awk -F: '$1=="0" {print $3}' "/proc/$pid/cgroup")
    [[ "$cg" == /* && "$cg" != / ]]
    [[ "$(cat "/sys/fs/cgroup$cg/memory.max")" == "$ram" ]]
    [[ "$(cat "/sys/fs/cgroup$cg/memory.swap.max")" == "$swap" ]]
}
apply "$webui" "$wb" "$old_w" "$new_w"
check_limits "$webui" 2147483648 2147483648 0
[[ "$(id "$webui")" != "$before_webui" && "$(id "$inference")" == "$before_inference" && "$(id "$execution")" == "$before_execution" ]]
echo 'PASS WebUI reduced to 2 GiB RAM, no swap.'
after_webui=$(id "$webui")
apply "$inference" "$ib" "$old_i" "$new_i"
check_limits "$inference" 25769803776 30064771072 4294967296
[[ "$(id "$inference")" != "$before_inference" && "$(id "$webui")" == "$after_webui" && "$(id "$execution")" == "$before_execution" ]]
bash scripts/execution-manage.sh verify
echo 'PASS combined memory trial configured. Actual model loading and WebUI workload peaks still need testing.'
