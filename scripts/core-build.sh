#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Explicit operator provisioning step: downloads exactly the approved pinned base.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
cd -- "$(dirname -- "$0")/.."
[[ $EUID != 0 ]] || { echo 'Run as an unprivileged user.' >&2; exit 1; }
[[ "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 1
[[ "$(uname -m)" == x86_64 ]] || { echo 'M1 supports x86-64 only.' >&2; exit 1; }
mapfile -t refs < <(grep -vE '^(#|$)' core/upstream.lock)
[[ ${#refs[@]} == 2 ]] || exit 1
for ref in "${refs[@]}"; do
  [[ "$ref" =~ ^docker\.io/openwebui/open-webui@sha256:[0-9a-f]{64}$ ]] || exit 1
done
# Fail closed before downloads if local proxy tests fail.
python3 -m unittest discover -s tests -v
printf 'Approved candidate bases:\n'
printf '  %s\n' "${refs[@]}"
read -r -p 'Type BUILD to download and build both images: ' answer
[[ "$answer" == BUILD ]] || exit 1
for i in 0 1; do
  ref="${refs[i]}"
  podman pull --platform linux/amd64 "$ref"
  [[ "$(podman image inspect --format '{{.Architecture}}' "$ref")" == amd64 ]] || exit 1
  if [[ $i == 0 ]]; then component=inference; else component=webui; fi
  podman build --pull=never --network=none --build-arg "BASE_IMAGE=$ref" \
    -t "localhost/ai-contained-$component:m1" -f "core/Containerfile.$component" core
done
id=$(podman image inspect --format '{{.Id}}' localhost/ai-contained-inference:m1)
podman run --rm --pull=never --network=none --cap-drop=all --security-opt=no-new-privileges \
  --entrypoint ollama "$id" --version
echo 'Review reported Ollama version and both image IDs before configuring runtime.'
