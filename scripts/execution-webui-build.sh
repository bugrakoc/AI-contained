#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Build only the M2 WebUI candidate from the existing local M1 image.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
cd -- "$(dirname -- "$0")/.."
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
base=localhost/ai-contained-webui:m1
candidate=localhost/ai-contained-webui:m2-candidate
base_id=$(podman image inspect --format '{{.Id}}' "$base")
[[ "$base_id" =~ ^(sha256:)?[0-9a-f]{64}$ ]] || exit 1
[[ "$(podman image inspect --format '{{.Architecture}}' "$base")" == amd64 ]] || exit 1
if podman image exists "$candidate"; then
    echo "Candidate already exists; refusing to overwrite: $candidate" >&2
    exit 1
fi
printf 'Local M1 WebUI parent: %s\nCandidate: %s\nNo downloads, package installs, or changes to running services or volumes.\n' "$base_id" "$candidate"
read -r -p 'Type BUILD to create the M2 WebUI candidate: ' answer
[[ "$answer" == BUILD ]] || exit 1
podman build --pull=never --network=none --http-proxy=false --no-cache \
    --build-arg "BASE_IMAGE=$base" --label "io.ai-contained.m1-parent=$base_id" \
    -t "$candidate" -f core/Containerfile.webui-m2 core
[[ "$(podman image inspect --format '{{.Id}}' "$base")" == "$base_id" ]] || { echo 'M1 tag changed during build; do not deploy candidate.' >&2; exit 1; }
podman image inspect --format 'M2 WebUI image: {{.Id}} ({{.Size}} bytes)' "$candidate"
echo 'Candidate built. Test using bash scripts/execution-webui-smoke.sh --packaged'
