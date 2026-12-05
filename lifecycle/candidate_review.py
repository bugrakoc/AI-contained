# SPDX-License-Identifier: GPL-3.0-only
"""M3.6 first checkpoint: local candidate review, never activation.

Receipts, labels and immutable image IDs are local evidence, not independent
attestation, runtime confinement proof or permission to replace a deployment.
Caller holds the canonical lifecycle lock for the entire observation.
"""
from lifecycle import cache_inventory, cache_ownership, core_build, preview
from lifecycle import package_operations, package_state, adoption_preview

Error = core_build.BuildError


def inspect_candidate(slot, operations, podman, base_config):
    image = slot["image_id"]
    tag = slot["candidate"]
    plan = slot["build_plan_sha256"]
    owners = [op for op in operations if op["kind"].endswith("-build")
              and op["phase"] == "published" and
              (op["slot"] == slot["id"] or op["image_id"] == image or
               op["candidate"] == tag)]
    if len(owners) > 1:
        raise Error("Ambiguous candidate ownership")
    owner = owners[0] if owners else None
    if owner is not None and (owner["slot"], owner["image_id"], owner["candidate"],
                              owner["plan_sha256"], owner["kind"]) != (
            slot["id"], image, tag, plan, slot["kind"] + "-build"):
        raise Error("Candidate ownership record differs")
    if owner is None and slot["retention"] == "managed-v1":
        raise Error("Managed candidate lacks published ownership record")

    def snapshot():
        by_id = core_build.image_info(podman, image)
        by_tag = core_build.image_info(podman, tag)
        if (by_id != by_tag or
                (preview.normalize_id(by_id["id"]), by_id["os"], by_id["arch"])
                != (image, "linux", "amd64")):
            raise Error("Candidate identity or platform differs")
        config, labels = package_operations.image_config(podman, image)
        if package_operations.image_config(podman, tag) != (config, labels):
            raise Error("Candidate tag configuration differs")
        if (config != base_config or labels.get("io.ai-contained.component") != "execution"
                or labels.get("io.ai-contained.package-plan") != plan):
            raise Error("Candidate configuration or provenance labels differ")
        if owner is not None and labels.get(cache_ownership.LABEL) != owner["id"]:
            raise Error("Candidate ownership label differs")
        return by_id, config, labels

    first = snapshot()
    if snapshot() != first:
        raise Error("Candidate observation changed")
    return "published-journal" if owner is not None else "historical-receipt-only"


def reviewed_base(podman):
    """Use the accepted immutable local Execution ID, not historical Git reconstruction."""
    image, plan = adoption_preview.REVIEWED["execution"]
    info = core_build.image_info(podman, image)
    config, labels = package_operations.image_config(podman, image)
    if ((preview.normalize_id(info["id"]), info["os"], info["arch"]) != (image, "linux", "amd64")
            or labels.get("io.ai-contained.component") != "execution"
            or labels.get("io.ai-contained.build-plan") != plan):
        raise Error("Accepted Execution base identity or labels differ")
    return image, config


def report(root, legacy_root, observed, query, podman,
           *, inventory=cache_inventory.inventory, base_review=reviewed_base, active_image=None):
    # Candidate listing is metadata/image review, not cache deletion.
    cache = inventory(root, legacy_root, receipt_only=True)
    result = {"schema": 1, "operation": "candidate-review",
              "read_only": True, "activation_authorized": False,
              "independent_attestation": False, "runtime_validated": False,
              "scope": "Local receipt, image identity and inherited configuration review only",
              "deployment_state": None, "transaction": None,
              "candidates": [], "blockers": list(cache["blockers"])}
    try:
        base, base_config = base_review(podman)
        state = package_state.verify(observed, query, podman, base if active_image is None else active_image(base))
    except Exception:
        result["blockers"].append("Reviewed base or deployment prerequisites could not be verified")
        return result
    result["deployment_state"] = state
    if "installation" in observed:
        result["installation"] = observed["installation"]
    else:
        result["transaction"] = observed["transaction"]["reference"]
    for slot in cache["slots"]:
        if slot.get("build_record") != "verified" or slot.get("installation") != observed.get("installation"):
            continue
        row = {"slot": slot["id"], "ecosystem": slot["kind"],
               "image_id": slot["image_id"], "candidate": slot["candidate"],
               "build_plan_sha256": slot["build_plan_sha256"],
               "bundle_integrity": slot["bundle_integrity"],
               "image_review": "blocked", "ownership": None,
               "runtime_validated": False, "activation_authorized": False}
        try:
            row["ownership"] = inspect_candidate(slot, cache["operations"], podman, base_config)
            row["image_review"] = "local-identity-and-config-verified"
        except Exception:
            result["blockers"].append("Candidate image or ownership verification failed: " + slot["id"])
        result["candidates"].append(row)
    if package_operations.image_config(podman, base)[0] != base_config:
        raise Error("Reviewed base configuration changed during review")
    # Even an empty, blocker-free report is not an activation plan.
    return result
