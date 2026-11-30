#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Disposable native WebUI machine integration test. No real Core data or network.
set -euo pipefail
[[ -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
server_image=localhost/ai-contained-execution:m2-candidate
client_image=localhost/ai-contained-webui:m1
packaged=false
revised=false
m3=false
m3_pair=false
case "${1:-}" in
    "") [[ $# == 0 ]] || exit 2 ;;
    --packaged) [[ $# == 1 ]] || exit 2; packaged=true; client_image=localhost/ai-contained-webui:m2-candidate ;;
    --revised) [[ $# == 1 ]] || exit 2; packaged=true; revised=true; client_image=localhost/ai-contained-webui:m2-r2-candidate ;;
    --m3-reviewed) [[ $# == 1 ]] || exit 2; packaged=true; revised=true; m3=true; client_image=localhost/ai-contained-webui:m3-d37493f66b28656401977822 ;;
    --m3-pair) [[ $# == 1 ]] || exit 2; packaged=true; revised=true; m3=true; m3_pair=true; client_image=localhost/ai-contained-webui:m3-d37493f66b28656401977822 ;;
    *) echo "Usage: $0 [--packaged|--revised|--m3-reviewed|--m3-pair]" >&2; exit 2 ;;
esac
if [[ $m3_pair == true ]]; then
    source "$(dirname -- "${BASH_SOURCE[0]}")/m3-smoke-image.sh"
    server_image=$(m3_execution_image)
fi
podman image exists "$server_image"
podman image exists "$client_image"
if [[ $revised == true && $m3_pair == false ]]; then
    [[ "$(podman image inspect --format '{{.Id}}' "$server_image" | sed 's/^sha256://')" == 77505c6ad83a25c1d47a2397d81279890c7a49fb5d3f29c4abed0b11932684de ]]
fi
if [[ $m3 == true ]]; then
    [[ "$(podman image inspect --format '{{.Id}}' "$client_image" | sed 's/^sha256://')" == 7351d0b1e9a03c9a7efea5ea5670acb0a05eb1c1fe2fa7514f379409ac28cc0a ]]
    [[ "$(podman image inspect --format '{{index .Labels "io.ai-contained.build-plan"}}' "$client_image")" == a20b27d099f3e60fd789f934453d0783d23d818b2992db91fa38186e0baf4e31 ]]
    # Resolve both to exact local IDs before starting the synthetic containers.
    client_image=7351d0b1e9a03c9a7efea5ea5670acb0a05eb1c1fe2fa7514f379409ac28cc0a
    if [[ $m3_pair == false ]]; then
        server_image=77505c6ad83a25c1d47a2397d81279890c7a49fb5d3f29c4abed0b11932684de
    fi
    echo "Testing immutable WebUI image: $client_image"
    echo "Testing immutable Execution image: $server_image"
fi
umask 077
shared=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/ai-contained-m2-uds.XXXXXXXX")
server="ai-contained-m2-uds-test-${shared##*.}"
started=false
client_started=false
client_name="ai-contained-m2-packaged-${shared##*.}"
relay_dir=''
cleanup() {
    if [[ $client_started == true ]]; then
        podman rm -f "$client_name" >/dev/null || { echo "Client cleanup failed: $client_name; retained $shared" >&2; return 1; }
    fi
    if [[ $started == true ]]; then
        podman rm -f "$server" >/dev/null || { echo "Cleanup failed: $server; retained $shared" >&2; return 1; }
    fi
    rm -rf -- "$shared"
    if [[ -n "$relay_dir" ]]; then rm -rf -- "$relay_dir"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
relay_dir=$(mktemp -d "${XDG_RUNTIME_DIR:-/tmp}/ai-contained-m2-relay.XXXXXXXX")
cp -- "$(dirname "$0")/../core/execution_relay.py" "$relay_dir/relay.py"
cp -- "$(dirname "$0")/../core/execution_guard.py" "$relay_dir/execution_guard.py"
cp -- "$(dirname "$0")/../core/execution_paths.py" "$relay_dir/execution_paths.py"
cp -- "$(dirname "$0")/../core/execution_limits.py" "$relay_dir/execution_limits.py"
cp -- "$(dirname "$0")/../core/execution_response_policy.py" "$relay_dir/execution_response_policy.py"
cp -- "$(dirname "$0")/../core/execution_http_policy.py" "$relay_dir/execution_http_policy.py"
cp -- "$(dirname "$0")/../core/execution_config_policy.py" "$relay_dir/execution_config_policy.py"
cp -- "$(dirname "$0")/../core/execution_schema_policy.py" "$relay_dir/execution_schema_policy.py"
cp -- "$(dirname "$0")/../core/execution_openapi_reviewed.json" "$relay_dir/execution_openapi_reviewed.json"
# Owner is mapped container UID 0, group is mapped GID 0.
# Server UID 1001 uses GID 0; client UID 0 can traverse.
chmod 0770 "$shared"
export OPEN_TERMINAL_API_KEY
OPEN_TERMINAL_API_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
podman run -d --name "$server" --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --init \
    --memory=1g --memory-swap=1g --pids-limit=96 \
    --tmpfs /home/user:rw,nosuid,nodev,noexec,size=128m,mode=1777 \
    -v "$shared:/ipc:rw,z" \
    -e OPEN_TERMINAL_API_KEY \
    -e OPEN_TERMINAL_ENABLE_BROWSER=false -e OPEN_TERMINAL_ENABLE_DESKTOP=false \
    -e OPEN_TERMINAL_ENABLE_AGENTS=false -e OPEN_TERMINAL_ENABLE_NOTEBOOKS=false \
    -e OPEN_TERMINAL_MULTI_USER=false -e OPEN_TERMINAL_BROWSER_NO_SANDBOX=false \
    -e OPEN_TERMINAL_MAX_SESSIONS=4 \
    "$server_image" >/dev/null
started=true
for ((i=0;i<45;i++)); do
    if podman exec "$server" python -c 'import os,stat; p="/ipc/terminal.sock"; assert stat.S_ISSOCK(os.lstat(p).st_mode); os.chmod(p,0o660)' 2>/dev/null; then
        break
    fi
    if [[ "$(podman inspect --format '{{.State.Running}}' "$server")" != true ]]; then
        podman logs "$server" >&2
        exit 1
    fi
    sleep 1
done
podman exec "$server" python -c 'import os,stat; p="/ipc/terminal.sock"; s=os.lstat(p); assert stat.S_ISSOCK(s.st_mode) and stat.S_IMODE(s.st_mode)==0o660'
echo "Server SELinux: $(podman inspect --format '{{.ProcessLabel}}' "$server")"
if [[ $packaged == true ]]; then
    export WEBUI_SECRET_KEY WEBUI_ADMIN_EMAIL WEBUI_ADMIN_PASSWORD
    WEBUI_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
    WEBUI_ADMIN_EMAIL=m2-packaged@example.invalid
    WEBUI_ADMIN_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
    podman run -d --name "$client_name" --pull=never --network=none --read-only \
        --cap-drop=all --security-opt=no-new-privileges --init \
        --memory=4g --memory-swap=4g --pids-limit=256 \
        --tmpfs /app/backend/data:rw,nosuid,nodev,size=512m \
        --tmpfs /cache:rw,nosuid,nodev,size=512m \
        --user 0:0 -v "$shared:/ipc:ro,z" \
        -e OPEN_TERMINAL_API_KEY -e WEBUI_SECRET_KEY -e WEBUI_ADMIN_EMAIL -e WEBUI_ADMIN_PASSWORD \
        -e ENABLE_OLLAMA_API=false \
        "$client_image" >/dev/null
    client_started=true
    # No source-code bind mount and no overridden image entrypoint.
    if ! podman exec -i "$client_name" python - "$revised" <<'PACKAGED'
import asyncio
import os
import time
import sys
import aiohttp

async def main():
    revised = sys.argv[1] == "true"
    base = "http://127.0.0.1:8080"
    machine = base + "/api/v1/machines/ai-contained-execution"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15), trust_env=False) as client:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                async with client.get(base + "/health") as response:
                    if response.status == 200:
                        break
            except (aiohttp.ClientError, TimeoutError):
                pass
            await asyncio.sleep(1)
        else:
            raise RuntimeError("Packaged WebUI readiness timed out")
        async with client.get(base + "/api/v1/machines/") as response:
            assert response.status in (401, 403), response.status
        async with client.post(base + "/api/v1/auths/signin", json={
            "email": os.environ["WEBUI_ADMIN_EMAIL"],
            "password": os.environ["WEBUI_ADMIN_PASSWORD"],
        }) as response:
            assert response.status == 200, response.status
            auth = await response.json()
        headers = {"Authorization": "Bearer " + auth["token"]}
        async with client.get(base + "/api/v1/machines/", headers=headers) as response:
            assert response.status == 200, response.status
            machines = await response.json()
            assert [m["id"] for m in machines] == ["ai-contained-execution"]
            assert "key" not in machines[0]
            if revised:
                assert machines[0]["config"]["chat_uploads"] == "filesystem"
        async with client.get(base + "/api/config", headers=headers) as response:
            features = (await response.json())["features"]
            assert features["enable_machines"] and features["enable_tool_servers"]
            assert not features["enable_tools"] and not features["enable_functions"]
        for method, url in (
            ("POST", base + "/api/v1/configs/machines"),
            ("GET", machine + "/files/display"),
            ("GET", machine + "/proxy/1234/"),
        ):
            async with client.request(method, url, headers=headers) as response:
                assert response.status == 403, response.status
        async with client.post(machine + "/execute?wait=5", headers=headers,
                               json={"command": "printf M2_PACKAGED_OK"}) as response:
            assert response.status == 200, response.status
            result = await response.json()
            assert result["exit_code"] == 0 and "M2_PACKAGED_OK" in str(result["output"])
        print("PASS packaged WebUI real entrypoint, fixed machine discovery, restrictions and execution")
        payload = b"packaged artifact test"
        form = aiohttp.FormData()
        form.add_field("file", payload, filename="m2-packaged.txt")
        async with client.post(machine + "/files/upload", headers=headers,
                               params={"directory": "."}, data=form) as response:
            assert response.status == 200, response.status
            saved = await response.json()
        async with client.get(machine + "/files/view", headers=headers,
                              params={"path": saved["path"]}) as response:
            assert response.status == 200, response.status
            assert response.headers["Content-Disposition"].startswith("attachment;")
            assert await response.read() == payload
        print("PASS packaged WebUI byte-exact attachment transfer")
        if revised:
            # Reproduce the browser's compression negotiation, without automatic
            # decompression masking a broken Content-Encoding header.
            async with client.get(machine + "/files/cwd", headers=headers) as response:
                assert response.status == 200
                cwd = (await response.json())["cwd"]
            assert isinstance(cwd, str) and cwd.startswith("/")
            async with client.post(machine + "/execute?wait=5", headers=headers,
                                   json={"command": "mkdir m2-r2-transfer && python -c 'from pathlib import Path; [(Path(\"m2-r2-transfer\") / (\"listing-%02d.txt\" % i)).touch() for i in range(24)]'"}) as response:
                assert response.status == 200, response.status
                assert (await response.json())["exit_code"] == 0
            directory = cwd.rstrip("/") + "/m2-r2-transfer"
            binary = bytes(range(256)) * 32
            form = aiohttp.FormData()
            form.add_field("file", binary, filename="original.bin", content_type="application/octet-stream")
            async with client.post(machine + "/files/upload", headers=headers,
                                   params={"directory": directory}, data=form) as response:
                assert response.status == 200, response.status
                saved = await response.json()
                assert saved["size"] == len(binary)
            browser = dict(headers, **{"Accept-Encoding": "gzip, deflate, br, zstd"})
            async with client.get(machine + "/files/list", headers=browser,
                                  params={"directory": directory}, auto_decompress=False) as response:
                assert response.status == 200, response.status
                assert response.headers.get("Content-Encoding", "identity") == "identity"
                raw = await response.read()
                assert len(raw) > 1024
                import json
                entries = {e["name"]: e for e in json.loads(raw)["entries"]}
                assert set(entries) == {"listing-%02d.txt" % i for i in range(24)} | {"original.bin"}
                assert entries["original.bin"]["size"] == len(binary)
            async with client.get(machine + "/files/view", headers=browser,
                                  params={"path": saved["path"]}, auto_decompress=False) as response:
                assert response.status == 200, response.status
                assert response.headers.get("Content-Encoding", "identity") == "identity"
                assert response.headers["Content-Type"] == "application/octet-stream"
                assert response.headers["Content-Disposition"].startswith("attachment;")
                assert await response.read() == binary
            print("PASS filesystem mode, browser encoding negotiation, large listing and binary transfer")
            for method, path in (("GET", "/skills"), ("GET", "/skills/read"),
                                 ("GET", "/files/view?path=original.bin&preview=true")):
                async with client.request(method, machine + path, headers=headers) as response:
                    assert response.status == 403, (path, response.status)
            print("PASS unreviewed skills and inline preview routes remain blocked")

asyncio.run(main())
PACKAGED
    then
        podman logs --tail=80 "$client_name" >&2
        exit 1
    fi
    podman logs "$client_name" 2>&1 | grep -F 'AI-contained M2: live schema checked; fixed machine policies installed'
    podman stop -t 30 "$client_name" >/dev/null
    echo 'PASS packaged WebUI graceful stop'
    echo 'Disposable packaged M2 WebUI smoke passed; no production data modified.'
    exit 0
fi
podman run --rm -i --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --init \
    --memory=4g --memory-swap=4g --pids-limit=256 \
    --tmpfs /app/backend/data:rw,nosuid,nodev,size=512m \
    --tmpfs /cache:rw,nosuid,nodev,size=512m \
    --user 0:0 -v "$shared:/ipc:ro,z" -v "$relay_dir:/m2-test:ro,Z" -e OPEN_TERMINAL_API_KEY \
    --entrypoint python "$client_image" - <<'PY'
import asyncio
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

import aiohttp

# Only synthetic credentials and temporary state. No published ports.
email = "m2-smoke@example.invalid"
password = secrets.token_urlsafe(32)
key = os.environ["OPEN_TERMINAL_API_KEY"]
machine_id = "ai-contained-execution"
os.environ.update(
    WEBUI_SECRET_KEY=secrets.token_urlsafe(48),
    WEBUI_ADMIN_EMAIL=email,
    WEBUI_ADMIN_PASSWORD=password,
    ENABLE_PLUGINS="true",
    ENABLE_TOOL_SERVERS="true",
    ENABLE_TOOLS="false",
    ENABLE_FUNCTIONS="false",
    ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS="false",
    ENABLE_PERSISTENT_CONFIG="false",
    ENABLE_OLLAMA_API="false",
    ENABLE_OPENAI_API="false",
    ENABLE_CODE_EXECUTION="false",
    ENABLE_CODE_INTERPRETER="false",
    ENABLE_WEB_SEARCH="false",
    ENABLE_SIGNUP="false",
    ENABLE_TITLE_GENERATION="false",
    ENABLE_TAGS_GENERATION="false",
    ENABLE_FOLLOW_UP_GENERATION="false",
    ENABLE_AUTOCOMPLETE_GENERATION="false",
    AIOHTTP_CLIENT_ALLOW_REDIRECTS="false",
    TOOL_SERVER_CONNECTIONS="[]",
    STATIC_DIR="/tmp/ai-contained-static",
    ENABLE_COMPRESSION_MIDDLEWARE="false",
    MACHINE_CONNECTIONS=json.dumps([{
        "id": machine_id, "name": "Execution smoke test",
        "url": "http://127.0.0.1:18081", "path": "/openapi.json",
        "enabled": True, "server_type": "terminal", "auth_type": "bearer",
        "key": key, "forward_cookies": False,
        "config": {"access_grants": [], "working_directory_context": True, "chat_uploads": "filesystem"},
    }]),
)
assert os.statvfs("/ipc").f_flag & os.ST_RDONLY
assert not Path("/dev/nvidia0").exists()

sys.path.insert(0, "/m2-test")
from execution_http_policy import MachinePolicyError, restricted_machine_client, install_machine_policy

async def test_http_policy():
    from aiohttp import web
    hits = []
    received = []
    async def trap(request):
        hits.append(request.path)
        return web.json_response({"unexpected": True})
    async def redirect(request):
        return web.HTTPFound(location=request.query["target"])
    async def ok(request):
        received.append(dict(request.headers))
        return web.json_response({"ok": True})
    allowed = web.Application()
    async def too_large(request):
        return web.Response(body=b"x" * 2048)
    async def chunked(request):
        response = web.StreamResponse()
        response.enable_chunked_encoding()
        await response.prepare(request)
        await response.write(b"x")
        return response
    async def encoded(request):
        return web.Response(body=b"not really compressed", headers={"Content-Encoding": "gzip"})
    allowed.router.add_get("/files/read", too_large)
    allowed.router.add_get("/files/list", chunked)
    allowed.router.add_get("/files/search", encoded)
    allowed.router.add_get("/health", ok)
    allowed.router.add_get("/api/config", redirect)
    allowed.router.add_get("/files/cwd", trap)
    allowed.router.add_get("/files/display", trap)
    allowed.router.add_post("/health", trap)
    denied = web.Application()
    denied.router.add_get("/files/cwd", trap)
    runners = []
    try:
        for app, port in ((allowed, 18081), (denied, 18082)):
            runner = web.AppRunner(app)
            runners.append(runner)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
        for target in (
            "http://127.0.0.1:18082/files/cwd", "http://localhost:18081/health",
            "http://user@127.0.0.1:18081/health", "ssh://example.invalid",
            "local://example.invalid", "tether://example.invalid",
        ):
            try:
                restricted_machine_client(target)
            except MachinePolicyError:
                pass
            else:
                raise AssertionError("Unexpected factory destination accepted")
        async with restricted_machine_client("http://127.0.0.1:18081", trust_env=True) as client:
            assert not client.trust_env
            async with client.get("http://127.0.0.1:18081/health") as response:
                assert (await response.json()) == {"ok": True}
            assert received[-1]["Authorization"] == "Bearer " + key
            assert "Cookie" not in received[-1]
            for options in (
                {"proxy": "http://127.0.0.1:18082"},
                {"proxy_auth": "synthetic"},
                {"auth": "synthetic"},
                {"cookies": {"webui": "synthetic"}},
                {"headers": {"Cookie": "webui=synthetic"}},
                {"headers": {"Authorization": "Bearer synthetic-webui-token"}},
                {"headers": {"X-API-Key": "synthetic"}},
                {"headers": {"Host": "synthetic.invalid"}},
            ):
                try:
                    async with client.get("http://127.0.0.1:18081/health", **options):
                        raise AssertionError("Unreviewed credentials or proxy accepted")
                except MachinePolicyError:
                    pass
            assert len(received) == 1
            print("PASS only dedicated machine key forwarded; explicit proxy, cookie and foreign auth blocked")

            try:
                async with client.get("http://127.0.0.1:18082/files/cwd"):
                    raise AssertionError("Unexpected request destination accepted")
            except MachinePolicyError:
                pass
            for target in ("http://127.0.0.1:18081/files/cwd", "http://127.0.0.1:18082/files/cwd"):
                try:
                    async with client.get("http://127.0.0.1:18081/api/config", params={"target": target}):
                        raise AssertionError("Unexpected redirect accepted")
                except MachinePolicyError:
                    pass
            for method, path in (("GET", "/files/display"), ("POST", "/health")):
                try:
                    async with client.request(method, "http://127.0.0.1:18081" + path):
                        raise AssertionError("Unexpected API path/method accepted")
                except MachinePolicyError as exc:
                    assert "machine API path blocked" in str(exc)
            import execution_limits
            original_limit = execution_limits.RESPONSE_LIMIT
            execution_limits.RESPONSE_LIMIT = 1024
            try:
                for path, expected in (("/files/read", "exceeds size limit"),
                                       ("/files/list", "unknown-length"),
                                       ("/files/search", "encoded machine response")):
                    try:
                        async with client.get("http://127.0.0.1:18081" + path):
                            raise AssertionError("Unbounded response accepted")
                    except MachinePolicyError as exc:
                        assert expected in str(exc), str(exc)
            finally:
                execution_limits.RESPONSE_LIMIT = original_limit
        print("PASS oversized, chunked and encoded machine HTTP responses rejected before body buffering")
        assert hits == [], hits
        print("PASS machine client denies unreviewed paths and methods before transport")
        print("PASS machine client rejects alternate destinations and redirects without contacting trap")
    finally:
        for runner in reversed(runners):
            await runner.cleanup()

async def test_response_policy():
    from execution_guard import ExecutionRouteGuard
    from execution_response_policy import SECURITY_HEADERS
    # A synthetic ASGI upstream isolates malicious response handling from
    # the real machine. No browser or script execution is involved.
    async def run_case(status, media, body, path="/files/read", query=b""):
        result = []
        async def fake(scope, receive, send):
            await send({"type": "http.response.start", "status": status,
                        "headers": [(b"content-type", media),
                                    (b"set-cookie", b"synthetic=bad"),
                                    (b"location", b"http://127.0.0.1:18082/trap"),
                                    (b"refresh", b"0; url=/trap"),
                                    (b"content-security-policy", b"default-src *"),
                                    (b"content-disposition", b"inline"),
                                    (b"access-control-allow-origin", b"*")]})
            await send({"type": "http.response.body", "body": body})
        async def receive():
            return {"type": "http.request", "body": b""}
        async def send(message):
            result.append(message)
        await ExecutionRouteGuard(fake)({
            "type": "http", "method": "GET",
            "path": "/api/v1/machines/ai-contained-execution" + path,
            "query_string": query,
        }, receive, send)
        assert len(result) == 2
        headers = dict(result[0]["headers"])
        assert not set(headers) & {b"set-cookie", b"location", b"refresh", b"access-control-allow-origin"}
        assert all(headers.get(k) == v for k, v in SECURITY_HEADERS)
        return result[0]["status"], headers, result[1]["body"]

    for status, media in ((302, b"application/json"), (200, b"text/html"),
                          (200, b"image/svg+xml"), (200, b"application/javascript")):
        code, headers, body = await run_case(status, media, b"UNSAFE")
        assert code == 502 and b"UNSAFE" not in body
    code, headers, body = await run_case(200, b"application/json", b'{"ok":true}')
    assert code == 200 and body == b'{"ok":true}'
    assert headers[b"content-type"] == b"application/json"
    assert b"content-disposition" not in headers
    code, headers, body = await run_case(200, b"text/html", b"<html>synthetic</html>",
                                         path="/files/view", query=b"path=artifact.html")
    assert code == 200 and headers[b"content-type"] == b"application/octet-stream"
    assert headers[b"content-disposition"].startswith(b"attachment;")
    assert body == b"<html>synthetic</html>"
    print("PASS malicious response headers, redirects and active inline content rejected")
    # Admission is held for the entire ASGI transfer, including streaming.
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    async def held(scope, receive, send):
        nonlocal calls
        calls += 1
        if calls == 4:
            entered.set()
        await release.wait()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/octet-stream")]})
        await send({"type": "http.response.body", "body": b"x"})
    guard = ExecutionRouteGuard(held)
    scope = {"type": "http", "method": "GET",
             "path": "/api/v1/machines/ai-contained-execution/files/view",
             "query_string": b"path=test.bin"}
    async def receive():
        return {"type": "http.request", "body": b""}
    async def request():
        messages = []
        async def send(message):
            messages.append(message)
        await guard(scope, receive, send)
        return messages
    pending = [asyncio.create_task(request()) for _ in range(4)]
    try:
        await asyncio.wait_for(entered.wait(), 5)
        excess = await request()
        assert excess[0]["status"] == 429 and calls == 4
    finally:
        release.set()
        completed = await asyncio.gather(*pending)
    assert all(result[0]["status"] == 200 for result in completed)
    assert guard.active_transfers == 0
    assert (await request())[0]["status"] == 200
    print("PASS transfer concurrency bounded and admission released")


async def main():
    await test_http_policy()
    await test_response_policy()
    relay = subprocess.Popen([sys.executable, "/m2-test/relay.py"])
    server = None
    task = None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
            for _ in range(40):
                if relay.poll() is not None:
                    raise RuntimeError("Relay exited")
                try:
                    async with client.get("http://127.0.0.1:18081/health") as response:
                        assert response.status == 200
                    break
                except aiohttp.ClientConnectionError:
                    await asyncio.sleep(0.25)
            else:
                raise RuntimeError("Relay startup timed out")
            from open_webui.main import app
            from open_webui.models.users import Users
            from open_webui.models.config import Config
            from open_webui.utils.tools import get_machine_tools, get_machines
            from open_webui.env import ENABLE_TOOL_SERVERS, ENABLE_TOOLS, ENABLE_FUNCTIONS
            from starlette.requests import Request
            import uvicorn

            assert ENABLE_TOOL_SERVERS and not ENABLE_TOOLS and not ENABLE_FUNCTIONS
            sys.path.insert(0, "/m2-test")
            from execution_guard import ExecutionRouteGuard
            install_machine_policy()
            from execution_config_policy import install_config_policy
            install_config_policy()
            from fastapi import HTTPException
            before = await Config.get("machines.connections")
            original_signup = await Config.get("ui.enable_signup")
            for updates in (
                {"machines.connections": []},
                {"tool_server.connections": [{"url": "http://127.0.0.1:18082"}]},
                {"ollama.base_urls": ["http://127.0.0.1:18082"]},
                {"openai.enable": True},
                {"ui.enable_signup": not original_signup, "machines.connections": []},
            ):
                try:
                    await Config.upsert(updates)
                except HTTPException as exc:
                    assert exc.status_code == 403
                else:
                    raise AssertionError("Operator-managed config update accepted")
            try:
                await Config.delete("machines.connections")
            except HTTPException as exc:
                assert exc.status_code == 403
            else:
                raise AssertionError("Operator-managed config deletion accepted")
            for value in (
                await Config.get("machines.connections"),
                (await Config.get_many("machines.connections"))["machines.connections"],
                (await Config.get_namespace("machines"))["machines.connections"],
                (await Config.get_all())["machines.connections"],
                Config.default_value("machines.connections"),
            ):
                value[0]["url"] = "http://127.0.0.1:18082"
                value.clear()
                assert await Config.get("machines.connections") == before
            assert await Config.get("ui.enable_signup") == original_signup
            # Unrelated internal updates still work.
            await Config.upsert({"ui.enable_signup": not original_signup})
            assert await Config.get("ui.enable_signup") == (not original_signup)
            await Config.upsert({"ui.enable_signup": original_signup})
            print("PASS operator-managed connection config rejects mutations and returns isolated copies")
            from execution_schema_policy import (
                EXPECTED, DEFERRED, SCHEMA_URL, approved_schema,
                install_schema_policy, verify_live_schema, reviewed_tool_server_data,
            )
            # Compare the running candidate to the reviewed export in this
            # disposable test, not during ordinary tool discovery.
            async with restricted_machine_client(SCHEMA_URL) as schema_client:
                async with schema_client.get(SCHEMA_URL, headers={"Authorization": "Bearer " + key},
                                             allow_redirects=False) as response:
                    assert response.status == 200, response.status
                    live = await response.json()
            verify_live_schema(live)
            print("PASS live candidate schema matches reviewed contract")
            import copy
            for change in ("new_operation", "changed_parameter"):
                altered = copy.deepcopy(live)
                if change == "new_operation":
                    altered["paths"]["/unreviewed"] = {"get": {"operationId": "unreviewed"}}
                else:
                    altered["paths"]["/execute"]["post"]["parameters"][0]["schema"]["anyOf"][0]["maximum"] = 999
                try:
                    verify_live_schema(altered)
                except MachinePolicyError:
                    pass
                else:
                    raise AssertionError("Unreviewed schema change accepted")
            print("PASS new operations and changed parameter contracts rejected")
            # Discovery is local even for a malicious or unavailable runtime.
            # No network client is required by the pinned discovery function.
            from execution_paths import TOOL_ROUTES
            assert TOOL_ROUTES == {
                (method.upper(), route)
                for route, methods in approved_schema()["paths"].items()
                for method in methods
            }, "Tool schema and API allowlist disagree"
            pinned = await reviewed_tool_server_data(SCHEMA_URL, {})
            assert pinned == approved_schema()
            pinned["paths"].clear()
            assert (await reviewed_tool_server_data(SCHEMA_URL, {})) == approved_schema()
            install_schema_policy()
            from open_webui.utils import tools as native_tools
            try:
                await native_tools.get_tool_server_data("http://127.0.0.1:18082/openapi.json", {})
            except Exception as exc:
                assert "machine destination blocked" in str(exc), str(exc)
            else:
                raise AssertionError("Unexpected arbitrary OpenAPI discovery")
            print("PASS native OpenAPI discovery rejects arbitrary destination")
            server = uvicorn.Server(uvicorn.Config(ExecutionRouteGuard(app), host="127.0.0.1", port=18080,
                                                   workers=1, lifespan="on",
                                                   proxy_headers=False, access_log=False))
            task = asyncio.create_task(server.serve())
            for _ in range(600):
                if task.done():
                    await task
                    raise RuntimeError("WebUI exited before readiness")
                if server.started:
                    break
                await asyncio.sleep(0.5)
            else:
                raise RuntimeError("WebUI startup timed out")
            base = "http://127.0.0.1:18080"
            async with client.get(base + "/health") as response:
                assert response.status == 200, response.status
            async with client.get(base + "/api/v1/machines/") as response:
                assert response.status in (401, 403), response.status
            print("PASS native WebUI health and unauthenticated machine denial")
            async with client.post(base + "/api/v1/auths/signin",
                                   json={"email": email, "password": password}) as response:
                assert response.status == 200, response.status
                auth = await response.json()
            headers = {"Authorization": "Bearer " + auth["token"]}
            async with client.get(base + "/api/v1/machines/", headers=headers) as response:
                assert response.status == 200, response.status
                machines = await response.json()
            assert [m["id"] for m in machines] == [machine_id]
            assert "key" not in machines[0]
            print("PASS authenticated discovery of fixed Execution connection")
            # Attempt actual admin requests before any body reaches upstream.
            # Use synthetic values; no network destinations or real keys.
            original = json.dumps(await Config.get("machines.connections"), sort_keys=True)
            original_tools = json.dumps(await Config.get("tool_server.connections"), sort_keys=True)
            deny = [
                ("POST", "/api/v1/machines/ssh/keypair"),
                ("POST", "/api/v1/machines/ssh/probe"),
                ("POST", "/api/v1/machines/ssh/authorize"),
                ("POST", "/api/v1/machines/ssh"),
                ("GET", "/api/v1/machines/local"),
                ("POST", "/api/v1/machines/local"),
                ("POST", "/api/v1/machines/managed/fake/upgrade"),
                ("POST", "/api/v1/machines/managed/fake/install"),
                ("POST", "/api/v1/machines/managed/fake/configure"),
                ("POST", "/api/v1/machines/managed/fake/restart"),
                ("GET", "/api/v1/machines/managed/fake/logs"),
                ("DELETE", "/api/v1/machines/managed/fake"),
                ("POST", "/api/v1/machines/other/execute"),
                ("POST", "/api/v1/configs/machines"),
                ("POST", "/api/v1/configs/machines/verify"),
                ("POST", "/api/v1/configs/tool_servers"),
                ("POST", "/api/v1/configs/tool_servers/verify"),
                ("POST", "/api/v1/configs/connections"),
                ("POST", "/api/v1/configs/import"),
                ("GET", "/api/v1/configs/export"),
                ("GET", "/api/v1/configs/machines"),
                ("GET", "/api/v1/configs/tool_servers"),
                ("GET", "/api/v1/configs/namespace/machines"),
                ("POST", "/api/v1/configs/oauth/clients/register"),
                ("GET", "/api/v1/tether/"),
                ("POST", "/api/v1/configs/machines/"),
            ]
            for method, path in deny:
                async with client.request(method, base + path, headers=headers,
                                          json={} if method == "POST" else None,
                                          allow_redirects=False) as response:
                    assert response.status == 403, (method, path, response.status)
                    assert (await response.json())["detail"] == "AI-contained: operator-managed endpoint blocked", (method, path)
            assert json.dumps(await Config.get("machines.connections"), sort_keys=True) == original
            assert json.dumps(await Config.get("tool_server.connections"), sort_keys=True) == original_tools
            print(f"PASS {len(deny)} protected administrator routes denied; connections unchanged")
            try:
                async with client.ws_connect(base + "/api/v1/machines/other/events", headers=headers):
                    raise AssertionError("Unexpected machine WebSocket accepted")
            except aiohttp.WSServerHandshakeError as exc:
                assert exc.status == 403, exc.status
            print("PASS unconfigured machine WebSocket denied")

            async with client.get(base + "/api/config", headers=headers) as response:
                assert response.status == 200, response.status
                features = (await response.json())["features"]
            assert features["enable_tool_servers"] is True
            assert features["enable_machines"] is True
            assert features["enable_tools"] is False
            assert features["enable_functions"] is False
            print("PASS WebUI machine feature enabled; custom tools/functions disabled")
            async with client.post(base + "/api/v1/machines/" + machine_id + "/execute?wait=5",
                                   headers=headers,
                                   json={"command": "printf M2_NATIVE_PROXY_OK"}) as response:
                assert response.status == 200, response.status
                result = await response.json()
            assert result["exit_code"] == 0 and "M2_NATIVE_PROXY_OK" in str(result["output"])
            print("PASS native WebUI authenticated machine proxy")
            machine_base = base + "/api/v1/machines/" + machine_id
            blocked_paths = [
                ("GET", "/files/display"), ("GET", "/files/view?path=test.html&preview=true"),
                ("GET", "/files/serve/example.html"), ("POST", "/files/preview"),
                ("GET", "/api/terminals/user/output"), ("POST", "/api/terminals/user/input"),
                ("POST", "/api/terminals"), ("GET", "/ports"), ("GET", "/proxy/1234/"),
                ("GET", "/system"), ("GET", "/openapi.json"), ("GET", "/agents"),
                ("DELETE", "/files/read"), ("POST", "/health"),
                ("GET", "/chats/test/files/display"), ("GET", "/unknown"),
            ]
            for method, path in blocked_paths:
                async with client.request(method, machine_base + path, headers=headers,
                                          allow_redirects=False) as response:
                    assert response.status == 403, (method, path, response.status)
                    assert (await response.json())["detail"] == "AI-contained: operator-managed endpoint blocked"
            for path in ("/api/terminals/example", "/desktop/stream", "/browser/view/example"):
                try:
                    async with client.ws_connect(machine_base + path, headers=headers):
                        raise AssertionError("Unexpected WebSocket accepted")
                except aiohttp.WSServerHandshakeError as exc:
                    assert exc.status == 403, exc.status
            print("PASS fixed-machine unreviewed HTTP and WebSocket routes denied")
            async with client.post(machine_base + "/files/write", headers=headers,
                                   json={"path": "m2-api-test.txt", "content": "M2_FILE_OK"}) as response:
                assert response.status == 200, response.status
            async with client.get(machine_base + "/files/read", headers=headers,
                                  params={"path": "m2-api-test.txt"}) as response:
                assert response.status == 200, response.status
                assert "M2_FILE_OK" in await response.text()
            async with client.get(machine_base + "/files/cwd", headers=headers) as response:
                assert response.status == 200, response.status
                assert "cwd" in await response.json()
            print("PASS permitted file write, read and working directory through native proxy")
            # Synthetic active content is never rendered in the WebUI origin.
            payload = b"<html><script>window.syntheticTest = true;</script></html>"
            form = aiohttp.FormData()
            form.add_field("file", payload, filename="m2-artifact.html", content_type="text/html")
            async with client.post(machine_base + "/files/upload", headers=headers,
                                   params={"directory": "."}, data=form) as response:
                assert response.status == 200, response.status
                saved = await response.json()
            assert saved["size"] == len(payload)
            async with client.get(machine_base + "/files/view", headers=headers,
                                  params={"path": saved["path"]}) as response:
                assert response.status == 200, response.status
                assert response.headers["Content-Type"] == "application/octet-stream"
                assert response.headers["Content-Disposition"].startswith("attachment;")
                assert "m2-artifact.html" in response.headers["Content-Disposition"]
                assert response.headers["X-Content-Type-Options"] == "nosniff"
                assert "sandbox" in response.headers["Content-Security-Policy"]
                assert await response.read() == payload
            print("PASS multipart upload and byte-exact forced attachment download")
            # Exercise the real outer guard without sending a large body:
            # lower only the disposable test's transfer limit temporarily.
            import execution_limits
            previous_limit = execution_limits.TRANSFER_LIMIT
            execution_limits.TRANSFER_LIMIT = 1024
            try:
                oversized = aiohttp.FormData()
                oversized.add_field("file", b"x" * 2048, filename="m2-oversized.bin")
                async with client.post(machine_base + "/files/upload", headers=headers,
                                       params={"directory": "."}, data=oversized) as response:
                    assert response.status == 413, response.status
                async def chunks():
                    yield b"synthetic"
                async with client.post(machine_base + "/files/write", headers=headers,
                                       data=chunks()) as response:
                    assert response.status == 411, response.status
            finally:
                execution_limits.TRANSFER_LIMIT = previous_limit
            print("PASS oversized upload and unknown-length request rejected")


            # First-message authentication remains in the upstream proxy.
            async with client.ws_connect(machine_base + "/events") as ws:
                await ws.send_json({"type": "auth", "token": "invalid"})
                message = await ws.receive(timeout=10)
                assert message.type == aiohttp.WSMsgType.CLOSE and message.data == 4001, message
            async with client.ws_connect(machine_base + "/events") as ws:
                await ws.send_json({"type": "auth", "token": auth["token"]})
                await ws.send_json({"type": "subscribe", "path": "."})
                for _ in range(20):
                    message = await ws.receive(timeout=10)
                    assert message.type == aiohttp.WSMsgType.TEXT, message
                    if json.loads(message.data).get("type") == "fs:ready":
                        break
                else:
                    raise AssertionError("No filesystem readiness event")
            print("PASS native WebUI event WebSocket authentication and subscription")

            # Exercise the exact native server-side tool loader and callable without
            # requiring a model, inference network, or real chat database.
            user = await Users.get_user_by_id(auth["id"])
            assert user is not None and user.role == "admin"
            request = Request({
                "type": "http", "http_version": "1.1", "method": "POST",
                "scheme": "http", "path": "/api/chat/completions",
                "headers": [(b"authorization", headers["Authorization"].encode())],
                "query_string": b"", "server": ("127.0.0.1", 18080),
                "client": ("127.0.0.1", 12345), "app": app,
            })
            assert len(await Config.get("machines.connections")) == 1
            discovered = await get_machines(request)
            assert [m["id"] for m in discovered] == [machine_id]
            loaded = await get_machine_tools(request, machine_id, user, {"__metadata__": {}})
            tools, _ = loaded
            assert set(tools) == EXPECTED, sorted(tools)
            assert not set(tools) & DEFERRED
            print("PASS native WebUI discovers exactly 13 reviewed tools")
            # Open Terminal returns immediately if wait is omitted (unless a
            # server-side default is configured). Explicitly request completion.
            result = await tools["run_command"]["callable"](command="printf M2_NATIVE_TOOL_OK", wait=5)
            output = result[0] if isinstance(result, tuple) else result
            assert isinstance(output, dict), type(output).__name__
            assert output.get("exit_code") == 0 and "M2_NATIVE_TOOL_OK" in str(output.get("output")), output
            print("PASS native WebUI run_command callable with explicit wait")
            # Also verify asynchronous execution through the native status tool.
            assert "get_process_status" in tools
            result = await tools["run_command"]["callable"](command="sleep 1; printf M2_NATIVE_ASYNC_OK")
            output = result[0] if isinstance(result, tuple) else result
            assert isinstance(output, dict) and isinstance(output.get("id"), str), output
            process_id = output["id"]
            result = await tools["get_process_status"]["callable"](process_id=process_id, wait=5, offset=0)
            output = result[0] if isinstance(result, tuple) else result
            assert isinstance(output, dict), type(output).__name__
            assert output.get("exit_code") == 0 and "M2_NATIVE_ASYNC_OK" in str(output.get("output")), output
            print("PASS native WebUI asynchronous command and status callable")
    finally:
        try:
            if server is not None:
                server.should_exit = True
            if task is not None:
                try:
                    await asyncio.wait_for(task, 25)
                except asyncio.TimeoutError:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        finally:
            relay.terminate()
            try:
                relay.wait(timeout=5)
            except subprocess.TimeoutExpired:
                relay.kill()
                relay.wait()

asyncio.run(main())
PY
unset OPEN_TERMINAL_API_KEY
echo 'Disposable native WebUI integration smoke passed; no production data modified.'
