#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Isolated NVIDIA smoke; no model volumes, ports, or host policy changes.
set -euo pipefail
[[ $# == 0 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
[[ "$(getsebool container_use_xserver_devices)" == 'container_use_xserver_devices --> on' ]] || {
    echo 'Previously approved temporary NVIDIA SELinux permission is not active.' >&2
    exit 1
}
[[ "$(getsebool container_use_devices)" == 'container_use_devices --> off' ]]
image=localhost/ai-contained-inference:m2-r2-candidate
[[ "$(podman image inspect --format '{{index .Labels "io.ai-contained.revision"}}' "$image")" == M2-r2 ]]
id=$(podman image inspect --format '{{.Id}}' "$image")
[[ "${id#sha256:}" == 9ce2de892423355d8c7882a42a4965688d8de5ea7ce82740a77a86049b6c076e ]]
suffix=$(python3 -c 'import secrets; print(secrets.token_hex(8))')
negative="ai-contained-m2-r2-gpu-negative-$suffix"
positive="ai-contained-m2-r2-gpu-positive-$suffix"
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
        -e AI_CONTAINED_INFERENCE_MODE=nvidia
        -e INFERENCE_BIND=127.0.0.1 -e INFERENCE_CLIENT=127.0.0.1)
podman run -d --name "$negative" "${common[@]}" "$id" >/dev/null
owned+=("$negative")
for ((i=0;i<30;i++)); do
    [[ "$(podman inspect --format '{{.State.Running}}' "$negative")" == false ]] && break
    sleep 1
done
[[ "$(podman inspect --format '{{.State.Running}} {{.State.ExitCode}}' "$negative")" == 'false 1' ]]
podman logs "$negative" 2>&1 | grep -F 'CPU fallback blocked'
echo 'PASS NVIDIA startup refuses missing CUDA devices (no model loaded)'
podman run -d --name "$positive" "${common[@]}" --device nvidia.com/gpu=all "$id" >/dev/null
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
echo 'Disposable GPU smoke passed; actual Ornith inference remains to be tested after deployment.'
