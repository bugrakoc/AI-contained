#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# M1 scoped lifecycle helper; never installs, deletes volumes, or changes host policy.
set -euo pipefail
if [[ ${1:-} != status ]]; then
    echo 'Legacy mutation retired on this branch. Use ./ai-contained status and the reviewed lifecycle interface.' >&2
    exit 1
fi
[[ $EUID != 0 ]] || { echo 'Run as an unprivileged user.' >&2; exit 1; }
[[ "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || exit 1
name=ai-contained-m1
target="$name.target"
services=("$name-webui.service" "$name-inference.service")
components=(inference webui)
usage() { echo 'Usage: bash scripts/core-manage.sh start|stop|status|restart [inference|webui]' >&2; exit 2; }
health() {
  systemctl --user is-active --quiet "$name-$1.service" &&
    [[ "$(podman container inspect --format '{{.State.Running}} {{.State.Health.Status}}' "$name-$1" 2>/dev/null)" == 'true healthy' ]]
}
status() {
  local component state probe failed=0
  state=$(systemctl --user show "$target" -p ActiveState --value)
  printf '%s: %s\n' "$target" "$state"
  [[ "$state" == active ]] || failed=1
  for component in "${components[@]}"; do
    state=$(systemctl --user show "$name-$component.service" -p ActiveState --value)
    probe=$(podman container inspect --format '{{.State.Status}} {{.State.Health.Status}}' "$name-$component" 2>/dev/null) || probe='absent or unavailable'
    printf '%s: %s; %s\n' "$component" "$state" "$probe"
    health "$component" || failed=1
  done
  return "$failed"
}
ready() {
  local deadline=$((SECONDS + 420))
  while (( SECONDS < deadline )); do
    if systemctl --user is-active --quiet "$target" && health inference && health webui; then
      status
      return
    fi
    sleep 2
  done
  echo 'Readiness timed out. No automatic reset, rebuild, or rollback.' >&2
  status || true
  return 1
}
start() {
  [[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; return 1; }
  systemctl --user start "$target" "${services[@]}"
  ready
}
stop() {
  local unit state component rc
  systemctl --user stop "$target" "${services[@]}"
  for unit in "$target" "${services[@]}"; do
    state=$(systemctl --user show "$unit" -p ActiveState --value)
    [[ "$state" == inactive ]] || { echo "$unit: $state, expected inactive" >&2; return 1; }
  done
  for component in "${components[@]}"; do
    if podman container exists "$name-$component"; then
      echo "$name-$component still exists; inspect before restarting." >&2
      return 1
    else
      rc=$?
      [[ $rc == 1 ]] || { echo 'Unable to verify container removal.' >&2; return 1; }
    fi
  done
  echo 'Core stopped; persistent volumes and secrets retained.'
}
[[ $# -ge 1 && $# -le 2 ]] || usage
case "$1" in
  start|stop|status) [[ $# == 1 ]] || usage; "$1" ;;
  restart)
    if [[ $# == 1 ]]; then
      stop
      start
    else
      [[ "$2" == inference || "$2" == webui ]] || usage
      [[ "$(getenforce)" == Enforcing ]] || exit 1
      systemctl --user is-active --quiet "$target" || { echo 'Start the Core first.' >&2; exit 1; }
      systemctl --user restart "$name-$2.service"
      ready
    fi ;;
  *) usage ;;
esac
