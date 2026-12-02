#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copy an existing Ollama named volume's models into an empty M1 volume.
# Source is mounted read-only. Does not stop or modify the existing deployment.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
[[ $EUID != 0 && $# == 1 ]] || { echo 'Usage: core-import-existing.sh EXISTING_OLLAMA_VOLUME' >&2; exit 2; }
source_volume="$1"
target=ai-contained-m1-models
[[ "$source_volume" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ && "$source_volume" != "$target" ]] || exit 1
podman volume exists "$source_volume"
podman volume exists "$target"
[[ "$(podman volume inspect --format '{{index .Labels "io.ai-contained.milestone"}}' "$target")" == M1 ]] || exit 1
if podman container exists ai-contained-m1-core || podman container exists ai-contained-m1-inference; then
  echo 'Stop M1 Core and ensure its container has been removed before import.' >&2; exit 1
fi
id=$(podman image inspect --format '{{.Id}}' localhost/ai-contained-inference:m1)
printf 'Copy %s/models to %s. Ensure the source model store is quiescent and disk space is available.\n' "$source_volume" "$target"
read -r -p 'Type COPY to continue: ' answer
[[ "$answer" == COPY ]] || exit 1
podman run --rm --pull=never --network=none --read-only --cap-drop=all --security-opt=no-new-privileges \
  -v "$source_volume:/source:ro" -v "$target:/dest:rw" \
  --entrypoint /bin/sh "$id" -ec '
    test -d /source/models/manifests && test -d /source/models/blobs
    test -z "$(ls -A /dest)" || { echo "Target not empty; aborting." >&2; exit 1; }
    cp -a --no-preserve=context,xattr /source/models/. /dest/
  '
bash "$(dirname "$0")/core-verify-import.sh" "$source_volume"
echo 'Copy and verification complete. Verify model list and inference.'
