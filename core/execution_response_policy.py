# SPDX-License-Identifier: GPL-3.0-only
"""Browser-facing response policy for fixed Execution proxy routes.

Never forward upstream cookies, redirects, or active media to the WebUI origin.
Download bytes are attachments; inline previews remain disabled.
"""
import json
import re
from urllib.parse import parse_qs, quote

SAFE_TYPES = frozenset({"application/json", "text/plain"})
RASTER_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"})
SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"cache-control", b"no-store"),
    (b"content-security-policy", b"default-src 'none'; sandbox; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"x-frame-options", b"DENY"),
]
DENIED_BODY = json.dumps({"detail": "AI-contained: unsafe machine response blocked"}).encode()


def query(scope):
    return parse_qs(scope.get("query_string", b"").decode("utf-8", errors="strict"),
                    keep_blank_values=True, max_num_fields=32)


def download_request_ok(scope):
    try:
        args = query(scope)
        return (
            set(args) <= {"path", "preview"}
            and len(args.get("path", [])) == 1
            and bool(args["path"][0])
            and args.get("preview", ["false"]) == ["false"]
        )
    except (ValueError, UnicodeError):
        return False


def download_filename(scope):
    name = query(scope)["path"][0].rsplit("/", 1)[-1]
    # Do not trust upstream Content-Disposition or permit path/control characters.
    name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", name)[:180]
    if name in {"", ".", ".."}:
        name = "artifact.bin"
    return ("attachment; filename=\"artifact.bin\"; filename*=UTF-8''" + quote(name, safe="")).encode("ascii")


async def send_denied(send):
    await send({"type": "http.response.start", "status": 502,
                "headers": SECURITY_HEADERS + [(b"content-type", b"application/json"),
                    (b"content-length", str(len(DENIED_BODY)).encode())]})
    await send({"type": "http.response.body", "body": DENIED_BODY})


def filter_machine_response(scope, path, send):
    """Filter headers before ASGI response start; discard rejected body chunks."""
    denied = False

    async def filtered(message):
        nonlocal denied
        if message["type"] == "http.response.start":
            status = message["status"]
            headers = message.get("headers", [])
            content_types = [v.decode("latin-1").split(";", 1)[0].strip().lower()
                             for k, v in headers if k.lower() == b"content-type"]
            media = content_types[0] if len(content_types) == 1 else None
            # An encoded body cannot safely be forwarded after rebuilding its
            # headers. Reject rather than strip the encoding and corrupt it.
            encodings = [v.strip().lower() for k, v in headers
                         if k.lower() == b"content-encoding"]
            if encodings and encodings != [b"identity"]:
                denied = True
            elif 300 <= status < 400 or status < 200:
                denied = True
            elif path == "/files/view" and status == 200:
                # Binary download only: ignore upstream MIME and filename.
                new_headers = SECURITY_HEADERS + [
                    (b"content-type", b"application/octet-stream"),
                    (b"content-disposition", download_filename(scope)),
                ]
            elif media in SAFE_TYPES or (path == "/files/read" and media in RASTER_TYPES):
                new_headers = SECURITY_HEADERS + [
                    (b"content-type", media.encode("ascii") +
                     (b"; charset=utf-8" if media == "text/plain" else b"")),
                ]
            else:
                denied = True
            if denied:
                await send_denied(send)
                return
            await send({**message, "headers": new_headers})
        elif not denied:
            await send(message)

    return filtered
