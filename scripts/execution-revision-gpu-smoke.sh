#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Isolated NVIDIA smoke; no model volumes, ports, or host policy changes.
set -euo pipefail
m3=false
case "${1:-}" in
    "") [[ $# == 0 ]] || exit 2 ;;
    --m3-reviewed) [[ $# == 1 ]] || exit 2; m3=true ;;
    *) echo 'Usage: execution-revision-gpu-smoke.sh [--m3-reviewed]' >&2; exit 2 ;;
esac
[[ -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
[[ "$(getsebool container_use_xserver_devices)" == 'container_use_xserver_devices --> on' ]] || {
    echo 'Previously approved temporary NVIDIA SELinux permission is not active.' >&2
    exit 1
}
[[ "$(getsebool container_use_devices)" == 'container_use_devices --> off' ]]
if [[ $m3 == true ]]; then
    image=localhost/ai-contained-inference:m3-0271b880e8dc8f55710a9f69
    expected=4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265
    [[ "$(podman image inspect --format '{{index .Labels "io.ai-contained.build-plan"}}' "$image")" == f3e5602b5265f231c9fe9cd51b3dadffe34ad27383859404e2b37d4507b99198 ]]
else
    image=localhost/ai-contained-inference:m2-r2-candidate
    expected=9ce2de892423355d8c7882a42a4965688d8de5ea7ce82740a77a86049b6c076e
    [[ "$(podman image inspect --format '{{index .Labels "io.ai-contained.revision"}}' "$image")" == M2-r2 ]]
fi
id=$(podman image inspect --format '{{.Id}}' "$image")
[[ "${id#sha256:}" == "$expected" ]]
echo "Testing immutable inference image: $expected"
suffix=$(python3 -c 'import secrets; print(secrets.token_hex(8))')
negative="ai-contained-m2-r2-gpu-negative-$suffix"
positive="ai-contained-m2-r2-gpu-positive-$suffix"
cpu="ai-contained-m3-cpu-$suffix"
owned=()
umask 077
fixture=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/ai-contained-m2-r2-models.XXXXXXXX")
cleanup() {
    for name in "${owned[@]}"; do
        podman rm -f "$name" >/dev/null || { echo "Cleanup failed: $name; retained $fixture" >&2; return 1; }
    done
    rm -rf -- "$fixture"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Ollama requires its model store layout even when no models are installed.
# Use an initialized, empty synthetic store, mounted read-only as in production.
mkdir -- "$fixture/blobs" "$fixture/manifests"
common=(--pull=never --network=none --read-only --cap-drop=all --security-opt=no-new-privileges
        --init --memory=1g --memory-swap=1g --pids-limit=128
        --tmpfs /root/.ollama:rw,nosuid,nodev,size=64m
        -v "$fixture:/models:ro,z"
        -e INFERENCE_BIND=127.0.0.1 -e INFERENCE_CLIENT=127.0.0.1)
podman run -d --name "$negative" "${common[@]}" -e AI_CONTAINED_INFERENCE_MODE=nvidia "$id" >/dev/null
owned+=("$negative")
for ((i=0;i<30;i++)); do
    [[ "$(podman inspect --format '{{.State.Running}}' "$negative")" == false ]] && break
    sleep 1
done
[[ "$(podman inspect --format '{{.State.Running}} {{.State.ExitCode}}' "$negative")" == 'false 1' ]]
podman logs "$negative" 2>&1 | grep -F 'CPU fallback blocked'
echo 'PASS NVIDIA startup refuses missing CUDA devices (no model loaded)'
podman run -d --name "$positive" "${common[@]}" -e AI_CONTAINED_INFERENCE_MODE=nvidia --device nvidia.com/gpu=all "$id" >/dev/null
owned+=("$positive")
ready=false
for ((i=0;i<120;i++)); do
    if podman exec "$positive" python /opt/ai-contained/health.py >/dev/null 2>&1; then
        ready=true
        break
    fi
    if [[ "$(podman inspect --format '{{.State.Running}}' "$positive")" != true ]]; then break; fi
    sleep 1
done
if [[ "$ready" != true ]]; then
    podman logs --tail 80 "$positive" >&2
    exit 1
fi
podman logs "$positive" 2>&1 | grep -F 'AI-contained: NVIDIA startup checks passed'
podman exec "$positive" python -c 'import json,urllib.request; r=urllib.request.urlopen("http://127.0.0.1:11435/api/ps",timeout=5); assert json.load(r)["models"] == []'
podman stop -t 30 "$positive" >/dev/null
echo 'PASS CUDA startup, filtered health, empty model list and graceful stop'
if [[ $m3 == true ]]; then
    # No production model volume, no network and no actual generation.
    podman run -d --name "$cpu" "${common[@]}" -e AI_CONTAINED_INFERENCE_MODE=cpu "$id" >/dev/null
    owned+=("$cpu")
    ready=false
    for ((i=0;i<120;i++)); do
        if podman exec "$cpu" python /opt/ai-contained/health.py >/dev/null 2>&1; then
            ready=true
            break
        fi
        if [[ "$(podman inspect --format '{{.State.Running}}' "$cpu")" != true ]]; then break; fi
        sleep 1
    done
    if [[ $ready != true ]]; then
        podman logs --tail 80 "$cpu" >&2
        exit 1
    fi
    [[ "$(podman inspect --format '{{.HostConfig.NetworkMode}}' "$cpu")" == none ]]
    podman exec -i "$cpu" python - <<'CPU_CHECK'
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

assert os.environ["AI_CONTAINED_INFERENCE_MODE"] == "cpu"
assert not Path("/dev/nvidia0").exists()
assert os.statvfs("/models").f_flag & os.ST_RDONLY
assert os.statvfs("/").f_flag & os.ST_RDONLY
status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
assert int(status["CapEff"].strip(), 16) == 0
assert status["NoNewPrivs"].strip() == "1"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
base = "http://127.0.0.1:11435"
with opener.open(base + "/api/version", timeout=5) as response:
    assert json.load(response)["version"] == "0.40.18"
with opener.open(base + "/api/tags", timeout=5) as response:
    assert json.load(response)["models"] == []
for method, path in (("POST", "/api/pull"), ("DELETE", "/api/delete"), ("POST", "/api/create")):
    try:
        opener.open(urllib.request.Request(base + path, data=b"{}", method=method), timeout=5)
    except urllib.error.HTTPError as error:
        assert error.code == 403, error.code
    else:
        raise AssertionError("Unexpected management access")
print("PASS explicit CPU startup, pinned Ollama, empty model store, runtime restrictions and API management denials")
CPU_CHECK
    podman stop -t 30 "$cpu" >/dev/null
    [[ "$(podman inspect --format '{{.State.ExitCode}}' "$cpu")" == 0 ]]
    echo 'PASS CPU graceful stop'
fi
echo 'Disposable inference smoke passed; actual model inference remains untested.'
