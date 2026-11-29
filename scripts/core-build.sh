#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Explicit operator provisioning step: downloads exactly the approved pinned base.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
[[ $EUID != 0 ]] || { echo 'Run as an unprivileged user.' >&2; exit 1; }
[[ "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 1
[[ "$(uname -m)" == x86_64 ]] || { echo 'M1 supports x86-64 only.' >&2; exit 1; }
ref=$(grep -vE '^(#|$)' core/upstream.lock)
[[ "$ref" =~ ^docker\.io/openwebui/open-webui@sha256:[0-9a-f]{64}$ ]] || exit 1
printf 'Approved candidate: %s\nThis downloads an upstream image and builds the local Core image.\n' "$ref"
read -r -p 'Type BUILD to continue: ' answer
[[ "$answer" == BUILD ]] || exit 1
podman pull --platform linux/amd64 "$ref"
[[ "$(podman image inspect --format '{{.Architecture}}' "$ref")" == amd64 ]] || exit 1
podman build --pull=never --network=none --build-arg "BASE_IMAGE=$ref" \
  -t localhost/ai-contained-core:m1 -f core/Containerfile core
id=$(podman image inspect --format '{{.Id}}' localhost/ai-contained-core:m1)
printf 'Built image: %s\n' "$id"
podman run --rm --pull=never --network=none --cap-drop=all --security-opt=no-new-privileges \
  --entrypoint ollama "$id" --version
echo 'Review the reported Ollama version before configuring runtime.'
