#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# First-time M1 test deployment only. Does not start or enable services.
set -euo pipefail
umask 077
[[ $EUID != 0 ]] || { echo 'Run as an unprivileged user.' >&2; exit 1; }
[[ "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 1
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
[[ $# == 1 ]] || { echo 'Usage: core-configure.sh cpu|nvidia' >&2; exit 2; }
case "$1" in
  cpu) gpu='' ;;
  nvidia)
    nvidia-ctk cdi list | grep 'nvidia.com/gpu=' >/dev/null
    gpu='AddDevice=nvidia.com/gpu=all' ;;
  *) exit 2 ;;
esac
id=$(podman image inspect --format '{{.Id}}' localhost/ai-contained-core:m1)
[[ "$id" =~ ^(sha256:)?[0-9a-f]{64}$ ]] || exit 1
qdir="${XDG_CONFIG_HOME:-$HOME/.config}/containers/systemd"
name=ai-contained-m1
for f in "$qdir/$name.container" "$qdir/$name.network"; do
  [[ ! -e "$f" && ! -L "$f" ]] || { echo "Existing unit: $f; aborting." >&2; exit 1; }
done
if podman container exists "$name-core" || podman network exists "$name-net"; then
  echo 'Runtime name collision; aborting.' >&2; exit 1
fi
for volume in models ollama-state ui cache; do
  if podman volume exists "$name-$volume"; then
    echo "Existing volume: $name-$volume; aborting rather than adopting data." >&2; exit 1
  fi
done
for secret in webui-key admin-email admin-password; do
  if podman secret inspect "$name-$secret" >/dev/null 2>&1; then
    echo "Existing secret: $name-$secret; aborting." >&2; exit 1
  fi
done
read -r -p 'Local administrator email: ' email
[[ "$email" == *@* && "$email" != *[[:space:]]* ]] || exit 1
read -r -s -p 'Local administrator password (at least 12 characters): ' password; echo
[[ ${#password} -ge 12 ]] || exit 1
read -r -s -p 'Repeat password: ' confirm; echo
[[ "$password" == "$confirm" ]] || { echo 'Passwords differ.' >&2; exit 1; }
unset confirm
printf 'Will create four new named volumes, three secrets and two user Quadlets. No service starts yet.\n'
read -r -p 'Type CONFIGURE to continue: ' answer
[[ "$answer" == CONFIGURE ]] || exit 1
mkdir -p "$qdir"
for volume in models ollama-state ui cache; do
  podman volume create --label io.ai-contained.milestone=M1 "$name-$volume"
done
python3 -c 'import secrets; print(secrets.token_hex(32), end="")' | podman secret create "$name-webui-key" -
printf %s "$email" | podman secret create "$name-admin-email" -
printf %s "$password" | podman secret create "$name-admin-password" -
unset password email
# noclobber guards against accidental replacement.
set -o noclobber
cat > "$qdir/$name.network" <<EOF
[Network]
NetworkName=$name-net
Driver=bridge
Internal=true
DisableDNS=true
IPv6=false
EOF
cat > "$qdir/$name.container" <<EOF
[Unit]
Description=AI-contained M1 Core (development)
StartLimitIntervalSec=600
StartLimitBurst=3

[Container]
ContainerName=$name-core
Image=$id
Pull=never
Network=$name.network
PublishPort=127.0.0.1:18080:8080
ReadOnly=true
DropCapability=all
NoNewPrivileges=true
RunInit=true
PidsLimit=512
PodmanArgs=--no-hosts --memory=24g --memory-swap=24g
Volume=$name-models:/models:ro
Volume=$name-ollama-state:/root/.ollama:rw
Volume=$name-ui:/app/backend/data:rw
Volume=$name-cache:/cache:rw
Secret=$name-webui-key,type=env,target=WEBUI_SECRET_KEY
Secret=$name-admin-email,type=env,target=WEBUI_ADMIN_EMAIL
Secret=$name-admin-password,type=env,target=WEBUI_ADMIN_PASSWORD
$gpu

[Service]
Restart=on-failure
RestartSec=10
TimeoutStartSec=420
TimeoutStopSec=45
EOF
systemctl --user daemon-reload
systemctl --user cat "$name.service" >/dev/null
printf 'Configured. Review %s/%s.container before starting.\n' "$qdir" "$name"
echo 'Provision models first if desired, then: systemctl --user start ai-contained-m1.service'
