#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Runs in a disposable network-enabled acquisition container only.
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
cd /bundle
apt-get -o APT::Update::Error-Mode=any update
apt list --upgradable
# Only these reviewed upgrades may replace packages already on the pinned base.
mapfile -t security < <(grep -E '^(libssl3t64|openssl|openssl-provider-legacy|libzstd1|login\.defs|passwd)=' apt.lock)
test "${#security[@]}" -eq 6
apt-get -s --no-install-recommends install file poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-tur ffmpeg pandoc fonts-dejavu-core libreoffice-nogui "${security[@]}" > /tmp/plan
if grep -q '^Remv ' /tmp/plan; then
    echo 'Unexpected package removal' >&2; exit 1
fi
sed -nE 's/^Inst ([^ ]+) (\[[^]]+\] )?\(([^ ]+) .*/\1=\3/p' /tmp/plan | sort > /tmp/resolved
diff -u apt.lock /tmp/resolved
echo 'PASS Debian plan matches reviewed lock'
mapfile -t packages < apt.lock
# Allow the _apt sandbox user to create archives only in the disposable
# download directory; restore its previous permissions after acquisition.
(
    cd debs
    chmod 1777 .
    trap 'chmod 755 .' EXIT
    apt-get download "${packages[@]}"
)
for archive in debs/*.deb; do
    printf '%s=%s\n' "$(dpkg-deb -f "$archive" Package)" "$(dpkg-deb -f "$archive" Version)"
done | sort > /tmp/downloaded
diff -u apt.lock /tmp/downloaded
echo 'PASS Debian archive inventory'
python -m pip --isolated --disable-pip-version-check --no-cache-dir download \
    --require-hashes --only-binary=:all: --no-deps --no-input \
    --index-url https://pypi.org/simple --dest wheels -r requirements.lock
test "$(find wheels -maxdepth 1 -name '*.whl' -type f | wc -l)" -eq 12
sha256sum debs/*.deb wheels/*.whl > archives.sha256
echo 'PASS acquisition completed'
