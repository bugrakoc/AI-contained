#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Build-time dependency resolution only; no package installation or image build.
set -euo pipefail
umask 077
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
image='ghcr.io/open-webui/open-terminal@sha256:ca62c2b612c1c9a9ff269fc53502352c779a3e05d4e185350232be04fa76ec29'
podman image exists "$image"
echo 'Resolve Debian and Python dependencies in a disposable build-planning container.'
echo 'This requires internet access for package indexes and possibly Python wheels.'
echo 'No package installation, image build, persistent mounts, or Core changes.'
read -r -p 'Type PLAN to authorize network access for this plan: ' answer
[[ "$answer" == PLAN ]] || exit 1
report=$(mktemp "${TMPDIR:-/tmp}/ai-contained-m2-plan.XXXXXXXX")
echo "Plan report: $report"
podman run --rm -i --pull=never --user 0:0 --network=pasta \
    --security-opt=no-new-privileges --http-proxy=false \
    --memory=2g --memory-swap=2g --pids-limit=128 \
    --entrypoint /bin/bash "$image" -s <<'BASH' | tee "$report"
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
echo '=== Debian sources ==='
cat /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null || true
apt-get update
base=(file poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-tur ffmpeg pandoc fonts-dejavu-core)
plan_apt() {
    local label=$1
    shift
    echo "=== APT PLAN: $label ==="
    apt-get -s --no-install-recommends install "$@" > /tmp/apt-plan.txt
    cat /tmp/apt-plan.txt
    if grep -q '^Remv ' /tmp/apt-plan.txt; then
        echo 'Unexpected removal in package plan; stopping.' >&2
        exit 1
    fi
    apt-get --yes --download-only --print-uris --no-install-recommends install "$@" > /tmp/apt-uris.txt
    python - <<'PY'
import shlex
from pathlib import Path
rows = [shlex.split(line) for line in Path("/tmp/apt-uris.txt").read_text().splitlines() if line.startswith("'")]
print("APT archives:", len(rows))
print("APT archive bytes:", sum(int(row[2]) for row in rows))
print("APT new or updated packages:", sum(line.startswith("Inst ") for line in Path("/tmp/apt-plan.txt").read_text().splitlines()))
PY
}
plan_apt baseline "${base[@]}"
plan_apt with-libreoffice "${base[@]}" libreoffice-nogui
echo '=== PYTHON PLAN ==='
python -m pip --isolated --disable-pip-version-check --no-cache-dir install \
    --dry-run --only-binary=:all: --no-input --index-url https://pypi.org/simple \
    --report /tmp/pip-plan.json numpy pandas scipy matplotlib
python - <<'PY'
import json
from pathlib import Path
plan = json.loads(Path("/tmp/pip-plan.json").read_text())
print("=== PYTHON RESOLVED WHEELS ===")
for item in plan["install"]:
    metadata = item["metadata"]
    download = item["download_info"]
    digest = download.get("archive_info", {}).get("hashes", {}).get("sha256")
    if not digest or not download["url"].split("?")[0].endswith(".whl"):
        raise SystemExit("Missing wheel hash or unexpected artifact type")
    print(f'{metadata["name"]}=={metadata["version"]} --hash=sha256:{digest}')
print("Python new or updated packages:", len(plan["install"]))
PY
echo '=== PLAN COMPLETE (NO INSTALLATION) ==='
BASH
echo "Saved complete plan: $report"
echo 'No changes made to the base image or runtime deployment.'
