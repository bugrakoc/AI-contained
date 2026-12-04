#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Native M3.6 clean-host acceptance helper. Only for the dedicated test VM.
# No automatic approvals, sudo, host changes, model downloads or global cleanup.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 1 && -t 0 && -t 1 && -t 2 ]] || {
    echo "Usage (interactive test VM only): $0 host|install|lifecycle|packages" >&2
    exit 2
}
[[ $EUID != 0 && -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ "$(getenforce)" == Enforcing && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
root="${XDG_DATA_HOME:-$HOME/.local/share}/ai-contained"
config="${XDG_CONFIG_HOME:-$HOME/.config}"
[[ ! -e "$root/backups/migration-transactions" && ! -L "$root/backups/migration-transactions" ]] || {
    echo "Migrated host refused; use a separate clean test VM." >&2
    exit 1
}
section() { printf '\n=== %s ===\n' "$*" >&2; }
artifact_ids() {
    # Exactly one recorded local build per component for the initial install.
    # No guess, no tag resolution and no automatic selection among versions.
    ./ai-contained artifacts | python3 -I -c '
import json,sys
rows=json.load(sys.stdin)["artifacts"]
for component in ("inference","webui","execution"):
    matches=[row["image_id"] for row in rows if row["component"]==component]
    if len(matches)!=1:
        raise SystemExit("Expected exactly one local artifact for "+component)
    print(matches[0])
'
}
marker() {
    # Only a newly named synthetic file in the test VM workspace.
    podman exec ai-contained-execution python -I -B -c '
import sys
from pathlib import Path
p=Path("/home/user/workspace")/sys.argv[1]
action=sys.argv[2]
if action=="create":
    with p.open("x") as f:
        f.write("before-backup\n")
elif action=="change":
    assert p.read_text()=="before-backup\n"
    p.write_text("after-backup\n")
elif action in ("before-backup","after-backup"):
    assert p.read_text()==action+"\n"
    print("PASS workspace fixture:",action)
else:
    raise SystemExit("Invalid fixture action")
' "$1" "$2"
}
case "$1" in
host)
    section "Host readiness (read-only apart from Podman store initialization)"
    cat /etc/fedora-release
    uname -r
    git rev-parse HEAD
    python3 --version
    podman --version
    systemctl --version | head -n 1
    getenforce
    podman info --format 'rootless={{.Host.Security.Rootless}} driver={{.Store.GraphDriverName}}'
    printf 'cgroup filesystem: '
    stat -fc %T /sys/fs/cgroup
    test -x /usr/lib/systemd/system-generators/podman-system-generator
    systemctl --user show-environment >/dev/null
    test -n "${XDG_RUNTIME_DIR:-}"
    [[ -d "$config" ]]
    df -h "$HOME"
    free -h
    [[ ! -e "$root/installation.json" && ! -L "$root/installation.json" ]]
    section "Regression suite"
    python3 -B -m unittest discover -s tests -q
    section "Pinned base acquisition preview"
    ./ai-contained pull-bases
    ;;
install)
    [[ ! -e "$root/installation.json" && ! -L "$root/installation.json" ]]
    section "Select the three local recorded builds"
    ids="$(artifact_ids)"
    mapfile -t selected <<< "$ids"
    [[ ${#selected[@]} == 3 ]]
    args=(--mode cpu --inference-image "${selected[0]}"
          --webui-image "${selected[1]}" --execution-image "${selected[2]}")
    ./ai-contained install "${args[@]}"
    section "Explicit fresh installation"
    ./ai-contained install "${args[@]}" --apply
    ./ai-contained status
    ./ai-contained start --apply
    ./ai-contained status
    ;;
lifecycle)
    [[ -f "$root/installation.json" ]]
    section "Repair and verified backup"
    ./ai-contained repair --apply
    fixture=".m36-validation-$(python3 -I -c 'import secrets; print(secrets.token_hex(8))').txt"
    marker "$fixture" create
    printf 'Synthetic workspace fixture: %s\n' "$fixture"
    ./ai-contained backup --apply
    read -r -p "Enter the portable-backup name reported above: " backup
    [[ "$backup" =~ ^portable-backup-[a-z0-9_]{8}$ ]]
    ./ai-contained start --apply
    marker "$fixture" change
    section "Restore a fresh copy and switch between preserved versions"
    ./ai-contained restore "$backup" --apply
    read -r -p "Enter the reported restore_token: " token
    [[ "$token" =~ ^[0-9a-f]{24}$ ]]
    ./ai-contained select-restore "$token" --apply
    marker "$fixture" before-backup
    ./ai-contained select-restore original --apply
    marker "$fixture" after-backup
    section "Uninstall and reinstall without data deletion"
    ./ai-contained uninstall --apply
    ./ai-contained status
    ./ai-contained reinstall --apply
    ./ai-contained start --apply
    marker "$fixture" after-backup
    ./ai-contained stop --apply
    ./ai-contained start --apply
    marker "$fixture" after-backup
    ./ai-contained status
    echo "PASS portable lifecycle and exact workspace data preservation"
    ;;
packages)
    [[ -f "$root/installation.json" ]]
    # Exact previously reviewed, small fixtures; no request from model output.
    directory="$(mktemp -d -t ai-contained-m36-packages-XXXXXXXX)"
    chmod 700 "$directory"
    echo "Reviewed fixtures: $directory"
    python3 -I - "$directory" <<'PY'
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
for ecosystem,name,version,digest in (
    ("python","humanize","4.17.0","02d0899527760efe18011944f882df4970943b4cdff7b5a0ba7fed43a576ef98"),
    ("apt","tree","2.2.1-1","123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5"),
):
    row={"name":name,"version":version}
    value={"schema":1,"request":{"schema":1,"ecosystem":ecosystem,"packages":[row]},
           "lock":[dict(row,sha256=digest)]}
    with (root/(name+".json")).open("x") as f:
        json.dump(value,f,sort_keys=True)
PY
    for package in humanize tree; do
        section "Fresh $package acquisition and offline build"
        plan="$(./ai-contained packages plan "$directory/$package.json")"
        printf '%s\n' "$plan"
        slot="$(python3 -I -c 'import json,sys; print(json.load(sys.stdin)["plan_sha256"])' <<< "$plan")"
        [[ "$slot" =~ ^[0-9a-f]{64}$ ]]
        ./ai-contained packages acquire "$directory/$package.json"
        ./ai-contained packages build "$directory/$package.json"
        candidates="$(./ai-contained candidates)"
        printf '%s\n' "$candidates"
        # Select only the exact reviewed acquisition plan and expected ecosystem.
        # The subsequent ACTIVATE approval remains mandatory.
        python3 -I -c '
import json,sys
report=json.load(sys.stdin)
slot,package=sys.argv[1:]
ecosystem={"humanize":"python","tree":"apt"}[package]
rows=[r for r in report["candidates"] if r["slot"]==slot
      and r["ecosystem"]==ecosystem
      and r["image_review"]=="local-identity-and-config-verified"]
if report["blockers"] or len(rows)!=1:
    raise SystemExit("Expected exact reviewed "+package+" candidate; refusing activation")
print("Selected exact "+package+" candidate:",slot)
' "$slot" "$package" <<< "$candidates"
        ./ai-contained activate "$slot" --apply
        if [[ "$package" == humanize ]]; then
            [[ "$(podman exec ai-contained-execution /opt/ai-contained/packages-v1/bin/python -I -c 'import humanize; print(humanize.intcomma(12345))')" == "12,345" ]]
        else
            podman exec ai-contained-execution /usr/bin/tree --version
            [[ "$(podman exec ai-contained-execution dpkg-query -W -f='${Version}' tree)" == 2.2.1-1 ]]
        fi
        echo "PASS $package runtime functionality"
        ./ai-contained rollback-image --apply
    done
    ./ai-contained cache status
    ./ai-contained status
    ;;
*) echo "Unknown validation stage" >&2; exit 2 ;;
esac
