#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Runs only inside the network-disabled image build with a read-only bundle.
set -eu
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
cd /bundle/debs
sha256sum -c ../archives.sha256
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
printf '%s\n' 'libssl-dev=3.5.10-1~deb13u1' \
    'libssl3t64=3.5.10-1~deb13u1' \
    'openssl=3.5.10-1~deb13u1' \
    'openssl-provider-legacy=3.5.10-1~deb13u1' | sort > "$tmp/expected"
printf '%s\n' 'libssl-dev=3.5.9-1~deb13u1' \
    'libssl3t64=3.5.9-1~deb13u1' \
    'openssl=3.5.9-1~deb13u1' \
    'openssl-provider-legacy=3.5.9-1~deb13u1' | sort > "$tmp/old"
for archive in ./*.deb; do
    test "$(dpkg-deb -f "$archive" Architecture)" = amd64
    printf '%s=%s\n' "$(dpkg-deb -f "$archive" Package)" "$(dpkg-deb -f "$archive" Version)"
done | sort > "$tmp/downloaded"
diff -u "$tmp/expected" "$tmp/downloaded"
inventory() {
    dpkg-query -W -f='${db:Status-Status}\t${Package}=${Version}\n' |
        awk '$1 == "installed" {print $2}' | sort
}
inventory > "$tmp/before"
mkdir -p "$tmp/lists/partial"
local_apt() {
    apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- \
        -o "Dir::State::lists=$tmp/lists" --no-install-recommends --no-remove "$@"
}
local_apt -s install /bundle/debs/*.deb > "$tmp/plan"
if grep -q '^Remv ' "$tmp/plan"; then exit 1; fi
sed -nE 's/^Inst ([^ ]+) (\[[^]]+\] )?\(([^ ]+) .*/\1=\3/p' "$tmp/plan" | sort > "$tmp/resolved"
diff -u "$tmp/expected" "$tmp/resolved"
local_apt -y install /bundle/debs/*.deb
inventory > "$tmp/after"
comm -13 "$tmp/before" "$tmp/after" > "$tmp/additions"
comm -23 "$tmp/before" "$tmp/after" > "$tmp/removals"
diff -u "$tmp/expected" "$tmp/additions"
diff -u "$tmp/old" "$tmp/removals"
mkdir -p /opt/ai-contained/build
cp ../archives.sha256 /opt/ai-contained/build/webui-security.sha256
cp "$tmp/after" /opt/ai-contained/build/webui-debian-installed.txt
apt-get clean
echo 'PASS exact four-package offline security replacement'
