# SPDX-License-Identifier: GPL-3.0-only
"""Outer ASGI guard for the pinned, single-machine WebUI profile.

First-layer HTTP/WS route policy; not an outbound request or sandbox policy.
Retain upstream authentication for all admitted requests.
"""
import json
from execution_paths import allowed_http, allowed_ws, machine_proxy_path
from execution_response_policy import download_request_ok, filter_machine_response
from execution_limits import MAX_TRANSFERS, TRANSFER_PATHS, request_rejection

MACHINE_ID = "ai-contained-execution"
MACHINES = "/api/v1/machines"
CONFIGS = "/api/v1/configs"
TETHER = "/api/v1/tether"
# These endpoints can mutate destinations, initiate outbound connections,
# register OAuth clients, expose operator-managed secrets, or import config.
CONFIG_BLOCKED = frozenset({
    "machines", "tool_servers", "connections", "import", "export",
    "namespace", "oauth",
})
DENIAL = json.dumps({"detail": "AI-contained: operator-managed endpoint blocked"}).encode()


def within(path, prefix):
    return path == prefix or path.startswith(prefix + "/")


def blocked(scope, *, execution_enabled=True):
    kind = scope.get("type")
    if kind not in {"http", "websocket"}:
        return False
    path = scope["path"]
    if within(path, TETHER):
        return True
    if within(path, CONFIGS):
        # Deliberately deny writes across this namespace in the initial
        # restricted profile. Read access is also denied to protected sections.
        if kind != "http" or scope.get("method") not in {"GET", "HEAD", "OPTIONS"}:
            return True
        section = path[len(CONFIGS):].lstrip("/").split("/", 1)[0]
        return section in CONFIG_BLOCKED
    if within(path, MACHINES):
        suffix = path[len(MACHINES):]
        if suffix in {"", "/"}:
            return kind != "http" or scope.get("method") not in {"GET", "HEAD", "OPTIONS"}
        if not execution_enabled:
            return True
        parts = suffix[1:].split("/")
        if parts[0] != MACHINE_ID:
            return True
        # Reject ambiguous proxy paths rather than rely on downstream URL
        # normalization. Normal trailing slashes are preserved.
        if any(part in {".", ".."} for part in parts) or any(
            char in suffix for char in ("\\", "%", "\r", "\n", "\t", "\x00")
        ) or "//" in suffix:
            return True
        path = machine_proxy_path(parts[1:])
        if path is None:
            return True
        if kind == "websocket":
            return not allowed_ws(path) or parts[1] == "chats"
        if path == "/files/view" and not download_request_ok(scope):
            return True
        return not allowed_http(scope.get("method"), path)
    return False


class ExecutionRouteGuard:
    def __init__(self, app, *, execution_enabled=True):
        self.app = app
        self.execution_enabled = execution_enabled
        self.active_transfers = 0

    async def __call__(self, scope, receive, send):
        if not blocked(scope, execution_enabled=self.execution_enabled):
            prefix = MACHINES + "/" + MACHINE_ID + "/"
            if scope["type"] == "http" and scope["path"].startswith(prefix):
                path = machine_proxy_path(scope["path"][len(prefix):].split("/"))
                status = request_rejection(scope, path)
                transfer = path in TRANSFER_PATHS
                if status is None and transfer and self.active_transfers >= MAX_TRANSFERS:
                    status = 429
                if status is not None:
                    body = b'{"detail":"AI-contained: machine request resource policy rejected"}'
                    await send({"type": "http.response.start", "status": status,
                                "headers": [(b"content-type", b"application/json"),
                                            (b"content-length", str(len(body)).encode()),
                                            (b"cache-control", b"no-store")]})
                    await send({"type": "http.response.body", "body": body})
                    return
                send = filter_machine_response(scope, path, send)
                if transfer:
                    self.active_transfers += 1
                try:
                    await self.app(scope, receive, send)
                finally:
                    if transfer:
                        self.active_transfers -= 1
                return
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await send({
            "type": "http.response.start",
            "status": 403,
            "headers": [(b"content-type", b"application/json"),
                        (b"content-length", str(len(DENIAL)).encode()),
                        (b"cache-control", b"no-store")],
        })
        await send({"type": "http.response.body", "body": DENIAL})
