# SPDX-License-Identifier: GPL-3.0-only
"""Strict release metadata; review only, never pull, publish or attest.

A digest obtained from an independently trusted source is required for
review. A checksum is not a signature or evidence of publisher identity.
"""
import argparse
import json
from pathlib import Path
import re

from lifecycle import artifacts, core_build, migration_registry as reg, preview

Error = core_build.BuildError
REPOSITORY = "bugrakoc/AI-contained"
REGISTRY = "ghcr.io/bugrakoc/ai-contained-"
VERSION = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-rc\.[1-9][0-9]*)?")
COMMIT = re.compile(r"[0-9a-f]{40}")
LIMIT = 1024 * 1024


def validate(value):
    if (not isinstance(value, dict)
            or set(value) != {"schema", "repository", "version", "source_commit", "platform", "components"}
            or type(value["schema"]) is not int or value["schema"] != 1
            or value["repository"] != REPOSITORY or value["platform"] != "linux/amd64"
            or not isinstance(value["version"], str) or not VERSION.fullmatch(value["version"])
            or not isinstance(value["source_commit"], str) or not COMMIT.fullmatch(value["source_commit"])):
        raise Error("Invalid release manifest identity")
    rows = value["components"]
    if not isinstance(rows, dict) or set(rows) != set(preview.COMPONENTS):
        raise Error("Release requires exactly three components")
    ids, digests = set(), set()
    for component in preview.COMPONENTS:
        row = rows[component]
        if not isinstance(row, dict) or set(row) != {"reference", "build_record"}:
            raise Error("Invalid release component")
        ref = row["reference"]
        prefix = REGISTRY + component + "@sha256:"
        if not isinstance(ref, str) or not ref.startswith(prefix) or not reg.valid_digest(ref[len(prefix):]):
            raise Error("Release reference must use the exact component registry and digest")
        actual, image = artifacts.validate_record_metadata(row["build_record"])
        if row["build_record"]["plan"].get("experimental") is not None:
            raise Error("Experimental images are not release artifacts")
        if actual != component or image in ids or ref[len(prefix):] in digests:
            raise Error("Release component mismatch or duplicate image")
        ids.add(image)
        digests.add(ref[len(prefix):])
    return value


def assemble(version, commit, components):
    return validate({"schema": 1, "repository": REPOSITORY, "version": version,
                     "source_commit": commit, "platform": "linux/amd64",
                     "components": components})


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Error("Duplicate release manifest key")
        result[key] = value
    return result


def decode(raw, expected_sha256):
    if not reg.valid_digest(expected_sha256) or not raw or len(raw) > LIMIT:
        raise Error("Expected trusted SHA-256 and bounded release manifest")
    if preview.digest(raw) != expected_sha256:
        raise Error("Release manifest checksum differs")
    def reject_constant(_):
        raise Error("Invalid JSON constant")
    try:
        return validate(json.loads(raw, object_pairs_hook=no_duplicates,
                                   parse_constant=reject_constant))
    except (TypeError, KeyError, ValueError, UnicodeError, RecursionError) as exc:
        raise Error("Invalid release manifest: " + str(exc)) from None


def review(raw, expected_sha256):
    value = decode(raw, expected_sha256)
    return {"schema": 1, "operation": "release-manifest-review",
            "version": value["version"], "source_commit": value["source_commit"],
            "manifest_sha256": expected_sha256, "platform": value["platform"],
            "images": {component: {
                "reference": row["reference"],
                "image_id": row["build_record"]["output_image_id"],
                "build_plan_sha256": row["build_record"]["plan"]["plan_sha256"]}
                for component, row in value["components"].items()},
            "checksum_verified": True, "publisher_identity_verified": False,
            "independent_attestation_verified": False, "downloads_authorized": False,
            "deployment_authorized": False, "read_only": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--sha256", required=True, help="Digest from a separately trusted source")
    args = parser.parse_args()
    try:
        with args.manifest.open("rb") as stream:
            raw = stream.read(LIMIT + 1)
        print(json.dumps(review(raw, args.sha256), sort_keys=True, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, "Release review failed: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
