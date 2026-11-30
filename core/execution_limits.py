# SPDX-License-Identifier: GPL-3.0-only
"""Conservative per-message limits for the pinned machine integration."""
MIB = 1024 * 1024
REQUEST_LIMIT = 8 * MIB
RESPONSE_LIMIT = 16 * MIB
TRANSFER_LIMIT = 64 * MIB
MAX_TRANSFERS = 4
TRANSFER_PATHS = frozenset({"/files/upload", "/files/view"})


def declared_length(values):
    if len(values) != 1:
        return None
    value = values[0]
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="replace")
    if not value.isascii() or not value.isdecimal() or len(value) > 12:
        return None
    return int(value)


def request_rejection(scope, path):
    headers = scope.get("headers", [])
    if any(k.lower() == b"transfer-encoding" for k, v in headers):
        return 411
    encodings = [v.lower() for k, v in headers if k.lower() == b"content-encoding"]
    if encodings and encodings != [b"identity"]:
        return 415
    lengths = [v for k, v in headers if k.lower() == b"content-length"]
    if not lengths:
        return 411 if scope["method"] == "POST" else None
    length = declared_length(lengths)
    if length is None:
        return 400
    if length > (TRANSFER_LIMIT if path == "/files/upload" else REQUEST_LIMIT):
        return 413
    return None


def response_rejection(response, path):
    # The HTTP parser enforces framing. Do not accept unknown-length or
    # compressed HTTP bodies, which could bypass a declared-size bound.
    if response.status == 101:
        return None if response.url.scheme == "ws" else "unexpected upgrade"
    if response.headers.getall("Transfer-Encoding", []):
        return "unknown-length machine response"
    encodings = response.headers.getall("Content-Encoding", [])
    if encodings and [v.lower() for v in encodings] != ["identity"]:
        return "encoded machine response"
    length = declared_length(response.headers.getall("Content-Length", []))
    if length is None:
        return "missing or invalid machine response length"
    limit = TRANSFER_LIMIT if path == "/files/view" and response.status == 200 else RESPONSE_LIMIT
    if length > limit:
        return "machine response exceeds size limit"
    return None
