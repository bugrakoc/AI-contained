#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Configure M2 candidate only. No service starts/stops or existing data changes.
set -euo pipefail
# Historical mutation path retired; never use an old checkout on a managed host.
echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
exit 1
umask 077
cd -- "$(dirname -- "$0")/.."
[[ $# == 0 && $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
name=ai-contained-m2
config="${XDG_CONFIG_HOME:-$HOME/.config}"
qdir="$config/containers/systemd"
sdir="$config/systemd/user"
hdir="$config/ai-contained/m2"
# Restrict paths substituted into systemd unit files to uncomplicated absolute paths.
for p in "$config" "${XDG_RUNTIME_DIR:?}"; do
    [[ "$p" =~ ^/[a-zA-Z0-9_./-]+$ ]] || { echo 'Unsupported configuration/runtime path; no changes made.' >&2; exit 1; }
done
exec 9>"$XDG_RUNTIME_DIR/ai-contained-m2-configure.lock"
flock -n 9 || { echo 'Another M2 configuration is running.' >&2; exit 1; }
webui_id=$(podman image inspect --format '{{.Id}}' localhost/ai-contained-webui:m2-candidate)
execution_id=$(podman image inspect --format '{{.Id}}' localhost/ai-contained-execution:m2-candidate)
[[ "${webui_id#sha256:}" == 0e87e578987cb9b6aa7fcf4b1bd352666d303a416c581e909f48c9f489d341e3 ]] || { echo 'WebUI differs from tested image.' >&2; exit 1; }
[[ "${execution_id#sha256:}" == 77505c6ad83a25c1d47a2397d81279890c7a49fb5d3f29c4abed0b11932684de ]] || { echo 'Execution differs from tested image.' >&2; exit 1; }
systemctl --user cat ai-contained-m1-inference.service ai-contained-m1-webui.service ai-contained-m1.target >/dev/null
[[ -f "$qdir/ai-contained-m1.network" && ! -L "$qdir/ai-contained-m1.network" ]] || { echo 'Expected M1 network Quadlet not found.' >&2; exit 1; }
for volume in models ollama-state ui cache; do
    podman volume exists "ai-contained-m1-$volume" || { echo "Missing M1 volume: $volume" >&2; exit 1; }
done
for secret in admin-email admin-password; do
    podman secret inspect "ai-contained-m1-$secret" >/dev/null
done
for file in "$qdir/$name-execution.container" "$qdir/$name-webui.container" \
    "$sdir/$name-ipc.service" "$sdir/$name.target" "$hdir" "$XDG_RUNTIME_DIR/$name-ipc"; do
    [[ ! -e "$file" && ! -L "$file" ]] || { echo "Existing resource: $file" >&2; exit 1; }
done
for container in execution webui; do
    if podman container exists "$name-$container"; then echo 'Container collision.' >&2; exit 1; else [[ $? == 1 ]] || exit 1; fi
done
for volume in workspace ui cache; do
    if podman volume exists "$name-$volume"; then echo 'Volume collision.' >&2; exit 1; else [[ $? == 1 ]] || exit 1; fi
done
for secret in execution-key webui-key; do
    if podman secret inspect "$name-$secret" >/dev/null 2>&1; then echo 'Secret collision.' >&2; exit 1; fi
done
printf '%s\n' 'Plan: reuse M1 inference unit, network, and admin bootstrap credentials.' \
    'Create separate M2 UI, cache and workspace volumes; two new dedicated secrets.' \
    'WebUI: 2 GiB, Execution: 2 GiB, no extra swap. M1 inference limits unchanged.' \
    'M2 WebUI uses the same address/port as M1 and MUST NOT run alongside M1 WebUI.' \
    'No starts, stops, enablement, model copies or host policy changes.'
read -r -p 'Type CONFIGURE to create these resources: ' answer
[[ "$answer" == CONFIGURE ]] || exit 1
trap 'echo "Configuration interrupted or failed. Retained newly created resources for inspection; do not blindly delete or rerun." >&2' ERR
mkdir -p "$qdir" "$sdir" "$(dirname "$hdir")"
mkdir -m 0700 "$hdir"
install -m 0700 scripts/execution-ipc-lifecycle.sh "$hdir/ipc-lifecycle.sh"
for volume in workspace ui cache; do
    podman volume create --label io.ai-contained.milestone=M2 "$name-$volume"
done
for secret in execution-key webui-key; do
    python3 -c 'import secrets; print(secrets.token_hex(32),end="")' | podman secret create "$name-$secret" -
done
set -o noclobber
cat > "$sdir/$name-ipc.service" <<EOF
[Unit]
Description=AI-contained M2 private runtime directory
PartOf=$name.target

[Service]
Type=oneshot
RemainAfterExit=yes
RuntimeDirectory=$name-ipc
RuntimeDirectoryMode=0770
ExecStart=/usr/bin/true
EOF
cat > "$qdir/$name-execution.container" <<EOF
[Unit]
Description=AI-contained M2 isolated Execution
PartOf=$name.target
Requires=$name-ipc.service
After=$name-ipc.service
StartLimitIntervalSec=60
StartLimitBurst=5

[Container]
ContainerName=$name-execution
Image=$execution_id
Pull=never
Label=io.ai-contained.milestone=M2
Network=none
ReadOnly=true
DropCapability=all
NoNewPrivileges=true
RunInit=true
PidsLimit=128
PodmanArgs=--no-hosts --memory=2g --memory-swap=2g
Tmpfs=/home/user:rw,nosuid,nodev,noexec,size=128m,mode=1777
Volume=$name-workspace:/home/user/workspace:Z,U,nocopy
Volume=%t/$name-ipc:/ipc:rw,z
Secret=$name-execution-key,type=env,target=OPEN_TERMINAL_API_KEY
Environment=OPEN_TERMINAL_START_DIR=/home/user/workspace
Environment=OPEN_TERMINAL_FILE_BROWSER_ROOT=/home/user/workspace
Environment=OPEN_TERMINAL_EXECUTE_TIMEOUT=120
Environment=OPEN_TERMINAL_MAX_SESSIONS=4
Environment=OPEN_TERMINAL_ENABLE_BROWSER=false
Environment=OPEN_TERMINAL_ENABLE_DESKTOP=false
Environment=OPEN_TERMINAL_ENABLE_AGENTS=false
Environment=OPEN_TERMINAL_ENABLE_NOTEBOOKS=false
Environment=OPEN_TERMINAL_MULTI_USER=false
Environment=OPEN_TERMINAL_BROWSER_NO_SANDBOX=false
HealthCmd=["python","-c","import httpx; c=httpx.Client(transport=httpx.HTTPTransport(uds='/ipc/terminal.sock'),base_url='http://localhost',timeout=2); assert c.get('/health').status_code==200"]
HealthInterval=30s
HealthTimeout=8s
HealthStartPeriod=60s
HealthRetries=3

[Service]
ExecStartPre=/usr/bin/bash $hdir/ipc-lifecycle.sh prepare %t/$name-ipc
ExecStartPost=/usr/bin/bash $hdir/ipc-lifecycle.sh ready %t/$name-ipc
Restart=on-failure
RestartSec=10
TimeoutStartSec=180
TimeoutStopSec=45
EOF
cat > "$qdir/$name-webui.container" <<EOF
[Unit]
Description=AI-contained M2 guarded Open WebUI
PartOf=$name.target
Requires=$name-ipc.service
Wants=ai-contained-m1-inference.service $name-execution.service
After=ai-contained-m1-inference.service $name-execution.service $name-ipc.service
StartLimitIntervalSec=60
StartLimitBurst=5

[Container]
ContainerName=$name-webui
Image=$webui_id
Pull=never
Label=io.ai-contained.milestone=M2
Network=ai-contained-m1.network
IP=10.203.71.3
PublishPort=127.0.0.1:18080:8080
ReadOnly=true
DropCapability=all
NoNewPrivileges=true
RunInit=true
PidsLimit=128
PodmanArgs=--no-hosts --memory=2g --memory-swap=2g
HealthCmd=["python","-c","import urllib.request; urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:8080/health',timeout=5).close()"]
HealthInterval=30s
HealthTimeout=8s
HealthStartPeriod=300s
HealthRetries=3
Volume=$name-ui:/app/backend/data:rw
Volume=$name-cache:/cache:rw
Volume=%t/$name-ipc:/ipc:ro,z
Secret=$name-webui-key,type=env,target=WEBUI_SECRET_KEY
Secret=ai-contained-m1-admin-email,type=env,target=WEBUI_ADMIN_EMAIL
Secret=ai-contained-m1-admin-password,type=env,target=WEBUI_ADMIN_PASSWORD
Secret=$name-execution-key,type=env,target=OPEN_TERMINAL_API_KEY

[Service]
# Refuse the known conflicting M1 WebUI before attempting to bind its address.
ExecStartPre=/usr/bin/bash -c '! /usr/bin/systemctl --user is-active --quiet ai-contained-m1-webui.service'
Restart=on-failure
RestartSec=10
SuccessExitStatus=143
RestartForceExitStatus=143
TimeoutStartSec=420
TimeoutStopSec=45
EOF
cat > "$sdir/$name.target" <<EOF
[Unit]
Description=AI-contained M2 candidate (reuses M1 inference)
Wants=$name-ipc.service $name-execution.service $name-webui.service ai-contained-m1-inference.service
After=$name-ipc.service $name-execution.service $name-webui.service ai-contained-m1-inference.service
EOF
systemctl --user daemon-reload
systemctl --user cat "$name-ipc.service" "$name-execution.service" "$name-webui.service" "$name.target" >/dev/null
echo 'M2 configured; no service started or stopped. Do not start the M2 target manually yet.'
echo 'Review the generated units and report their contents for the activation/rollback test.'
