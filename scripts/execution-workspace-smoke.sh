#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Recreate a disposable Execution container around a dedicated test workspace.
set -euo pipefail
[[ -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
[[ $# == 0 ]] || { echo 'Usage: run this script without arguments against the current installed Execution image.' >&2; exit 2; }
source "$(dirname -- "${BASH_SOURCE[0]}")/smoke-image.sh"
image=$(execution_image)
echo "Testing verified immutable Execution image: $image"
podman image exists "$image"
umask 077
shared=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/ai-contained-test-workspace.XXXXXXXX")
token="${shared##*.}"
volume="ai-contained-test-workspace-test-$token"
server="ai-contained-test-workspace-test-$token"
label="io.ai-contained.test=$token"
volume_created=false
owned_volume() {
    [[ "$(podman volume inspect --format '{{index .Labels "io.ai-contained.test"}}' "$volume")" == "$token" ]]
}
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
        if ! owned_volume || ! podman volume rm "$volume" >/dev/null; then
            echo "Could not remove test volume $volume" >&2
            rc=1
        fi
    fi
    rm -rf -- "$shared"
    exit "$rc"
}
chmod 0770 "$shared"
if podman volume exists "$volume" || podman container exists "$server"; then
    echo "Unexpected test resource name collision; retained $shared" >&2
    exit 1
fi
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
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
# Test-only recovery: this directory and container belong exclusively to this
# invocation. Production recovery also needs a lifecycle lock and ownership
# records for all consumers of its shared runtime directory.
recover_stopped_socket() {
    local id=$1 path="$shared/terminal.sock"
    [[ "$(podman inspect --format '{{index .Config.Labels "io.ai-contained.test"}}' "$id")" == "$token" ]] || return 1
    [[ "$(podman inspect --format '{{.State.Status}}' "$id")" == exited ]] || return 1
    [[ ! -L "$path" ]] || return 1
    if [[ -e "$path" && ! -S "$path" ]]; then
        return 1
    fi
    # Do not force removal. If the exact container has restarted, rm fails.
    podman rm "$id" >/dev/null || return 1
    # Recheck type after removal. The test directory is exclusive to this invocation.
    [[ ! -L "$path" ]] || return 1
    if [[ -S "$path" ]]; then
        # The socket belongs to a subordinate UID; avoid rm prompting on a TTY.
        rm -f -- "$path" || return 1
    fi
    [[ ! -e "$path" && ! -L "$path" ]] || return 1
}
start
first=$(podman inspect --format '{{.Id}}' "$server")
probe write
stop
start
second=$(podman inspect --format '{{.Id}}' "$server")
[[ "$first" != "$second" ]]
probe read
if recover_stopped_socket "$second"; then
    echo 'ERROR: recovery accepted a running container' >&2
    exit 1
fi
[[ -S "$shared/terminal.sock" ]]
probe read
echo 'PASS live server rejected by stale-socket recovery'
podman kill --signal KILL "$second" >/dev/null
podman wait "$second" >/dev/null
[[ "$(podman inspect --format '{{.State.Status}}' "$second")" == exited ]]
[[ -S "$shared/terminal.sock" && ! -L "$shared/terminal.sock" ]]
echo 'PASS abrupt termination left stale socket'
# Refuse to remove non-socket objects, even after an owned container exits.
mv -- "$shared/terminal.sock" "$shared/terminal.sock.saved"
printf 'do not delete' > "$shared/terminal.sock"
if recover_stopped_socket "$second"; then
    echo 'ERROR: recovery accepted a regular file' >&2
    exit 1
fi
[[ "$(cat "$shared/terminal.sock")" == 'do not delete' ]]
rm -- "$shared/terminal.sock"
mv -- "$shared/terminal.sock.saved" "$shared/terminal.sock"
echo 'PASS recovery rejects unexpected regular file'
recover_stopped_socket "$second"
echo 'PASS stopped owned container and stale socket removed'
start
third=$(podman inspect --format '{{.Id}}' "$server")
[[ "$third" != "$second" ]]
probe read
echo 'PASS workspace survives abrupt termination and recovery'
stop
owned_volume
podman volume rm "$volume" >/dev/null
volume_created=false
unset OPEN_TERMINAL_API_KEY
echo 'PASS test volume removed; no persistent deployment changed.'
