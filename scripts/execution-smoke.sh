#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Disposable candidate smoke test: no persistent mounts, no network, no pulls.
set -euo pipefail
[[ -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
image='ghcr.io/open-webui/open-terminal@sha256:ca62c2b612c1c9a9ff269fc53502352c779a3e05d4e185350232be04fa76ec29'
case "${1:-}" in
    "") ;;
    --candidate) image=localhost/ai-contained-execution:m2-candidate ;;
    --m3-reviewed)
        source "$(dirname -- "${BASH_SOURCE[0]}")/m3-smoke-image.sh"
        image=$(m3_execution_image)
        echo "Testing immutable M3 Execution image: $image"
        ;;
    *) echo "Usage: $0 [--candidate|--m3-reviewed]" >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || exit 2
podman image exists "$image"
podman run --rm -i --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --init \
    --memory=1g --memory-swap=1g --pids-limit=96 \
    --tmpfs /home/user:rw,nosuid,nodev,noexec,size=128m,mode=1777 \
    --entrypoint python "$image" - <<'PY'
import importlib.metadata
import os
import secrets
import socket
import subprocess
import time

import httpx

assert importlib.metadata.version("open-terminal") == "0.18.8"
assert os.getuid() == 1001
assert os.statvfs("/app").f_flag & os.ST_RDONLY
assert not os.path.exists("/dev/nvidia0")
assert os.access("/home/user", os.W_OK), "Disposable home tmpfs is not writable"
# Only this isolated test uses a root-owned sticky writable tmpfs.
# The persistent deployment will have a correctly owned private workspace.
key = secrets.token_urlsafe(32)
path = "/tmp/ai-contained-m2-test.sock"
env = dict(os.environ, OPEN_TERMINAL_API_KEY=key,
           OPEN_TERMINAL_ENABLE_TERMINAL="true",
           OPEN_TERMINAL_ENABLE_BROWSER="false",
           OPEN_TERMINAL_ENABLE_DESKTOP="false",
           OPEN_TERMINAL_ENABLE_AGENTS="false",
           OPEN_TERMINAL_ENABLE_NOTEBOOKS="false",
           OPEN_TERMINAL_MULTI_USER="false",
           OPEN_TERMINAL_BROWSER_NO_SANDBOX="false",
           OPEN_TERMINAL_CORS_ALLOWED_ORIGINS="http://127.0.0.1:18080",
           OPEN_TERMINAL_MAX_SESSIONS="4")
server = subprocess.Popen(["open-terminal", "run", "--ipc", path], env=env)
try:
    with httpx.Client(transport=httpx.HTTPTransport(uds=path),
                      base_url="http://localhost", timeout=10) as client:
        deadline = time.monotonic() + 45
        while True:
            if server.poll() is not None:
                raise RuntimeError(f"Server exited: {server.returncode}")
            try:
                if client.get("/health").status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if time.monotonic() >= deadline:
                raise RuntimeError("Startup timed out")
            time.sleep(0.5)
        print("PASS Unix socket health")
        assert os.stat(path).st_mode & 0o777 == 0o600
        assert client.post("/execute", json={"command": "true"}).status_code == 401
        assert client.post("/execute", headers={"Authorization": "Bearer invalid"},
                           json={"command": "true"}).status_code == 401
        print("PASS missing and invalid execution credentials denied")
        config = client.get("/api/config").raise_for_status().json()["features"]
        for feature in ("browser", "desktop", "agents", "notebooks"):
            assert config[feature] is False, (feature, config[feature])
        assert config["terminal"] is True
        print("PASS feature restrictions")
        headers = {"Authorization": f"Bearer {key}"}
        response = client.post("/execute?wait=5", headers=headers,
                               json={"command": "printf M2_SMOKE_OK"}).raise_for_status().json()
        assert response["exit_code"] == 0 and "M2_SMOKE_OK" in str(response.get("output")), response
        print("PASS authenticated command and output")
        # No TCP listener was requested. Verify the default port is not exposed even locally.
        with socket.socket() as sock:
            sock.settimeout(2)
            assert sock.connect_ex(("127.0.0.1", 8000)) != 0
        print("PASS no local default TCP listener")
        with socket.socket() as sock:
            sock.settimeout(2)
            assert sock.connect_ex(("1.1.1.1", 443)) != 0
        print("PASS external IPv4 connection denied")
finally:
    server.terminate()
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()
PY
echo 'Disposable Execution smoke test passed; no persistent volumes created.'
