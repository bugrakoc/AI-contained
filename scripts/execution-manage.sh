#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Explicit M2 candidate transition; no builds, installs, enablement, or data deletion.
set -euo pipefail
if [[ ${1:-} != status && ${1:-} != verify ]]; then
    echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
    exit 1
fi
cd -- "$(dirname -- "$0")/.."
[[ $# == 1 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 2
m1=ai-contained-m1
m2=ai-contained-m2
units=("$m2.target" "$m2-webui.service" "$m2-execution.service" "$m2-ipc.service")
# Both exact, operator-tested image pairs are supported for revision rollback.
qdir="${XDG_CONFIG_HOME:-$HOME/.config}/containers/systemd"
configured_image() {
    local line
    line=$(grep '^Image=' "$qdir/$1.container") || return 1
    line=${line#Image=}
    printf '%s\n' "${line#sha256:}"
}
webui_id=$(configured_image "$m2-webui")
inference_id=$(configured_image "$m1-inference")
case "$inference_id:$webui_id" in
    5f3659dfb7dbd4ce2b059c982f41c069a2f819890ae97bc65d63edf7e534e9ed:0e87e578987cb9b6aa7fcf4b1bd352666d303a416c581e909f48c9f489d341e3) revision=r1 ;;
    9ce2de892423355d8c7882a42a4965688d8de5ea7ce82740a77a86049b6c076e:f33f745a10b345b30a3b95cd8ea7c79e01fccae4c6395c18a79640c93cdbbb3f)
        revision=r2
        [[ "$(grep '^Environment=AI_CONTAINED_INFERENCE_MODE=' "$qdir/$m1-inference.container")" == 'Environment=AI_CONTAINED_INFERENCE_MODE=nvidia' ]] || {
            echo 'R2 requires explicit NVIDIA mode.' >&2; exit 1;
        } ;;
    *) echo 'Unreviewed or mixed image pair; inspect revision transition.' >&2; exit 1 ;;
esac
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
    local qdir="${XDG_CONFIG_HOME:-$HOME/.config}/containers/systemd" webui_ram
    # Require the live limit to match one of the two reviewed installed profiles.
    case "$(grep '^PodmanArgs=' "$qdir/$m2-webui.container")" in
        'PodmanArgs=--no-hosts --memory=4g --memory-swap=4g') webui_ram=4 ;;
        'PodmanArgs=--no-hosts --memory=2g --memory-swap=2g') webui_ram=2 ;;
        *) echo 'Unreviewed WebUI resource profile.' >&2; return 1 ;;
    esac
    python3 -I - "$webui_id" "$execution_id" "$webui_ram" "$inference_id" "$revision" <<'PY'
import json
import subprocess
import sys
import os

def inspect(name):
    return json.loads(subprocess.check_output(["podman", "container", "inspect", name]))[0]

webui = inspect("ai-contained-m2-webui")
execution = inspect("ai-contained-m2-execution")
inference = inspect("ai-contained-m1-inference")
if not (inference["Image"].removeprefix("sha256:") == sys.argv[4]):
    raise SystemExit("Legacy verification check failed")
if sys.argv[5] == "r2":
    if not ([v for v in inference["Config"]["Env"] if v.startswith("AI_CONTAINED_INFERENCE_MODE=")] == ["AI_CONTAINED_INFERENCE_MODE=nvidia"]):
        raise SystemExit("Legacy verification check failed")
    if not (inference["HostConfig"]["Memory"] == 24 * 1024**3):
        raise SystemExit("Legacy verification check failed")
    if not (inference["HostConfig"]["MemorySwap"] == 28 * 1024**3):
        raise SystemExit("Legacy verification check failed")
    subprocess.run(["podman", "exec", inference["Id"], "python", "/opt/ai-contained/health.py"], check=True)
    print("PASS R2 inference image, NVIDIA health and memory policy")
for container, image, ram in ((webui, sys.argv[1], int(sys.argv[3])), (execution, sys.argv[2], 2)):
    if not (container["Image"].removeprefix("sha256:") == image):
        raise SystemExit("Legacy verification check failed")
    if not (container["Config"]["Labels"]["io.ai-contained.milestone"] == "M2"):
        raise SystemExit("Legacy verification check failed")
    host = container["HostConfig"]
    if not (host["ReadonlyRootfs"] and not host["Privileged"]):
        raise SystemExit("Legacy verification check failed")
    if not (host["Memory"] == host["MemorySwap"] == ram * 1024**3):
        raise SystemExit("Legacy verification check failed")
    if not (host["PidsLimit"] == 128):
        raise SystemExit("Legacy verification check failed")
    for field in ("EffectiveCaps", "BoundingCaps"):
        if not (container[field] in (None, [])):
            raise SystemExit("Legacy verification check failed")
    if not (host.get("CapAdd") in (None, [])):
        raise SystemExit("Legacy verification check failed")
    if not ("no-new-privileges" in host.get("SecurityOpt", [])):
        raise SystemExit("Legacy verification check failed")
    # Podman may represent empty sets as null. Check the kernel's actual
    # masks, including the bounding set, rather than trusting inspect alone.
    capability_probe = """
from pathlib import Path
for path in ("/proc/1/status", "/proc/self/status"):
    fields = dict(line.split(":", 1) for line in Path(path).read_text().splitlines() if ":" in line)
    for field in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        if not (int(fields[field].strip(), 16) == 0):
            raise SystemExit("Legacy verification check failed")
    if not (fields["NoNewPrivs"].strip() == "1"):
        raise SystemExit("Legacy verification check failed")
"""
    subprocess.run(["podman", "exec", container["Id"], "python", "-I", "-c", capability_probe], check=True)
    if not ("container_t" in container["ProcessLabel"]):
        raise SystemExit("Legacy verification check failed")
print("PASS WebUI and Execution kernel capability masks all zero; no-new-privileges enabled")
if not (len({c["ProcessLabel"] for c in (webui, execution, inference)}) == 3):
    raise SystemExit("Legacy verification check failed")
if not (execution["HostConfig"]["NetworkMode"] == "none"):
    raise SystemExit("Legacy verification check failed")
# Podman can include a synthetic "none" network and unbound EXPOSE
# entries even when the container has no network attachment or published port.
networks = execution["NetworkSettings"].get("Networks") or {}
if not (set(networks) <= {"none"}):
    raise SystemExit("Legacy verification check failed")
if "none" in networks:
    placeholder = networks["none"]
    if not (placeholder.get("NetworkID") in ("none", "", None)):
        raise SystemExit("Legacy verification check failed")
    for field in ("EndpointID", "Gateway", "IPAddress", "IPv6Gateway", "GlobalIPv6Address", "MacAddress"):
        if not (not placeholder.get(field)):
            raise SystemExit("Legacy verification check failed")
    for field in ("IPPrefixLen", "GlobalIPv6PrefixLen"):
        if not (not placeholder.get(field)):
            raise SystemExit("Legacy verification check failed")
ports = execution["NetworkSettings"].get("Ports") or {}
if not (all(bindings in (None, []) for bindings in ports.values())):
    raise SystemExit("Legacy verification check failed")
if not (not any((execution["HostConfig"].get("PortBindings") or {}).values())):
    raise SystemExit("Legacy verification check failed")
network_probe = """
import socket
from pathlib import Path
if not ({name for _, name in socket.if_nameindex()} == {"lo"}):
    raise SystemExit("Legacy verification check failed")
routes = Path("/proc/net/route").read_text().splitlines()
if not (len(routes) == 1 and routes[0].split()[0] == "Iface"):
    raise SystemExit("Legacy verification check failed")
# IPv6 may be disabled or have loopback/unreachable entries; no non-loopback
# route is acceptable, regardless of the destination or its flags.
ipv6 = Path("/proc/net/ipv6_route")
if ipv6.exists():
    if not (all(line.split()[-1] == "lo" for line in ipv6.read_text().splitlines() if line.strip())):
        raise SystemExit("Legacy verification check failed")
"""
subprocess.run(["podman", "exec", execution["Id"], "python", "-I", "-c", network_probe], check=True)
print("PASS Execution has only loopback, no IPv4 routes, no non-loopback IPv6 routes and no published ports")
if not (not execution["HostConfig"].get("Devices")):
    raise SystemExit("Legacy verification check failed")
if not (not webui["HostConfig"].get("Devices")):
    raise SystemExit("Legacy verification check failed")
if not (set(webui["NetworkSettings"]["Networks"]) == {"ai-contained-m1-net"}):
    raise SystemExit("Legacy verification check failed")
if not (webui["NetworkSettings"]["Networks"]["ai-contained-m1-net"]["IPAddress"] == "10.203.71.3"):
    raise SystemExit("Legacy verification check failed")
if not (inference["NetworkSettings"]["Networks"]["ai-contained-m1-net"]["IPAddress"] == "10.203.71.2"):
    raise SystemExit("Legacy verification check failed")
if not (webui["NetworkSettings"]["Ports"]["8080/tcp"] == [{"HostIp": "127.0.0.1", "HostPort": "18080"}]):
    raise SystemExit("Legacy verification check failed")
def mounts(container):
    return {m["Destination"]: m for m in container["Mounts"]}
w, e = mounts(webui), mounts(execution)
for entries, path, name in (
    (w, "/app/backend/data", "ai-contained-m2-ui"),
    (w, "/cache", "ai-contained-m2-cache"),
    (e, "/home/user/workspace", "ai-contained-m2-workspace"),
):
    if not (entries[path]["Name"] == name and entries[path]["RW"]):
        raise SystemExit("Legacy verification check failed")
if not (w["/ipc"]["Source"] == e["/ipc"]["Source"] == os.path.join(os.environ["XDG_RUNTIME_DIR"], "ai-contained-m2-ipc")):
    raise SystemExit("Legacy verification check failed")
if not (not w["/ipc"]["RW"] and e["/ipc"]["RW"]):
    raise SystemExit("Legacy verification check failed")
if not (all(not str(m.get("Name", "")).startswith("ai-contained-m1-") for m in execution["Mounts"] + webui["Mounts"])):
    raise SystemExit("Legacy verification check failed")
print("PASS M2 candidate image IDs, isolation settings, network, mounts and distinct SELinux labels")
PY
    podman exec "$m2-execution" python -I -c 'import os,socket,sys; from pathlib import Path; w=Path("/home/user/workspace"); ok=os.getuid()==1001 and w.stat().st_uid==1001 and os.access(w,os.W_OK) and bool(os.statvfs("/app").f_flag & os.ST_RDONLY) and not Path("/dev/nvidia0").exists() and not ({"WEBUI_SECRET_KEY","WEBUI_ADMIN_EMAIL","WEBUI_ADMIN_PASSWORD"} & set(os.environ)); sys.exit(1) if not ok else None; s=socket.socket(); s.settimeout(2); sys.exit(1) if s.connect_ex(("10.203.71.2",11435)) == 0 else None; s.close(); print("PASS Execution workspace, no WebUI secrets, no GPU and direct inference access denied")'
    podman exec "$m2-webui" python -I -c 'import json,urllib.request,sys; o=urllib.request.build_opener(urllib.request.ProxyHandler({})); r=o.open("http://10.203.71.2:11435/api/tags",timeout=10); models=json.load(r)["models"]; sys.exit(1) if not models else None; print("PASS WebUI can reach inference and discover existing models")'
}
owned_or_absent() {
    local name=$1 expected=$2 actual
    if absent "$name"; then return 0; fi
    actual=$(podman inspect --format '{{index .Config.Labels "io.ai-contained.milestone"}} {{.Image}}' "$name") || return 1
    [[ "$actual" == "M2 $expected" || "$actual" == "M2 sha256:$expected" ]]
}
container_id() {
    podman container inspect --format '{{.Id}}' "$1"
}
restart_test() {
    status
    verify
    owned_or_absent "$m2-webui" "$webui_id" && owned_or_absent "$m2-execution" "$execution_id" || return 1
    printf '%s\n' 'Restart Execution, WebUI and shared inference individually; active tasks will be interrupted.' \
        'Use one synthetic workspace file and authenticated file download checks. No persistent volumes are removed.'
    read -r -p 'Type TEST to run the independent restart tests: ' answer
    [[ "$answer" == TEST ]] || return 1
    local marker token before_execution before_webui before_inference
    token=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
    marker="/home/user/workspace/ai-contained-m2-lifecycle-$token.txt"
    # Create exclusively, never overwrite an existing workspace file.
    podman exec "$m2-execution" python -I -c 'import sys; from pathlib import Path; p=Path(sys.argv[1]); f=p.open("x"); f.write("M2_LIFECYCLE_OK:"+sys.argv[2]); f.close()' "$marker" "$token"
    echo "Synthetic workspace marker: $marker"
    proxy_probe() {
        podman exec -i "$m2-webui" python - "$marker" "$token" <<'PYPROBE'
import asyncio
import os
import sys
import aiohttp

async def main():
    base = "http://127.0.0.1:8080"
    machine = base + "/api/v1/machines/ai-contained-execution"
    async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=20)) as client:
        async with client.post(base + "/api/v1/auths/signin", json={
            "email": os.environ["WEBUI_ADMIN_EMAIL"],
            "password": os.environ["WEBUI_ADMIN_PASSWORD"],
        }) as response:
            if not (response.status == 200):
                raise SystemExit("Legacy verification check failed")
            auth = await response.json()
        headers = {"Authorization": "Bearer " + auth["token"]}
        async with client.get(machine + "/files/view", headers=headers,
                              params={"path": sys.argv[1]}) as response:
            if not (response.status == 200):
                raise SystemExit("Legacy verification check failed")
            if not (response.headers["Content-Disposition"].startswith("attachment;")):
                raise SystemExit("Legacy verification check failed")
            if not (await response.read() == ("M2_LIFECYCLE_OK:" + sys.argv[2]).encode()):
                raise SystemExit("Legacy verification check failed")
        async with client.post(machine + "/execute?wait=5", headers=headers,
                               json={"command": "printf M2_RESTART_OK"}) as response:
            if not (response.status == 200):
                raise SystemExit("Legacy verification check failed")
            result = await response.json()
            if not (result["exit_code"] == 0 and "M2_RESTART_OK" in str(result["output"])):
                raise SystemExit("Legacy verification check failed")
asyncio.run(main())
PYPROBE
    }
    proxy_probe
    before_execution=$(container_id "$m2-execution")
    before_webui=$(container_id "$m2-webui")
    before_inference=$(container_id "$m1-inference")
    systemctl --user restart "$m2-execution.service"
    ready
    [[ "$(container_id "$m2-execution")" != "$before_execution" ]]
    [[ "$(container_id "$m2-webui")" == "$before_webui" ]]
    [[ "$(container_id "$m1-inference")" == "$before_inference" ]]
    proxy_probe
    echo 'PASS independent Execution restart, persistent workspace and existing WebUI relay'
    before_execution=$(container_id "$m2-execution")
    systemctl --user restart "$m2-webui.service"
    ready
    [[ "$(container_id "$m2-webui")" != "$before_webui" ]]
    [[ "$(container_id "$m2-execution")" == "$before_execution" ]]
    [[ "$(container_id "$m1-inference")" == "$before_inference" ]]
    proxy_probe
    echo 'PASS independent WebUI restart, authenticated machine connection and persistent workspace'
    before_webui=$(container_id "$m2-webui")
    systemctl --user restart "$m1-inference.service"
    ready
    [[ "$(container_id "$m1-inference")" != "$before_inference" ]]
    [[ "$(container_id "$m2-webui")" == "$before_webui" ]]
    [[ "$(container_id "$m2-execution")" == "$before_execution" ]]
    proxy_probe
    echo 'PASS independent inference restart, unchanged WebUI and Execution'
    verify
    # Remove only the exact synthetic file, if still a regular file with
    # the original contents. On earlier failure retain it for inspection.
    podman exec "$m2-execution" python -I -c 'import sys,stat; from pathlib import Path; p=Path(sys.argv[1]); sys.exit(1) if not stat.S_ISREG(p.lstat().st_mode) else None; sys.exit(1) if p.read_text()!="M2_LIFECYCLE_OK:"+sys.argv[2] else None; p.unlink()' "$marker" "$token"
    echo 'PASS independent restart suite completed; synthetic marker removed'
}
case "$1" in
    status) status; exit ;;
    verify) status; verify; exit ;;
    activate|rollback|restart-test) ;;
    *) echo 'Usage: execution-manage.sh activate|rollback|status|verify|restart-test' >&2; exit 2 ;;
esac
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
umask 077
exec 9>"${XDG_RUNTIME_DIR:?}/ai-contained-m2-transition.lock"
flock -n 9 || { echo 'Another M2 transition is running.' >&2; exit 1; }
systemctl --user cat "${units[@]}" "$m1.target" "$m1-inference.service" "$m1-webui.service" >/dev/null
if [[ "$1" == restart-test ]]; then
    restart_test
    exit
fi
if [[ "$1" == activate ]]; then
    for unit in "${units[@]}"; do
        stopped "$unit" || { echo "M2 unit not stopped: $unit" >&2; exit 1; }
    done
    absent "$m2-webui" && absent "$m2-execution" || { echo 'M2 container collision; aborting.' >&2; exit 1; }
    for image in "$webui_id" "$execution_id" "$inference_id"; do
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
