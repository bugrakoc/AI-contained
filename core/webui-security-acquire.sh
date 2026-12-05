#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Dedicated disposable acquisition container, never the running stack.
set -eu
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
cd /bundle
apt-get -o APT::Update::Error-Mode=any \
    -o Acquire::AllowInsecureRepositories=false \
    -o Acquire::Check-Valid-Until=true update
cd debs
chmod 1777 .
trap 'chmod 755 .' EXIT
apt-get -o APT::Get::AllowUnauthenticated=false download \
    'libssl-dev=3.5.10-1~deb13u1' \
    'libssl3t64=3.5.10-1~deb13u1' \
    'openssl=3.5.10-1~deb13u1' \
    'openssl-provider-legacy=3.5.10-1~deb13u1'
sha256sum -c ../archives.sha256
echo 'PASS exact signed-metadata acquisition and archive hashes'
