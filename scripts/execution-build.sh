#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
umask 077
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
base='ghcr.io/open-webui/open-terminal@sha256:ca62c2b612c1c9a9ff269fc53502352c779a3e05d4e185350232be04fa76ec29'
tag=localhost/ai-contained-execution:m2-candidate
podman image exists "$base"
if podman image exists "$tag"; then
    echo "Candidate image already exists: $tag; refusing to overwrite." >&2
    exit 1
fi
echo 'Candidate full profile: 329 exact Debian package versions (including LibreOffice), 12 hash-pinned Python wheels.'
echo 'Acquisition uses a disposable network-enabled rootless container; installation builds offline.'
echo 'No Core changes, runtime deployment, or host package installation.'
read -r -p 'Type BUILD to authorize these downloads and the offline candidate build: ' answer
[[ $answer == BUILD ]] || exit 1
work=$(mktemp -d "${TMPDIR:-/tmp}/ai-contained-m2-build.XXXXXXXX")
log=$(mktemp "${TMPDIR:-/tmp}/ai-contained-m2-build-log.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/bundle/debs" "$work/bundle/wheels" "$work/context"
chmod 755 "$work/bundle" "$work/bundle/debs" "$work/bundle/wheels"
cp -- "$root/execution/apt.lock" "$root/execution/requirements.lock" "$root/execution/acquire.sh" "$work/bundle/"
chmod 644 "$work/bundle/"{apt.lock,requirements.lock,acquire.sh}
cp -- "$root/execution/Containerfile" "$root/execution/install.sh" "$work/context/"
echo "Full build log: $log"
echo 'Acquiring and validating locked packages...'
if ! podman run --rm --pull=never --user 0:0 --network=pasta \
    --security-opt=no-new-privileges --http-proxy=false \
    --memory=2g --memory-swap=2g --pids-limit=128 \
    -v "$work/bundle:/bundle:rw,Z" --entrypoint /bin/bash "$base" \
    /bundle/acquire.sh >>"$log" 2>&1; then
    tail -n 35 "$log" >&2
    echo "Acquisition failed; see $log. No build started." >&2; exit 1
fi
echo 'Acquisition passed. Building with network disabled...'
if ! podman build --pull=never --network=none --no-cache --http-proxy=false \
    --volume "$work/bundle:/bundle:ro,Z" \
    --tag "$tag" --file "$work/context/Containerfile" "$work/context" >>"$log" 2>&1; then
    tail -n 35 "$log" >&2
    echo "Build failed; see $log." >&2; exit 1
fi
podman image inspect --format 'Image ID={{.Id}} Size={{.Size}} User={{.Config.User}}' "$tag"
echo "Candidate built: $tag"
echo "Full build log: $log"
echo 'No persistent deployment changed. Offline runtime smoke testing is still required.'
