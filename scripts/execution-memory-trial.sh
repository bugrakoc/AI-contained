#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# One-time operator trial on the reviewed Fedora/NVIDIA M2 deployment.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")/.."
[[ $# == 0 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
exec 9>"${XDG_RUNTIME_DIR:?}/ai-contained-m2-transition.lock"
flock -n 9 || { echo 'Another M2 transition is running.' >&2; exit 1; }
name=ai-contained-m1-inference
config="${XDG_CONFIG_HOME:-$HOME/.config}"
unit="$config/containers/systemd/$name.container"
backup="$config/ai-contained/m2/inference-before-memory-trial.backup"
[[ -f "$unit" && ! -L "$unit" && -d "$(dirname "$backup")" ]]
[[ ! -e "$backup" && ! -L "$backup" ]] || { echo 'Existing memory trial backup; refusing to overwrite.' >&2; exit 1; }
bash scripts/execution-manage.sh verify
[[ "$(podman inspect --format '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "$name")" == '21474836480 21474836480' ]]
# Only this exact reviewed line is eligible for replacement.
old='PodmanArgs=--no-hosts --memory=20g --memory-swap=20g'
new='PodmanArgs=--no-hosts --memory=24g --memory-swap=28g'
[[ "$(grep -Fxc -- "$old" "$unit")" == 1 ]]
[[ "$(grep -c '^PodmanArgs=' "$unit")" == 1 ]]
# Refuse trial on smaller hosts or without at least the proposed swap capacity.
awk '/^MemTotal:/ {m=$2} /^SwapTotal:/ {s=$2} END {exit !(m>=28*1024*1024 && s>=4*1024*1024)}' /proc/meminfo
free -h
printf '%s\n' 'Trial: inference 24 GiB RAM and up to 4 GiB additional swap (28 GiB combined).' \
    'WebUI and Execution limits unchanged. Host RAM/swap not reserved; aggregate pressure remains possible.' \
    'Back up the original Quadlet and restart only inference. No model, context, image, volume or secret changes.'
read -r -p 'Type TUNE to apply the trial: ' answer
[[ "$answer" == TUNE ]] || exit 1
before_webui=$(podman inspect --format '{{.Id}}' ai-contained-m2-webui)
before_execution=$(podman inspect --format '{{.Id}}' ai-contained-m2-execution)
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
deadline=$((SECONDS + 420))
while (( SECONDS < deadline )); do
    if systemctl --user is-active --quiet "$name.service" &&
        [[ "$(podman inspect --format '{{.State.Running}} {{.State.Health.Status}}' "$name" 2>/dev/null)" == 'true healthy' ]]; then
        break
    fi
    sleep 2
done
[[ "$(podman inspect --format '{{.State.Running}} {{.State.Health.Status}}' "$name")" == 'true healthy' ]]
[[ "$(podman inspect --format '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "$name")" == '25769803776 30064771072' ]]
pid=$(podman inspect --format '{{.State.Pid}}' "$name")
cg=$(awk -F: '$1=="0" {print $3}' "/proc/$pid/cgroup")
[[ "$cg" == /* && "$cg" != / ]]
[[ "$(cat "/sys/fs/cgroup$cg/memory.max")" == 25769803776 ]]
[[ "$(cat "/sys/fs/cgroup$cg/memory.swap.max")" == 4294967296 ]]
[[ "$(podman inspect --format '{{.Id}}' ai-contained-m2-webui)" == "$before_webui" ]]
[[ "$(podman inspect --format '{{.Id}}' ai-contained-m2-execution)" == "$before_execution" ]]
bash scripts/execution-manage.sh verify
echo 'PASS inference memory trial configured: 24 GiB RAM + 4 GiB swap. Actual model loading still needs testing.'
