#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# First-time M1 test deployment only. Does not start or enable services.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
umask 077
[[ $EUID != 0 ]] || { echo 'Run as an unprivileged user.' >&2; exit 1; }
[[ "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 1
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
[[ $# == 1 ]] || { echo 'Usage: core-configure.sh cpu|nvidia' >&2; exit 2; }
case "$1" in
  cpu) gpu='' ;;
  nvidia)
    nvidia-ctk cdi list | grep 'nvidia.com/gpu=' >/dev/null
    if [[ "$(getsebool container_use_xserver_devices)" != 'container_use_xserver_devices --> on' ]]; then
      echo 'NVIDIA mode requires container_use_xserver_devices=on on the tested Fedora policy.' >&2
      echo 'This is a host-wide device-class permission. Review it and, if approved, run:' >&2
      echo '  sudo setsebool container_use_xserver_devices on' >&2
      echo 'No host policy is changed by this script.' >&2
      exit 1
    fi
    gpu='AddDevice=nvidia.com/gpu=all' ;;
  *) exit 2 ;;
esac
inference_ram_gib=${AI_CONTAINED_INFERENCE_RAM_GIB:-20}
webui_ram_gib=${AI_CONTAINED_WEBUI_RAM_GIB:-4}
for amount in "$inference_ram_gib" "$webui_ram_gib"; do
  [[ "$amount" =~ ^[1-9][0-9]{0,3}$ ]] || { echo 'RAM limits must be positive integer GiB values.' >&2; exit 2; }
done
printf 'RAM limits: inference %s GiB, WebUI %s GiB (no additional swap).\n' "$inference_ram_gib" "$webui_ram_gib"
for component in inference webui; do
  id=$(podman image inspect --format '{{.Id}}' "localhost/ai-contained-$component:m1")
  [[ "$id" =~ ^(sha256:)?[0-9a-f]{64}$ ]] || exit 1
  if [[ $component == inference ]]; then inference_id=$id; else webui_id=$id; fi
done
qdir="${XDG_CONFIG_HOME:-$HOME/.config}/containers/systemd"
name=ai-contained-m1
sdir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
for f in "$qdir/$name.container" "$qdir/$name.network" "$qdir/$name-inference.container" "$qdir/$name-webui.container" "$sdir/$name.target"; do
  [[ ! -e "$f" && ! -L "$f" ]] || { echo "Existing unit: $f; aborting." >&2; exit 1; }
done
if podman container exists "$name-core" || podman container exists "$name-inference" || podman container exists "$name-webui" || podman network exists "$name-net"; then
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
printf 'Will create four new named volumes, three secrets and three user Quadlets and a systemd target. No service starts yet.\n'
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
Subnet=10.203.71.0/29
Gateway=10.203.71.1
EOF
cat > "$qdir/$name-inference.container" <<EOF
[Unit]
Description=AI-contained M1 Ollama and inference filter
PartOf=$name.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Container]
ContainerName=$name-inference
Environment=AI_CONTAINED_INFERENCE_MODE=$1
Image=$inference_id
Pull=never
Network=$name.network
IP=10.203.71.2
ReadOnly=true
DropCapability=all
NoNewPrivileges=true
RunInit=true
PidsLimit=384
PodmanArgs=--no-hosts --memory=${inference_ram_gib}g --memory-swap=${inference_ram_gib}g
HealthCmd=["python","/opt/ai-contained/health.py"]
HealthInterval=30s
HealthTimeout=8s
HealthStartPeriod=120s
HealthRetries=3
Volume=$name-models:/models:ro
Volume=$name-ollama-state:/root/.ollama:rw
$gpu

[Service]
Restart=on-failure
RestartSec=10
TimeoutStartSec=180
TimeoutStopSec=45
EOF
cat > "$qdir/$name-webui.container" <<EOF
[Unit]
Description=AI-contained M1 Open WebUI
PartOf=$name.target
Wants=$name-inference.service
After=$name-inference.service
StartLimitIntervalSec=60
StartLimitBurst=5

[Container]
ContainerName=$name-webui
Image=$webui_id
Pull=never
Network=$name.network
IP=10.203.71.3
PublishPort=127.0.0.1:18080:8080
# Upstream copies bundled static assets at startup; use Podman's writable temporary filesystem.
Environment=STATIC_DIR=/tmp/ai-contained-static
# Avoid spending inference on optional interface tasks. Retrieval query generation is unchanged.
Environment=ENABLE_TITLE_GENERATION=false
Environment=ENABLE_TAGS_GENERATION=false
Environment=ENABLE_FOLLOW_UP_GENERATION=false
Environment=ENABLE_AUTOCOMPLETE_GENERATION=false
ReadOnly=true
DropCapability=all
NoNewPrivileges=true
RunInit=true
PidsLimit=128
PodmanArgs=--no-hosts --memory=${webui_ram_gib}g --memory-swap=${webui_ram_gib}g
HealthCmd=["python","-c","import urllib.request; urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:8080/health', timeout=5).close()"]
HealthInterval=30s
HealthTimeout=8s
HealthStartPeriod=300s
HealthRetries=3
Volume=$name-ui:/app/backend/data:rw
Volume=$name-cache:/cache:rw
Secret=$name-webui-key,type=env,target=WEBUI_SECRET_KEY
Secret=$name-admin-email,type=env,target=WEBUI_ADMIN_EMAIL
Secret=$name-admin-password,type=env,target=WEBUI_ADMIN_PASSWORD

[Service]
Restart=on-failure
RestartSec=10
SuccessExitStatus=143
RestartForceExitStatus=143
TimeoutStartSec=420
TimeoutStopSec=45
EOF
# Native targets belong in the user systemd directory, not the Quadlet directory.
sdir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$sdir"
cat > "$sdir/$name.target" <<EOF
[Unit]
Description=AI-contained M1 Core
# Wants starts both services without propagating their individual restarts back to the target.
Wants=$name-inference.service $name-webui.service
After=$name-inference.service $name-webui.service
EOF
systemctl --user daemon-reload
systemctl --user cat "$name-inference.service" "$name-webui.service" "$name.target" >/dev/null
echo "Configured. Review both Quadlets and the target. Start with: bash scripts/core-manage.sh start"
