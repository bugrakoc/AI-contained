# SPDX-License-Identifier: GPL-3.0-only
"""M3.4 v1 package request/lock review; deliberately no mutation authority."""
import hashlib
import json
from pathlib import Path
import re

from lifecycle import adoption_preview, core_build

Error = core_build.BuildError
MAX_INPUT = 64 * 1024
MAX_REQUESTS = 32
MAX_LOCK = 256
NAME = {
    "python": re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*", re.ASCII),
    "apt": re.compile(r"[a-z0-9][a-z0-9+.-]+", re.ASCII),
}
VERSION = {
    "python": re.compile(r"[0-9][A-Za-z0-9.!+_-]*", re.ASCII),
    "apt": re.compile(r"[0-9][A-Za-z0-9.+:~_-]*", re.ASCII),
}
HASH = re.compile(r"[0-9a-f]{64}", re.ASCII)
SOURCES = {
    "python": "https://pypi.org/simple (binary wheels only)",
    "apt": "Reviewed Debian base sources; signed metadata; exact versions",
}


def fail(message):
    # Never interpolate untrusted values into diagnostics.
    raise Error(message)


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            fail("Duplicate JSON field")
        out[key] = value
    return out


def decode(stream):
    raw = stream.read(MAX_INPUT + 1)
    if not raw or len(raw) > MAX_INPUT:
        fail("Missing or oversized package JSON")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                           parse_constant=lambda _: fail("Invalid JSON constant"))
        pending = [(value, 0)]
        while pending:
            node, depth = pending.pop()
            if depth > 16:
                fail("Package JSON nesting exceeds limit")
            if type(node) is dict:
                pending.extend((child, depth + 1) for child in node.values())
            elif type(node) is list:
                pending.extend((child, depth + 1) for child in node)
        return value
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        if isinstance(error, Error):
            raise
        fail("Invalid package JSON")


def fields(value, keys):
    if type(value) is not dict or set(value) != set(keys):
        fail("Unexpected or missing package JSON fields")


def schema(value):
    if type(value) is not int or value != 1:
        fail("Unsupported package schema")


def ecosystem(value):
    if type(value) is not str or value not in NAME:
        fail("Unsupported package ecosystem")
    return value


def name(value, kind):
    if type(value) is not str or not 1 <= len(value) <= 128 or not NAME[kind].fullmatch(value):
        fail("Invalid package name")
    return re.sub(r"[-_.]+", "-", value) if kind == "python" else value


def version(value, kind):
    if type(value) is not str or not 1 <= len(value) <= 128 or not VERSION[kind].fullmatch(value):
        fail("Invalid exact package version")
    return value


def request(value):
    fields(value, ("schema", "ecosystem", "packages"))
    schema(value["schema"])
    kind = ecosystem(value["ecosystem"])
    rows = value["packages"]
    if type(rows) is not list or not 1 <= len(rows) <= MAX_REQUESTS:
        fail("Invalid package request count")
    normalized = {}
    for row in rows:
        fields(row, ("name", "version"))
        key = name(row["name"], kind)
        if key in normalized:
            fail("Duplicate package name")
        normalized[key] = None if row["version"] is None else version(row["version"], kind)
    return {"schema": 1, "ecosystem": kind,
            "packages": [{"name": key, "version": val} for key, val in sorted(normalized.items())]}


def review_lock(value, requested):
    kind = requested["ecosystem"]
    if type(value) is not list or not 1 <= len(value) <= MAX_LOCK:
        fail("Invalid resolved lock count")
    normalized = {}
    hashes = set()
    for row in value:
        fields(row, ("name", "version", "sha256"))
        key = name(row["name"], kind)
        ver = version(row["version"], kind)
        digest = row["sha256"]
        if type(digest) is not str or not HASH.fullmatch(digest):
            fail("Invalid artifact digest")
        if key in normalized or digest in hashes:
            fail("Duplicate lock package or artifact")
        normalized[key] = {"name": key, "version": ver, "sha256": digest}
        hashes.add(digest)
    for row in requested["packages"]:
        locked = normalized.get(row["name"])
        if locked is None or (row["version"] is not None and locked["version"] != row["version"]):
            fail("Requested package missing or version differs from lock")
    return [normalized[key] for key in sorted(normalized)]


def parse_review(value):
    fields(value, ("schema", "request", "lock"))
    schema(value["schema"])
    requested = request(value["request"])
    return requested, review_lock(value["lock"], requested)


def request_report(value):
    normalized = request(value)
    return {"schema": 1, "kind": "untrusted-package-request",
            "request": normalized, "request_sha256": core_build.canonical(normalized),
            "read_only": True, "acquisition_authorized": False,
            "build_authorized": False, "activation_authorized": False}


def source_hashes():
    root = Path(__file__).resolve().parent.parent
    return {path: hashlib.sha256((root / path).read_bytes()).hexdigest()
            for path in ("ai-contained", "lifecycle/package_review.py",
                         "lifecycle/build_evidence.py", "lifecycle/core_build.py")}


def plan_report(value, evidence, *, inputs=source_hashes):
    requested, locked = parse_review(value)
    expected_image, expected_plan = adoption_preview.REVIEWED["execution"]
    if not isinstance(evidence, dict) or evidence.get("local_reviewed_build_evidence_matches") is not True:
        fail("Reviewed local Execution evidence required")
    component = evidence.get("components", {}).get("execution", {})
    if (component.get("image_id"), component.get("plan_sha256"), component.get("platform")) != (
            expected_image, expected_plan, "linux/amd64"):
        fail("Execution base differs from reviewed identity")
    plan = {
        "schema": 1, "operation": "package-lock-review",
        "request": requested, "lock": locked,
        "base": {"image_id": expected_image, "plan_sha256": expected_plan, "platform": "linux/amd64"},
        "base_evidence_sha256": core_build.canonical(evidence),
        "inputs": inputs(), "source_policy": SOURCES[requested["ecosystem"]],
        "dependency_resolution_verified": False, "artifact_bytes_verified": False,
        "expected_effects": "Requested additions only; no upgrades or removals intended",
        "read_only": True, "acquisition_authorized": False,
        "build_authorized": False, "activation_authorized": False,
    }
    plan["plan_sha256"] = core_build.canonical(plan)
    return plan
