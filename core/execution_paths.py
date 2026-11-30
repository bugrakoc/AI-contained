# SPDX-License-Identifier: GPL-3.0-only
"""Default-deny machine API paths, independent of advertised tool discovery."""
import re

# Exact method/template pairs from the reviewed 13-tool profile.
TOOL_ROUTES = frozenset({
    ("GET", "/execute"), ("POST", "/execute"),
    ("DELETE", "/execute/{process_id}"),
    ("POST", "/execute/{process_id}/input"),
    ("GET", "/execute/{process_id}/status"),
    ("GET", "/files/list"), ("GET", "/files/read"),
    ("POST", "/files/write"), ("POST", "/files/replace"),
    ("GET", "/files/glob"), ("GET", "/files/grep"),
    ("GET", "/files/matches"), ("GET", "/files/search"),
})
SUPPORT_ROUTES = frozenset({
    ("GET", "/health"), ("GET", "/api/config"),
    ("GET", "/files/cwd"), ("POST", "/files/cwd"),
    ("POST", "/files/upload"), ("GET", "/files/view"),
})
PROCESS_ID = r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}"
PROCESS_PATH = re.compile(r"/execute/(" + PROCESS_ID + r")(?P<suffix>/input|/status)?")
CHAT_ID = re.compile(r"[A-Za-z0-9:_-]{1,200}")


def template(path):
    match = PROCESS_PATH.fullmatch(path)
    if match:
        return "/execute/{process_id}" + (match["suffix"] or "")
    return path


def allowed_http(method, path, *, internal=False):
    if any(char in path for char in ("%", "\\", "{", "}")):
        return False
    route = (method, template(path))
    return route in TOOL_ROUTES or route in SUPPORT_ROUTES or (
        internal and route == ("GET", "/openapi.json")
    )


def allowed_ws(path):
    return path in {"/events", "/execute"} or (
        PROCESS_PATH.fullmatch(path) is not None
        and path.endswith("/status")
    )


def machine_proxy_path(parts):
    # Native WebUI has both direct and chat-scoped proxy paths.
    if parts and parts[0] == "chats":
        if len(parts) < 3 or not CHAT_ID.fullmatch(parts[1]):
            return None
        parts = parts[2:]
    if not parts:
        return None
    return "/" + "/".join(parts)
