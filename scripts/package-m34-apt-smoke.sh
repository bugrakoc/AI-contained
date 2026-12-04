#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Exact M3.4 reviewed tree APT candidate; synthetic disposable fixture only.
set -euo pipefail
[[ $# == 0 && -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]]
[[ "$(getenforce)" == Enforcing ]]
base=aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397
image=23554cdf00fb649a5416700d0af6dee2dba3f7f0e85f6a026578fba09bb49c74
tag=localhost/ai-contained-execution:apt-v1-3c5b36c318a2582e2bdb8398
plan=11568df3db483eebfb89731233109c3905eae0b5ebd2d8758174d10a3cd573e7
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
apt_inventory='import json,subprocess
out={}
for line in subprocess.check_output(["dpkg-query","-W","-f=\x24{db:Status-Status}\t\x24{Package}\t\x24{Version}\t\x24{Architecture}\n"],text=True).splitlines():
    status,name,version,arch=line.split("\t")
    if status!="installed": continue
    if name in out or arch not in ("amd64","all"): raise SystemExit("Unexpected dpkg inventory")
    out[name]=[version,arch]
print(json.dumps(out,sort_keys=True,separators=(",",":")))'
base_apt=$(podman run "${args[@]}" "$base" -I -c "$apt_inventory")
candidate_apt=$(podman run "${args[@]}" "$image" -I -c "$apt_inventory")
python3 -I - "$base_apt" "$candidate_apt" <<'PY'
import json,sys
before,after=map(json.loads,sys.argv[1:])
if "tree" in before or after!={**before,"tree":["2.2.1-1","amd64"]}:
    raise SystemExit("APT inventory differs from reviewed additions")
print("PASS exact APT inventory addition, no upgrades or removals")
PY
podman run "${args[@]}" "$image" -I - <<'PY'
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
for path in ("/", "/app", "/usr/bin"):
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

require(m.version("open-terminal")=="0.18.8", "Open Terminal version changed")
require(not subprocess.check_output(["dpkg","--audit"],text=True,timeout=30).strip(),
        "Inconsistent dpkg state")
record=json.loads(Path("/opt/ai-contained/apt-packages-v1.json").read_text())
require(record==[{"name":"tree","version":"2.2.1-1","sha256":
                "123f5e15790fee551c52f56bb930e3eadd77f74af0819c8bec243e26521e98f5"}],
        "Installed package lock mismatch")
require("v2.2.1" in subprocess.check_output(["/usr/bin/tree","--version"],text=True,timeout=10),
        "Unexpected tree version")
fixture=Path("/home/user/m34-tree-fixture")
fixture.mkdir()
(fixture/"subdir").mkdir()
(fixture/"subdir"/"synthetic.txt").write_text("synthetic data")
result=subprocess.check_output(["/usr/bin/tree","-a","--noreport",str(fixture)],text=True,timeout=10)
require("subdir" in result and "synthetic.txt" in result,"Tree failed to list synthetic fixture")
print("PASS exact tree version, installed receipt and directory listing",flush=True)

key=secrets.token_urlsafe(32)
path="/tmp/ai-contained-m34-smoke.sock"
env=dict(os.environ,OPEN_TERMINAL_API_KEY=key,OPEN_TERMINAL_START_DIR="/home/user",
         OPEN_TERMINAL_FILE_BROWSER_ROOT="/home/user",OPEN_TERMINAL_ENABLE_TERMINAL="true",
         OPEN_TERMINAL_ENABLE_BROWSER="false",OPEN_TERMINAL_ENABLE_DESKTOP="false",
         OPEN_TERMINAL_ENABLE_AGENTS="false",OPEN_TERMINAL_ENABLE_NOTEBOOKS="false",
         OPEN_TERMINAL_MULTI_USER="false",OPEN_TERMINAL_MAX_SESSIONS="4",
         OPEN_TERMINAL_CORS_ALLOWED_ORIGINS="http://127.0.0.1:18080")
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
        cmd="/usr/bin/tree -a --noreport /home/user/m34-tree-fixture"
        reply=client.post("/execute?wait=5",headers={"Authorization":"Bearer "+key},
                          json={"command":cmd}).raise_for_status().json()
        require(reply["exit_code"]==0 and "synthetic.txt" in str(reply["output"]),"Terminal package execution failed")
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
