#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Disposable cross-container UDS test. Does not mount or alter the installed Core.
set -euo pipefail
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
server_image='ghcr.io/open-webui/open-terminal@sha256:ca62c2b612c1c9a9ff269fc53502352c779a3e05d4e185350232be04fa76ec29'
client_image=localhost/ai-contained-webui:m1
case "${1:-}" in
    "") server_command=(--entrypoint open-terminal "$server_image" run --ipc /ipc/terminal.sock) ;;
    --candidate) server_image=localhost/ai-contained-execution:m2-candidate; server_command=("$server_image") ;;
    *) echo "Usage: $0 [--candidate]" >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || exit 2
podman image exists "$server_image"
podman image exists "$client_image"
umask 077
shared=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/ai-contained-m2-uds.XXXXXXXX")
server="ai-contained-m2-uds-test-${shared##*.}"
started=false
relay_dir=''
cleanup() {
    if [[ $started == true ]]; then
        podman rm -f "$server" >/dev/null || { echo "Cleanup failed: $server; retained $shared" >&2; return 1; }
    fi
    rm -rf -- "$shared"
    if [[ -n "$relay_dir" ]]; then rm -rf -- "$relay_dir"; fi
}
trap cleanup EXIT
relay_dir=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/ai-contained-m2-relay.XXXXXXXX")
cp -- "$(dirname "$0")/../core/execution_relay.py" "$relay_dir/relay.py"
# Owner is mapped container UID 0, group is mapped GID 0.
# Server UID 1001 uses GID 0; client UID 0 can traverse.
chmod 0770 "$shared"
export OPEN_TERMINAL_API_KEY
OPEN_TERMINAL_API_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
podman run -d --name "$server" --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --init \
    --memory=1g --memory-swap=1g --pids-limit=96 \
    --tmpfs /home/user:rw,nosuid,nodev,noexec,size=128m,mode=1777 \
    -v "$shared:/ipc:rw,z" \
    -e OPEN_TERMINAL_API_KEY \
    -e OPEN_TERMINAL_ENABLE_BROWSER=false -e OPEN_TERMINAL_ENABLE_DESKTOP=false \
    -e OPEN_TERMINAL_ENABLE_AGENTS=false -e OPEN_TERMINAL_ENABLE_NOTEBOOKS=false \
    -e OPEN_TERMINAL_MULTI_USER=false -e OPEN_TERMINAL_BROWSER_NO_SANDBOX=false \
    -e OPEN_TERMINAL_MAX_SESSIONS=4 \
    "${server_command[@]}" >/dev/null
started=true
for ((i=0;i<45;i++)); do
    if podman exec "$server" python -c 'import os,stat; p="/ipc/terminal.sock"; assert stat.S_ISSOCK(os.lstat(p).st_mode); os.chmod(p,0o660)' 2>/dev/null; then
        break
    fi
    if [[ "$(podman inspect --format '{{.State.Running}}' "$server")" != true ]]; then
        podman logs "$server" >&2
        exit 1
    fi
    sleep 1
done
podman exec "$server" python -c 'import os,stat; p="/ipc/terminal.sock"; s=os.lstat(p); assert stat.S_ISSOCK(s.st_mode) and stat.S_IMODE(s.st_mode)==0o660'
echo "Server SELinux: $(podman inspect --format '{{.ProcessLabel}}' "$server")"
podman run --rm -i --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --init \
    --memory=1g --memory-swap=1g --pids-limit=96 \
    --user 0:0 -v "$shared:/ipc:ro,z" -v "$relay_dir/relay.py:/relay.py:ro,Z" -e OPEN_TERMINAL_API_KEY \
    --entrypoint python "$client_image" - <<'PY'
import asyncio
import os
import stat
import subprocess
import sys
import aiohttp

async def main():
    print("Client SELinux:", open("/proc/self/attr/current").read().strip())
    assert os.statvfs("/ipc").f_flag & os.ST_RDONLY
    assert stat.S_ISSOCK(os.lstat("/ipc/terminal.sock").st_mode)
    connector = aiohttp.UnixConnector(path="/ipc/terminal.sock")
    async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=15)) as client:
        async with client.get("http://localhost/health") as r:
            assert r.status == 200, r.status
        print("PASS cross-container Unix socket health")
        async with client.post("http://localhost/execute", json={"command": "true"}) as r:
            assert r.status == 401, r.status
        async with client.post("http://localhost/execute?wait=5",
                               headers={"Authorization": "Bearer " + os.environ["OPEN_TERMINAL_API_KEY"]},
                               json={"command": "printf M2_CROSS_CONTAINER_OK"}) as r:
            assert r.status == 200, r.status
            response = await r.json()
            assert response["exit_code"] == 0 and "M2_CROSS_CONTAINER_OK" in str(response["output"]), response
        print("PASS authenticated command round trip via aiohttp")
    print("PASS client socket-directory mount read-only")

async def relay_test():
    process = subprocess.Popen([sys.executable, "/relay.py"])
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
            for _ in range(40):
                if process.poll() is not None:
                    raise RuntimeError("Relay exited")
                try:
                    async with client.get("http://127.0.0.1:18081/health") as r:
                        assert r.status == 200, r.status
                    break
                except aiohttp.ClientConnectionError:
                    await asyncio.sleep(0.25)
            else:
                raise RuntimeError("Relay startup timed out")
            headers = {"Authorization": "Bearer " + os.environ["OPEN_TERMINAL_API_KEY"]}
            async with client.post("http://127.0.0.1:18081/execute", json={"command": "true"}) as r:
                assert r.status == 401, r.status
            async with client.post("http://127.0.0.1:18081/execute?wait=5", headers=headers,
                                   json={"command": "printf M2_RELAY_OK"}) as r:
                assert r.status == 200, r.status
                response = await r.json()
                assert response["exit_code"] == 0 and "M2_RELAY_OK" in str(response["output"]), response
            print("PASS loopback HTTP relay with authentication")
            async with client.ws_connect("http://127.0.0.1:18081/events") as ws:
                await ws.send_json({"type": "auth", "token": "invalid"})
                msg = await ws.receive(timeout=5)
                assert msg.type == aiohttp.WSMsgType.CLOSE and msg.data == 4001, msg
            print("PASS WebSocket handshake and invalid-auth rejection through relay")
            async with client.ws_connect("http://127.0.0.1:18081/events") as ws:
                await ws.send_json({"type": "auth", "token": os.environ["OPEN_TERMINAL_API_KEY"]})
                await ws.send_json({"type": "subscribe", "path": "."})
                assert (await ws.receive_json(timeout=10))["type"] == "fs:ready"
                async with client.post("http://127.0.0.1:18081/execute?wait=5", headers=headers,
                                       json={"command": "printf test > m2-ws-probe.txt"}) as r:
                    assert r.status == 200 and (await r.json())["exit_code"] == 0
                assert (await ws.receive_json(timeout=10))["type"] == "fs:change"
            print("PASS authenticated WebSocket filesystem events through relay")
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

asyncio.run(main())
asyncio.run(relay_test())
PY
unset OPEN_TERMINAL_API_KEY
echo 'Cross-container smoke test passed.'
