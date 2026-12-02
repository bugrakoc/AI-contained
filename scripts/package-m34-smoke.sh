#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Exact M3.4 reviewed Humanize candidate; synthetic disposable fixture only.
set -euo pipefail
[[ $# == 0 && -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
base=aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397
image=2d7fd0f02357700be9fbdf07390f42cd7dd1e93266b358e01eb0b5de9d71981f
tag=localhost/ai-contained-execution:pkg-v1-147df6395d6c3423469b36ff
plan=d04538f1176068a7250165d09267ca4ddea91ca594db5cd74bd10ef77f5b4e71
fmt='{{.Id}} {{.Os}} {{.Architecture}} {{index .Labels "io.ai-contained.package-plan"}}'
for ref in "$image" "$tag"; do
    actual=$(podman image inspect --format "$fmt" "$ref")
    [[ "${actual#sha256:}" == "$image linux amd64 $plan" ]]
done
# No host binds, named volumes, network, credentials, GPU, or published ports.
args=(--rm -i --pull=never --network=none --read-only --cap-drop=all
      --security-opt=no-new-privileges --init --memory=2g --memory-swap=2g
      --pids-limit=128 --tmpfs /home/user:rw,nosuid,nodev,noexec,size=256m,mode=1777
      --entrypoint python)
inventory='import importlib.metadata as m,json,re
out={}
for d in m.distributions():
    n=re.sub(r"[-_.]+","-",d.metadata["Name"]).lower()
    if n in out: raise SystemExit("Duplicate distribution")
    out[n]=d.version
print(json.dumps(out,sort_keys=True,separators=(",",":")))'
base_inventory=$(podman run "${args[@]}" "$base" -I -c "$inventory")
candidate_inventory=$(podman run "${args[@]}" "$image" -I -c "$inventory")
[[ "$candidate_inventory" == "$base_inventory" ]]
echo 'PASS base Python distribution inventory unchanged'
podman run "${args[@]}" "$image" -I - "$base_inventory" <<'PY'
import errno
import importlib.metadata as m
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import httpx

def require(condition, message):
    if not condition:
        raise RuntimeError(message)

require(os.getuid()==1001 and os.getgid()==0, "Unexpected runtime identity")
for proc in ("/proc/1/status", "/proc/self/status"):
    fields=dict(line.split(":",1) for line in Path(proc).read_text().splitlines() if ":" in line)
    require(all(int(fields[k].strip(),16)==0 for k in
                ("CapInh","CapPrm","CapEff","CapBnd","CapAmb")), "Unexpected capabilities")
    require(fields["NoNewPrivs"].strip()=="1", "NoNewPrivs missing")
for path in ("/", "/app", "/opt/ai-contained/packages-v1"):
    require(os.statvfs(path).f_flag & os.ST_RDONLY, "Writable application filesystem")
require(not any(Path("/dev").glob("nvidia*")) and not Path("/dev/dri").exists(), "GPU exposed")
for path in ("/run/podman/podman.sock", "/var/run/docker.sock", "/models", "/bundle"):
    require(not Path(path).exists(), "Unexpected management or build path")
require(os.environ.get("PIP_NO_INDEX")=="1", "Runtime pip policy changed")
require({n for _,n in socket.if_nameindex()}=={"lo"}, "Unexpected network interface")
require(len(Path("/proc/net/route").read_text().splitlines())==1, "IPv4 route exposed")
ipv6=Path("/proc/net/ipv6_route")
require(not ipv6.exists() or all(line.split()[-1]=="lo" for line in ipv6.read_text().splitlines()), "IPv6 route exposed")
with socket.socket() as s:
    s.settimeout(2)
    require(s.connect_ex(("1.1.1.1",443))!=0, "External IPv4 accessible")
print("PASS disposable runtime identity, confinement and network isolation", flush=True)

try:
    m.version("humanize")
except m.PackageNotFoundError:
    pass
else:
    raise RuntimeError("Humanize visible in default interpreter")
require(m.version("open-terminal")=="0.18.8", "Open Terminal version changed")
python="/opt/ai-contained/packages-v1/bin/python"
probe="""import importlib.metadata as m,json,re,humanize
out={}
for d in m.distributions():
    n=re.sub(r"[-_.]+","-",d.metadata["Name"]).lower()
    if n in out: raise SystemExit("Duplicate distribution")
    out[n]=d.version
if humanize.intcomma(1234567)!="1,234,567": raise SystemExit("Unexpected result")
print(json.dumps(out,sort_keys=True))"""
result=json.loads(subprocess.check_output([python,"-I","-c",probe],text=True,timeout=30))
require(result=={**json.loads(sys.argv[1]),"humanize":"4.17.0"}, "Derivative inventory differs")
print("PASS exact Humanize addition, import and function", flush=True)

key=secrets.token_urlsafe(32)
path="/tmp/ai-contained-m34-smoke.sock"
env=dict(os.environ,OPEN_TERMINAL_API_KEY=key,OPEN_TERMINAL_START_DIR="/home/user",
         OPEN_TERMINAL_FILE_BROWSER_ROOT="/home/user",OPEN_TERMINAL_ENABLE_TERMINAL="true",
         OPEN_TERMINAL_ENABLE_BROWSER="false",OPEN_TERMINAL_ENABLE_DESKTOP="false",
         OPEN_TERMINAL_ENABLE_AGENTS="false",OPEN_TERMINAL_ENABLE_NOTEBOOKS="false",
         OPEN_TERMINAL_MULTI_USER="false",OPEN_TERMINAL_MAX_SESSIONS="4")
server=subprocess.Popen(["open-terminal","run","--ipc",path],env=env)
try:
    with httpx.Client(transport=httpx.HTTPTransport(uds=path),base_url="http://localhost",timeout=10) as client:
        deadline=time.monotonic()+45
        while True:
            require(server.poll() is None,"Terminal exited")
            try:
                if client.get("/health").status_code==200: break
            except httpx.TransportError:
                pass
            require(time.monotonic()<deadline,"Terminal startup timed out")
            time.sleep(0.5)
        require(os.stat(path).st_mode & 0o777==0o600,"IPC permission mismatch")
        for headers in ({},{"Authorization":"Bearer invalid"}):
            require(client.post("/execute",headers=headers,json={"command":"true"}).status_code==401,
                    "Unauthorized command accepted")
        config=client.get("/api/config").raise_for_status().json()["features"]
        require(config["terminal"] is True and all(config[f] is False for f in
                ("browser","desktop","agents","notebooks")),"Feature restrictions changed")
        cmd=python+' -I -c "import humanize; print(humanize.intcomma(1234567))"'
        reply=client.post("/execute?wait=5",headers={"Authorization":"Bearer "+key},
                          json={"command":cmd}).raise_for_status().json()
        require(reply["exit_code"]==0 and "1,234,567" in str(reply["output"]),"Terminal package execution failed")
        with socket.socket() as s:
            s.settimeout(2)
            require(s.connect_ex(("127.0.0.1",8000))!=0,"Unexpected TCP listener")
        print("PASS authenticated IPC command, package use and feature restrictions",flush=True)
finally:
    server.terminate()
    try:
        server.wait(timeout=15)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()
        raise RuntimeError("Terminal graceful stop failed")
print("PASS disposable package candidate smoke")
PY
echo 'No live deployment or persistent volumes modified.'
