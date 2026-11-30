#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Recreate a disposable Execution container around a dedicated test workspace.
set -euo pipefail
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
image=localhost/ai-contained-execution:m2-candidate
podman image exists "$image"
umask 077
shared=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/ai-contained-m2-workspace.XXXXXXXX")
token="${shared##*.}"
volume="ai-contained-m2-workspace-test-$token"
server="ai-contained-m2-workspace-test-$token"
label="io.ai-contained.test=$token"
volume_created=false
cleanup() {
    local rc=$?
    trap - EXIT
    if podman container exists "$server"; then
        if [[ "$(podman inspect --format '{{index .Config.Labels "io.ai-contained.test"}}' "$server")" != "$token" ]] || ! podman rm -f "$server" >/dev/null; then
            echo "Could not safely clean $server; retaining test resources at $shared" >&2
            exit 1
        fi
    fi
    if [[ $volume_created == true ]]; then
        if ! podman volume rm "$volume" >/dev/null; then
            echo "Could not remove test volume $volume" >&2
            rc=1
        fi
    fi
    rm -rf -- "$shared"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
chmod 0770 "$shared"
if podman volume exists "$volume" || podman container exists "$server"; then
    echo 'Unexpected test resource name collision' >&2
    exit 1
fi
podman volume create --label "$label" "$volume" >/dev/null
volume_created=true
export OPEN_TERMINAL_API_KEY
OPEN_TERMINAL_API_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
start() {
    [[ ! -e "$shared/terminal.sock" && ! -L "$shared/terminal.sock" ]]
    podman run -d --name "$server" --label "$label" --pull=never \
        --network=none --read-only --cap-drop=all --security-opt=no-new-privileges \
        --memory=2g --memory-swap=2g --pids-limit=128 \
        --tmpfs /home/user:rw,nosuid,nodev,noexec,size=128m,mode=1777 \
        -v "$volume:/home/user/workspace:Z,U,nocopy" \
        -v "$shared:/ipc:rw,z" \
        -e OPEN_TERMINAL_API_KEY \
        -e OPEN_TERMINAL_START_DIR=/home/user/workspace \
        -e OPEN_TERMINAL_FILE_BROWSER_ROOT=/home/user/workspace \
        -e OPEN_TERMINAL_EXECUTE_TIMEOUT=120 \
        -e OPEN_TERMINAL_MAX_SESSIONS=4 \
        "$image" >/dev/null
    for ((i=0;i<45;i++)); do
        if podman exec "$server" python -c 'import httpx; c=httpx.Client(transport=httpx.HTTPTransport(uds="/ipc/terminal.sock"),base_url="http://localhost",timeout=2); assert c.get("/health").status_code==200' 2>/dev/null; then
            return
        fi
        if [[ "$(podman inspect --format '{{.State.Running}}' "$server")" != true ]]; then break; fi
        sleep 1
    done
    podman logs "$server" >&2
    return 1
}
probe() {
    podman exec -i "$server" python - "$1" <<'PY'
import os
import sys
from pathlib import Path
import httpx
workspace = Path("/home/user/workspace")
assert workspace.is_dir()
assert workspace.stat().st_uid == 1001
assert os.access(workspace, os.W_OK)
assert os.statvfs("/app").f_flag & os.ST_RDONLY
assert os.getuid() == 1001
headers = {"Authorization": "Bearer " + os.environ["OPEN_TERMINAL_API_KEY"]}
with httpx.Client(transport=httpx.HTTPTransport(uds="/ipc/terminal.sock"),
                  base_url="http://localhost", headers=headers, timeout=15) as client:
    def run(command):
        result = client.post("/execute?wait=5", json={"command": command}).raise_for_status().json()
        assert result["exit_code"] == 0, result
        return str(result["output"])
    assert "/home/user/workspace" in run("pwd")
    if sys.argv[1] == "write":
        run("umask 077; printf M2_PERSISTENCE_OK > persistence.txt")
        assert (workspace / "persistence.txt").read_text() == "M2_PERSISTENCE_OK"
        print("PASS workspace ownership, default command directory and write")
    else:
        assert "M2_PERSISTENCE_OK" in run("cat persistence.txt")
        assert (workspace / "persistence.txt").read_text() == "M2_PERSISTENCE_OK"
        print("PASS workspace survives container replacement")
PY
}
stop() {
    podman stop --time 15 "$server" >/dev/null
    podman rm "$server" >/dev/null
    [[ ! -e "$shared/terminal.sock" && ! -L "$shared/terminal.sock" ]]
    echo 'PASS graceful shutdown removed IPC socket'
}
start
first=$(podman inspect --format '{{.Id}}' "$server")
probe write
stop
start
second=$(podman inspect --format '{{.Id}}' "$server")
[[ "$first" != "$second" ]]
probe read
stop
podman volume rm "$volume" >/dev/null
volume_created=false
unset OPEN_TERMINAL_API_KEY
echo 'PASS test volume removed; no persistent deployment changed.'
