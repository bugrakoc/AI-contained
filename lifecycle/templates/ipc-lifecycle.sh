#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Called by the Execution user unit, not by the agent.
set -euo pipefail
[[ $# == 2 && $EUID != 0 ]] || exit 2
action=$1
ipc=$2
name=ai-contained-execution
[[ "$ipc" == "${XDG_RUNTIME_DIR:?}/ai-contained-ipc" && -d "$ipc" && ! -L "$ipc" ]] || exit 1
[[ "$(stat -c '%u %a' -- "$ipc")" == "$EUID 770" ]] || { echo 'Unexpected IPC directory owner/mode' >&2; exit 1; }
socket="$ipc/terminal.sock"
case "$action" in
    prepare)
        # systemd serializes starts of this service. Refuse any existing
        # container rather than remove it. The IPC service owns this directory.
        if podman --remote=false container exists "$name"; then
            echo 'Execution container already exists; refusing socket recovery.' >&2
            exit 1
        else
            [[ $? == 1 ]] || exit 1
        fi
        [[ ! -L "$socket" ]] || exit 1
        if [[ -e "$socket" ]]; then
            [[ -S "$socket" ]] || { echo 'Unexpected non-socket IPC object' >&2; exit 1; }
            rm -f -- "$socket"
        fi
        [[ ! -e "$socket" && ! -L "$socket" ]]
        ;;
    ready)
        for ((i=0;i<45;i++)); do
            if podman --remote=false exec "$name" python -c 'import os, stat, httpx; p="/ipc/terminal.sock"; s=os.lstat(p); assert stat.S_ISSOCK(s.st_mode) and s.st_uid==1001 and s.st_gid==0; os.chmod(p,0o660); c=httpx.Client(transport=httpx.HTTPTransport(uds=p),base_url="http://localhost",timeout=2); assert c.get("/health").status_code==200; assert c.get("/files/cwd",headers={"Authorization":"Bearer "+os.environ["OPEN_TERMINAL_API_KEY"]}).status_code==200' 2>/dev/null; then
                exit 0
            fi
            sleep 1
        done
        echo 'Execution socket readiness failed.' >&2
        exit 1
        ;;
    *) exit 2 ;;
esac
