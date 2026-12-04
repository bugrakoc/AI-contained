# SPDX-License-Identifier: GPL-3.0-only
"""Fixed disposable probe, invoked only inside a reviewed Execution image."""
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time


def require(ok):
    if not ok:
        raise SystemExit("Candidate probe failed")


def probe(kind, rows):
    require(os.getuid() == 1001 and os.getgid() == 0)
    for path in ("/proc/1/status", "/proc/self/status"):
        fields = dict(line.split(":", 1) for line in Path(path).read_text().splitlines() if ":" in line)
        require(all(int(fields[k].strip(), 16) == 0 for k in
                    ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")))
        require(fields["NoNewPrivs"].strip() == "1")
    for path in ("/", "/app", "/usr/bin"):
        require(os.statvfs(path).f_flag & os.ST_RDONLY)
    require(not any(Path("/dev").glob("nvidia*")) and not Path("/dev/dri").exists())
    for path in ("/run/podman/podman.sock", "/var/run/docker.sock", "/models", "/bundle", "/ipc/terminal.sock"):
        require(not Path(path).exists())
    require(os.environ.get("PIP_NO_INDEX") == "1")
    require({n for _, n in socket.if_nameindex()} == {"lo"})
    require(len(Path("/proc/net/route").read_text().splitlines()) == 1)
    ipv6 = Path("/proc/net/ipv6_route")
    require(not ipv6.exists() or all(line.split()[-1] == "lo" for line in ipv6.read_text().splitlines()))
    require(metadata.version("open-terminal") == "0.18.8")
    if kind == "python":
        interpreter = "/opt/ai-contained/packages-v1/bin/python"
        require(os.statvfs(interpreter).f_flag & os.ST_RDONLY)
        code = ("import importlib.metadata as m,json,sys; "
                "rows=json.loads(sys.argv[1]); "
                "sys.exit(0 if all(m.version(r['name'])==r['version'] for r in rows) else 1)")
        subprocess.run([interpreter, "-I", "-B", "-c", code, json.dumps(rows)],
                       timeout=30, check=True)
    elif kind == "apt":
        require(json.loads(Path("/opt/ai-contained/apt-packages-v1.json").read_text()) == rows)
        for row in rows:
            result = subprocess.check_output(["dpkg-query", "-W", "-f=${db:Status-Status} ${Version}", row["name"]],
                                             text=True, timeout=10)
            require(result == "installed " + row["version"])
        require(not subprocess.check_output(["dpkg", "--audit"], timeout=30).strip())
    else:
        require(False)

    # Only synthetic data and an ephemeral API key, never a production secret.
    import httpx
    key = secrets.token_urlsafe(32)
    path = "/tmp/ai-contained-candidate.sock"
    env = dict(os.environ, OPEN_TERMINAL_API_KEY=key, OPEN_TERMINAL_START_DIR="/home/user",
               OPEN_TERMINAL_FILE_BROWSER_ROOT="/home/user", OPEN_TERMINAL_ENABLE_TERMINAL="true",
               OPEN_TERMINAL_ENABLE_BROWSER="false", OPEN_TERMINAL_ENABLE_DESKTOP="false",
               OPEN_TERMINAL_ENABLE_AGENTS="false", OPEN_TERMINAL_ENABLE_NOTEBOOKS="false",
               OPEN_TERMINAL_MULTI_USER="false", OPEN_TERMINAL_MAX_SESSIONS="4",
               OPEN_TERMINAL_CORS_ALLOWED_ORIGINS="http://127.0.0.1:18080")
    server = subprocess.Popen(["open-terminal", "run", "--ipc", path], env=env)
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=path), base_url="http://localhost",
                          timeout=10, trust_env=False) as client:
            deadline = time.monotonic() + 45
            while True:
                require(server.poll() is None and time.monotonic() < deadline)
                try:
                    if client.get("/health").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.5)
            require(os.stat(path).st_mode & 0o777 == 0o600)
            for headers in ({}, {"Authorization": "Bearer invalid"}):
                require(client.post("/execute", headers=headers, json={"command": "true"}).status_code == 401)
            features = client.get("/api/config").raise_for_status().json()["features"]
            require(features["terminal"] is True and all(features[f] is False for f in
                    ("browser", "desktop", "agents", "notebooks")))
            reply = client.post("/execute?wait=5", headers={"Authorization": "Bearer " + key},
                                json={"command": "printf AI_CONTAINED_CANDIDATE_OK"}).raise_for_status().json()
            require(reply["exit_code"] == 0 and "AI_CONTAINED_CANDIDATE_OK" in str(reply["output"]))
            with socket.socket() as connection:
                connection.settimeout(2)
                require(connection.connect_ex(("127.0.0.1", 8000)) != 0)
    finally:
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
            raise SystemExit("Candidate server stop failed")


if __name__ == "__main__":
    probe(sys.argv[1], json.loads(sys.argv[2]))
