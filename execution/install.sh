#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
cd /bundle
sha256sum -c archives.sha256
for archive in debs/*.deb; do
    printf '%s=%s\n' "$(dpkg-deb -f "$archive" Package)" "$(dpkg-deb -f "$archive" Version)"
done | sort > /tmp/downloaded
diff -u apt.lock /tmp/downloaded
inventory() {
    dpkg-query -W -f='${db:Status-Status}\t${Package}=${Version}\n' |
        awk '$1 == "installed" {print $2}' | sort
}
inventory > /tmp/before
created_policy=false
if [[ ! -e /usr/sbin/policy-rc.d ]]; then
    printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
    chmod 755 /usr/sbin/policy-rc.d
    created_policy=true
fi
# --no-download can leave local archive filenames unresolved in APT.
# Disable all repository sources and use an empty index directory instead.
# The outer build also runs with --network=none.
mkdir -p /tmp/ai-contained-apt-lists/partial
local_apt=(
    apt-get
    -o Dir::Etc::sourcelist=/dev/null
    -o Dir::Etc::sourceparts=-
    -o Dir::State::lists=/tmp/ai-contained-apt-lists
    --no-install-recommends --no-remove
)
"${local_apt[@]}" -s install /bundle/debs/*.deb > /tmp/local-plan
if grep -q '^Remv ' /tmp/local-plan; then
    echo 'Unexpected removal in offline plan' >&2; exit 1
fi
sed -nE 's/^Inst ([^ ]+) (\[[^]]+\] )?\(([^ ]+) .*/\1=\3/p' /tmp/local-plan | sort > /tmp/local-resolved
diff -u apt.lock /tmp/local-resolved
echo 'PASS offline APT plan matches reviewed lock'
"${local_apt[@]}" -y install /bundle/debs/*.deb
if [[ $created_policy == true ]]; then rm /usr/sbin/policy-rc.d; fi
inventory > /tmp/after
comm -13 /tmp/before /tmp/after > /tmp/additions
comm -23 /tmp/before /tmp/after > /tmp/removals
diff -u apt.lock /tmp/additions
# Version replacement is permitted only for these exact six installed
# base package versions; every other removal or upgrade is rejected.
cat > /tmp/security-before <<'EOF'
libssl3t64=3.5.9-1~deb13u1
libzstd1=1.5.7+dfsg-1
login.defs=1:4.17.4-2
openssl-provider-legacy=3.5.9-1~deb13u1
openssl=3.5.9-1~deb13u1
passwd=1:4.17.4-2
EOF
sort -o /tmp/security-before /tmp/security-before
diff -u /tmp/security-before /tmp/removals
python -m pip --isolated --disable-pip-version-check --no-cache-dir install \
    --no-index --find-links=/bundle/wheels --require-hashes --only-binary=:all: \
    --no-deps --no-input -r requirements.lock
python -m pip check
python - <<'PY'
from importlib.metadata import version
from pathlib import Path
assert version("open-terminal") == "0.18.8"
for line in Path("requirements.lock").read_text().splitlines():
    name, expected = line.split()[0].split("==")
    assert version(name) == expected, (name, version(name), expected)
PY
mkdir -p /opt/ai-contained/build
cp apt.lock requirements.lock archives.sha256 /opt/ai-contained/build/
cp /tmp/after /opt/ai-contained/build/debian-installed.txt
python -m pip list --format=freeze > /opt/ai-contained/build/python-installed.txt
apt-get clean
rm -rf /var/lib/apt/lists/* /tmp/before /tmp/after /tmp/additions /tmp/removals /tmp/downloaded /tmp/local-plan /tmp/local-resolved /tmp/security-before /tmp/ai-contained-apt-lists
echo 'PASS installed dependency inventory'
