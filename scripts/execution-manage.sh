#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Explicit M2 candidate transition; no builds, installs, enablement, or data deletion.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
[[ $# == 1 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 2
m1=ai-contained-m1
m2=ai-contained-m2
units=("$m2.target" "$m2-webui.service" "$m2-execution.service" "$m2-ipc.service")
webui_id=0e87e578987cb9b6aa7fcf4b1bd352666d303a416c581e909f48c9f489d341e3
execution_id=77505c6ad83a25c1d47a2397d81279890c7a49fb5d3f29c4abed0b11932684de
state() { systemctl --user show "$1" -p ActiveState --value; }
absent() {
    local rc
    if podman container exists "$1"; then return 1; else rc=$?; fi
    [[ $rc == 1 ]]
}
stopped() {
    local s
    s=$(state "$1") || return 1
    [[ "$s" == inactive || "$s" == failed ]]
}
healthy() {
    [[ "$(state "$1.service")" == active ]] &&
        [[ "$(podman inspect --format '{{.State.Running}} {{.State.Health.Status}}' "$1" 2>/dev/null)" == 'true healthy' ]]
}
status() {
    local unit container probe failed=0
    for unit in "$m1.target" "$m1-webui.service" "$m1-inference.service" "${units[@]}"; do
        printf '%s: %s\n' "$unit" "$(state "$unit")"
    done
    for container in "$m1-inference" "$m2-webui" "$m2-execution"; do
        probe=$(podman inspect --format '{{.State.Status}} {{.State.Health.Status}}' "$container" 2>/dev/null) || probe='absent or unavailable'
        printf '%s: %s\n' "$container" "$probe"
        healthy "$container" || failed=1
    done
    [[ "$(state "$m2.target")" == active && "$(state "$m2-ipc.service")" == active ]] || failed=1
    stopped "$m1.target" && stopped "$m1-webui.service" && absent "$m1-webui" || failed=1
    return "$failed"
}
ready() {
    local deadline=$((SECONDS + 420))
    while (( SECONDS < deadline )); do
        if [[ "$(state "$m2.target")" == active && "$(state "$m2-ipc.service")" == active ]] &&
            healthy "$m1-inference" && healthy "$m2-webui" && healthy "$m2-execution"; then
            status
            return
        fi
        sleep 2
    done
    echo 'M2 readiness timed out; inspect status or explicitly roll back.' >&2
    status || true
    return 1
}
verify() {
    # Inspect only selected runtime properties. Never print full inspect JSON
    # (it can contain environment credentials).
    python3 - "$webui_id" "$execution_id" <<'PY'
import json
import subprocess
import sys
import os

def inspect(name):
    return json.loads(subprocess.check_output(["podman", "container", "inspect", name]))[0]

webui = inspect("ai-contained-m2-webui")
execution = inspect("ai-contained-m2-execution")
inference = inspect("ai-contained-m1-inference")
for container, image, ram in ((webui, sys.argv[1], 4), (execution, sys.argv[2], 2)):
    assert container["Image"].removeprefix("sha256:") == image, "candidate image mismatch"
    assert container["Config"]["Labels"]["io.ai-contained.milestone"] == "M2"
    host = container["HostConfig"]
    assert host["ReadonlyRootfs"] and not host["Privileged"]
    assert host["Memory"] == host["MemorySwap"] == ram * 1024**3
    assert host["PidsLimit"] == 128
    for field in ("EffectiveCaps", "BoundingCaps"):
        assert container[field] in (None, []), f"unexpected {field}"
    assert host.get("CapAdd") in (None, []), "unexpected explicitly added capabilities"
    assert "no-new-privileges" in host.get("SecurityOpt", []), "missing no-new-privileges"
    # Podman may represent empty sets as null. Check the kernel's actual
    # masks, including the bounding set, rather than trusting inspect alone.
    capability_probe = """
from pathlib import Path
for path in ("/proc/1/status", "/proc/self/status"):
    fields = dict(line.split(":", 1) for line in Path(path).read_text().splitlines() if ":" in line)
    for field in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        assert int(fields[field].strip(), 16) == 0, f"{path}: nonzero {field}"
    assert fields["NoNewPrivs"].strip() == "1", f"{path}: NoNewPrivs not enabled"
"""
    subprocess.run(["podman", "exec", container["Id"], "python", "-c", capability_probe], check=True)
    assert "container_t" in container["ProcessLabel"], "unexpected SELinux domain"
print("PASS WebUI and Execution kernel capability masks all zero; no-new-privileges enabled")
assert len({c["ProcessLabel"] for c in (webui, execution, inference)}) == 3
assert execution["HostConfig"]["NetworkMode"] == "none"
assert not execution["NetworkSettings"].get("Networks")
assert not execution["NetworkSettings"].get("Ports")
assert not execution["HostConfig"].get("Devices")
assert not webui["HostConfig"].get("Devices")
assert set(webui["NetworkSettings"]["Networks"]) == {"ai-contained-m1-net"}
assert webui["NetworkSettings"]["Networks"]["ai-contained-m1-net"]["IPAddress"] == "10.203.71.3"
assert inference["NetworkSettings"]["Networks"]["ai-contained-m1-net"]["IPAddress"] == "10.203.71.2"
assert webui["NetworkSettings"]["Ports"]["8080/tcp"] == [{"HostIp": "127.0.0.1", "HostPort": "18080"}]
def mounts(container):
    return {m["Destination"]: m for m in container["Mounts"]}
w, e = mounts(webui), mounts(execution)
for entries, path, name in (
    (w, "/app/backend/data", "ai-contained-m2-ui"),
    (w, "/cache", "ai-contained-m2-cache"),
    (e, "/home/user/workspace", "ai-contained-m2-workspace"),
):
    assert entries[path]["Name"] == name and entries[path]["RW"]
assert w["/ipc"]["Source"] == e["/ipc"]["Source"] == os.path.join(os.environ["XDG_RUNTIME_DIR"], "ai-contained-m2-ipc")
assert not w["/ipc"]["RW"] and e["/ipc"]["RW"]
assert all(not str(m.get("Name", "")).startswith("ai-contained-m1-") for m in execution["Mounts"] + webui["Mounts"])
print("PASS M2 candidate image IDs, isolation settings, network, mounts and distinct SELinux labels")
PY
    podman exec "$m2-execution" python -c 'import os,socket; from pathlib import Path; w=Path("/home/user/workspace"); assert os.getuid()==1001 and w.stat().st_uid==1001 and os.access(w,os.W_OK); assert os.statvfs("/app").f_flag & os.ST_RDONLY; assert not Path("/dev/nvidia0").exists(); assert not ({"WEBUI_SECRET_KEY","WEBUI_ADMIN_EMAIL","WEBUI_ADMIN_PASSWORD"} & set(os.environ)); s=socket.socket(); s.settimeout(2); assert s.connect_ex(("10.203.71.2",11435)) != 0; s.close(); print("PASS Execution workspace, no WebUI secrets, no GPU and direct inference access denied")'
    podman exec "$m2-webui" python -c 'import json,urllib.request; o=urllib.request.build_opener(urllib.request.ProxyHandler({})); r=o.open("http://10.203.71.2:11435/api/tags",timeout=10); models=json.load(r)["models"]; assert models; print("PASS WebUI can reach inference and discover existing models")'
}
owned_or_absent() {
    local name=$1 expected=$2 actual
    if absent "$name"; then return 0; fi
    actual=$(podman inspect --format '{{index .Config.Labels "io.ai-contained.milestone"}} {{.Image}}' "$name") || return 1
    [[ "$actual" == "M2 $expected" || "$actual" == "M2 sha256:$expected" ]]
}
case "$1" in
    status) status; exit ;;
    verify) status; verify; exit ;;
    activate|rollback) ;;
    *) echo 'Usage: execution-manage.sh activate|rollback|status|verify' >&2; exit 2 ;;
esac
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
umask 077
exec 9>"${XDG_RUNTIME_DIR:?}/ai-contained-m2-transition.lock"
flock -n 9 || { echo 'Another M2 transition is running.' >&2; exit 1; }
systemctl --user cat "${units[@]}" "$m1.target" "$m1-inference.service" "$m1-webui.service" >/dev/null
if [[ "$1" == activate ]]; then
    for unit in "${units[@]}"; do
        stopped "$unit" || { echo "M2 unit not stopped: $unit" >&2; exit 1; }
    done
    absent "$m2-webui" && absent "$m2-execution" || { echo 'M2 container collision; aborting.' >&2; exit 1; }
    for image in "$webui_id" "$execution_id"; do
        podman image exists "$image"
    done
    for volume in workspace ui cache; do
        [[ "$(podman volume inspect --format '{{index .Labels "io.ai-contained.milestone"}}' "$m2-$volume")" == M2 ]]
    done
    for secret in "$m2-execution-key" "$m2-webui-key" "$m1-admin-email" "$m1-admin-password"; do
        podman secret inspect "$secret" >/dev/null
    done
    printf '%s\n' 'Stop M1 Core cleanly (including inference), then start M2 with the existing M1 inference service.' \
        'M1 conversation data, model volumes, secrets and units remain intact. No automatic rollback.'
    read -r -p 'Type ACTIVATE to switch to M2: ' answer
    [[ "$answer" == ACTIVATE ]] || exit 1
    bash scripts/core-manage.sh stop
    if ! systemctl --user start "$m2.target" "$m2-ipc.service" "$m2-execution.service" "$m2-webui.service" "$m1-inference.service"; then
        echo 'M2 startup failed. Inspect status; use explicit rollback if needed.' >&2
        status || true
        exit 1
    fi
    ready
    verify
    echo 'M2 activated and initial runtime checks passed. Browser and model-driven tests remain pending.'
else
    owned_or_absent "$m2-webui" "$webui_id" && owned_or_absent "$m2-execution" "$execution_id" || { echo 'Unexpected container ownership; refusing rollback.' >&2; exit 1; }
    printf '%s\n' 'Stop M2 WebUI, Execution and IPC service; restore M1 Core.' \
        'All M2 workspace/UI/cache data, images and secrets are retained.'
    read -r -p 'Type ROLLBACK to restore M1: ' answer
    [[ "$answer" == ROLLBACK ]] || exit 1
    systemctl --user stop "${units[@]}"
    for unit in "${units[@]}"; do
        stopped "$unit" || { echo "M2 unit not stopped: $unit" >&2; exit 1; }
    done
    absent "$m2-webui" && absent "$m2-execution" || { echo 'M2 containers remain; refusing M1 startup.' >&2; exit 1; }
    bash scripts/core-manage.sh start
    echo 'M1 restored; M2 resources retained.'
fi
