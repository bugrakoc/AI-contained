#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Extract a reviewable schema from the already validated candidate image.
# No production mounts, network, image pulls, package installs or live service.
set -euo pipefail
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
image=localhost/ai-contained-execution:m2-candidate
expected=77505c6ad83a25c1d47a2397d81279890c7a49fb5d3f29c4abed0b11932684de
actual=$(podman image inspect --format '{{.Id}}' "$image")
[[ "${actual#sha256:}" == "$expected" ]] || { echo "Candidate image differs from validated image: $actual" >&2; exit 1; }
umask 077
report=$(mktemp "${TMPDIR:-/tmp}/ai-contained-m2-openapi.XXXXXXXX.json")
retain=false
cleanup() {
    if [[ $retain == false ]]; then rm -f -- "$report"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
podman run --rm -i --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --init \
    --memory=1g --memory-swap=1g --pids-limit=96 \
    --tmpfs /home/user:rw,nosuid,nodev,noexec,size=128m,mode=1777 \
    --entrypoint python "$expected" - > "$report" <<'PY'
import contextlib
import json
import os
import secrets
import sys
from importlib.metadata import version

assert version("open-terminal") == "0.18.8"
assert os.getuid() == 1001
os.environ.update(
    OPEN_TERMINAL_API_KEY=secrets.token_urlsafe(32),
    OPEN_TERMINAL_ENABLE_TERMINAL="true",
    OPEN_TERMINAL_ENABLE_BROWSER="false",
    OPEN_TERMINAL_ENABLE_DESKTOP="false",
    OPEN_TERMINAL_ENABLE_AGENTS="false",
    OPEN_TERMINAL_ENABLE_NOTEBOOKS="false",
    OPEN_TERMINAL_MULTI_USER="false",
    OPEN_TERMINAL_BROWSER_NO_SANDBOX="false",
    OPEN_TERMINAL_MAX_SESSIONS="4",
)
with contextlib.redirect_stdout(sys.stderr):
    from open_terminal.main import app
    schema = app.openapi()
# The schema is evidence for manual review, not an approved lock.
serialized = json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
assert os.environ["OPEN_TERMINAL_API_KEY"] not in serialized
print(serialized)
PY
python3 - "$report" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
path = Path(sys.argv[1])
raw = path.read_bytes()
schema = json.loads(raw)
assert schema["paths"]["/execute"]["post"]["operationId"] == "run_command"
assert schema["paths"]["/execute/{process_id}/status"]["get"]["operationId"] == "get_process_status"
methods = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
operations = []
for route, entry in sorted(schema["paths"].items()):
    for method, operation in sorted(entry.items()):
        if method in methods:
            operations.append((method.upper(), route, operation.get("operationId", "(none)")))
print("OpenAPI version:", schema.get("openapi"))
print("Schema bytes:", len(raw))
print("SHA-256:", hashlib.sha256(raw).hexdigest())
print("Advertised operations:", len(operations))
for method, route, operation in operations:
    print(f"  {method:7} {route}  {operation}")
PY
retain=true
echo "Schema review artifact: $report"
echo 'Upload this JSON for review; it is not automatically installed or approved.'
echo 'Disposable extraction completed. Remove the review artifact when no longer needed.'
