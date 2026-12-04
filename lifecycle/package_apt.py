# SPDX-License-Identifier: GPL-3.0-only
"""APT v1 exact additions and archive inventory foundation.

No network, installation, or deployment authority. Python v1 plans and
historical build modules remain independent of this implementation.
"""
import re

from lifecycle import core_build, execution_build, package_review

Error = core_build.BuildError
MAX_BYTES = 2 * 1024**3
# Deliberately conservative subset of Debian names/versions. In particular,
# reject trailing +/- (APT selection syntax), architecture qualifiers,
# shell syntax and paths rather than relying on apt-get argument parsing.
NAME = re.compile(r"[a-z0-9][a-z0-9+.-]*[a-z0-9]", re.ASCII)
VERSION = re.compile(r"(?:[0-9]+:)?[0-9][A-Za-z0-9.+~:-]*", re.ASCII)
FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+%~-]{0,239}\.deb", re.ASCII)


def exact_rows(value):
    requested, rows = package_review.parse_review(value)
    if requested["ecosystem"] != "apt":
        raise Error("Expected APT package review")
    for row in rows:
        if (not NAME.fullmatch(row["name"])
                or not VERSION.fullmatch(row["version"])
                or row["version"].endswith(("+", "-"))
                or row["version"].count(":") > 1):
            raise Error("Unsupported APT exact package syntax")
    return rows


def lock_bytes(rows):
    return "".join(row["name"] + "=" + row["version"] + "\n" for row in rows).encode("ascii")


def verify_changes(before, after, rows):
    """Compare installed name/version maps; upgrades and removals forbidden."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise Error("Invalid APT inventory")
    expected = {row["name"]: row["version"] for row in rows}
    if before.keys() & expected.keys():
        raise Error("APT lock attempts to replace an installed package")
    if after != {**before, **expected}:
        raise Error("APT installed inventory differs from approved additions")


def verify_archives(directory, rows):
    """Byte-level verification; package metadata and signed index checks separate."""
    execution_build.directory(directory)
    paths = sorted(directory.iterdir())
    expected = {row["sha256"] for row in rows}
    if len(paths) != len(rows) or len(expected) != len(rows):
        raise Error("APT archive count or lock identity mismatch")
    archives = {}
    total = 0
    for path in paths:
        if not FILENAME.fullmatch(path.name):
            raise Error("Unexpected APT archive filename")
        digest, size = execution_build.archive_digest(path, MAX_BYTES - total)
        archives[path.name] = {"sha256": digest, "bytes": size}
        total += size
    if {row["sha256"] for row in archives.values()} != expected:
        raise Error("APT archive bytes differ from reviewed lock")
    return {"debs": archives, "archive_bytes": total}
