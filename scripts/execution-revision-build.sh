#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Offline revised image build. No changes to running services or volumes.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
cd -- "$(dirname -- "$0")/.."
[[ $# == 0 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
umask 077
image_id() { podman image inspect --format '{{.Id}}' "$1" | sed 's/^sha256://'; }
inference=localhost/ai-contained-inference:m1
webui=localhost/ai-contained-webui:m1
iid=$(image_id "$inference")
wid=$(image_id "$webui")
[[ "$iid" =~ ^[0-9a-f]{64}$ && "$wid" == f0cc94c1dd6ccb48f2f1f72d55d31380f4a9cdd722851900a9fa5a6e51fc1cfe ]]
[[ "$(podman inspect --format '{{.Image}}' ai-contained-m1-inference | sed 's/^sha256://')" == "$iid" ]]
[[ "$(podman inspect --format '{{.Image}}' ai-contained-m2-webui | sed 's/^sha256://')" == 0e87e578987cb9b6aa7fcf4b1bd352666d303a416c581e909f48c9f489d341e3 ]]
for component in inference webui; do
    base="localhost/ai-contained-$component:m1"
    candidate="localhost/ai-contained-$component:m2-r2-candidate"
    [[ "$(podman image inspect --format '{{.Architecture}}' "$base")" == amd64 ]]
    if podman image exists "$candidate"; then
        echo "Candidate already exists; refusing overwrite: $candidate" >&2
        exit 1
    fi
done
python3 -m unittest discover -s tests -v
printf 'Local parent IDs:\n  Inference %s\n  WebUI %s\n' "$iid" "$wid"
echo 'Build two separate r2 candidate images offline; keep existing tags, containers, and volumes.'
read -r -p 'Type BUILD to proceed: ' answer
[[ "$answer" == BUILD ]] || exit 1
for component in inference webui; do
    base="localhost/ai-contained-$component:m1"
    candidate="localhost/ai-contained-$component:m2-r2-candidate"
    parent=$(image_id "$base")
    [[ "$parent" == "$(if [[ $component == inference ]]; then echo "$iid"; else echo "$wid"; fi)" ]]
    podman build --pull=never --network=none --http-proxy=false --no-cache \
        --build-arg "BASE_IMAGE=$base" --label "io.ai-contained.m1-parent=$parent" \
        --label io.ai-contained.revision=M2-r2 \
        -t "$candidate" -f "core/Containerfile.$component-m2" core
    [[ "$(image_id "$base")" == "$parent" ]]
    podman image inspect --format 'Revised image: {{.Id}} ({{.Size}} bytes)' "$candidate"
done
echo 'Build complete. No live deployment changes.'
echo 'Next: bash scripts/execution-revision-gpu-smoke.sh'
echo 'Then: bash scripts/execution-webui-smoke.sh --revised'
