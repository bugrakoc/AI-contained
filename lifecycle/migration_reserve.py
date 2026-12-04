# SPDX-License-Identifier: GPL-3.0-only
"""Verified rollback reserve and isolated legacy mapping validation.

The reserve belongs to the completed controlled rehearsal. No restore or
live source replacement is needed to verify it. Once M3 can write, original
volumes must NOT be compared to pre-migration inventory for rollback.
"""
import json
from pathlib import Path
from lifecycle import migration_config as cfg, migration_recovery as rec
from lifecycle import migration_transaction as tx, migration_rollback as rollback
from lifecycle import migration_volume_backup as vol
from lifecycle import migration_staged_activation as activation
from lifecycle import install_checks, adoption_preview as adoption

Error = cfg.Error
REVIEWED_REHEARSAL = "8f430643dbf72a4731ca62be061e62f392eb78e09a24ee9b857d5861977cf86c"
DIRECTORY = "rollback-58637acf8492d712228e7e3b"


def read_reserve(root, preparation):
    directory = cfg.safe_dir(root / DIRECTORY, private=True)
    intent = rec.read_json(directory / "intent.json")
    if (intent.get("operation") != "prepare-fresh-rollback-volumes"
            or intent.get("plan_sha256") != REVIEWED_REHEARSAL
            or tx.digest_record(intent) != REVIEWED_REHEARSAL
            or intent.get("rehearsal_only") is not True
            or intent.get("activation_sha256") is not None
            or intent.get("restore_authorized") is not False
            or intent.get("legacy_start_authorized") is not False
            or intent.get("originals_preserved") is not True
            or intent.get("preparation_sha256") != preparation["plan_sha256"]
            or intent.get("namespace_mapping_sha256") != preparation["namespace_mapping_sha256"]):
        raise Error("Reviewed rollback reserve intent mismatch")
    token = intent["rollback_identity"]
    basis = {key: intent[key] for key in ("preparation_sha256", "review_sha256", "activation_sha256")}
    if (token != cfg.core_build.canonical(basis) or DIRECTORY != "rollback-" + token[:24]
            or intent["fresh_volumes"] != rollback.volume_names(token)
            or set(intent["archive_receipts"]) != set(vol.KEYS)):
        raise Error("Rollback reserve identity mismatch")
    restored = {}
    for key in vol.KEYS:
        receipt = intent["archive_receipts"][key]
        if rec.read_json(root / "archives" / (key + ".json")) != receipt:
            raise Error("Reserve archive receipt drift")
        restored[key] = {"volume": intent["fresh_volumes"][key],
                         "inventory_sha256": receipt["inventory_sha256"]}
        if rec.read_json(directory / (key + ".json")) != restored[key]:
            raise Error("Reserve volume receipt drift")
    expected = {"schema": 1, "plan_sha256": REVIEWED_REHEARSAL,
                "restored": restored, "legacy_start_authorized": False,
                "originals_retained": True, "rehearsal_only": True}
    if rec.read_json(directory / "complete.json") != expected:
        raise Error("Reserve completion receipt mismatch")
    originals = {}
    for component, name in adoption.NAMES.items():
        rel = "containers/systemd/" + name + ".container"
        data, _ = cfg.read_file(root / "configuration/legacy" / rel, private=True)
        item = preparation["configuration"]["legacy"][rel]
        if cfg.preview.digest(data) != item["sha256"]:
            raise Error("Captured legacy source drift")
        originals[rel] = (data, int(item["mode"], 8))
    mapped = rollback.remap_sources(originals, intent["fresh_volumes"])
    if mapped != intent["mapped_legacy_sources"]:
        raise Error("Reserve mapping does not match captured original sources")
    for rel, item in mapped.items():
        data, mode = cfg.read_file(directory / Path(rel).name, private=True)
        if mode != 0o600 or data != item["content"].encode("utf-8"):
            raise Error("Private reserve mapping changed")
    names = {"intent.json", "complete.json"} | {key + ".json" for key in vol.KEYS}
    names |= {Path(rel).name for rel in mapped}
    if {p.name for p in directory.iterdir()} != names:
        raise Error("Unexpected rollback reserve directory entries")
    return intent, expected


def verify_reserve(root, preparation, podman, check):
    intent, complete = read_reserve(root, preparation)
    reserve_names = set(intent["fresh_volumes"].values())
    disposable = intent["verified_disposable_restores"]
    if (disposable != rec.read_json(root / "restore-receipt.json")
            or disposable.get("receipt_sha256") != activation.REVIEWED_RESTORE):
        raise Error("Independent disposable restore evidence changed")
    other_names = {item["volume"] for item in disposable["restored"].values()}
    if reserve_names & (other_names | set(adoption.VOLUMES.values())):
        raise Error("Rollback reserve overlaps protected volumes")
    def stable():
        if check() is not True or vol.namespace_digest(podman) != preparation["namespace_mapping_sha256"]:
            raise Error("Reserve verification quiescence or namespace changed")
        rollback.no_target_consumers(podman, reserve_names | other_names,
                                     preparation["approved_stopped_external_ids"])
    stable()
    paths = set()
    for key in vol.KEYS:
        stable()
        name = intent["fresh_volumes"][key]
        if podman("volume", "inspect", "--format",
                  '{{index .Labels "' + rollback.LABEL + '"}}', name) != intent["rollback_identity"]:
            raise Error("Reserve volume ownership changed: " + key)
        path, _ = vol.path_for(podman, name)
        if path in paths:
            raise Error("Duplicate reserve storage path")
        paths.add(path)
        receipt = intent["archive_receipts"][key]
        if vol.worker(podman, "verify", path, root / "archives" / (key + ".tar"), receipt) != {
                "inventory_sha256": receipt["inventory_sha256"]}:
            raise Error("Reserve data or archive changed: " + key)
    stable()
    if read_reserve(root, preparation) != (intent, complete):
        raise Error("Reserve receipts changed during verification")
    return {"rehearsal_sha256": REVIEWED_REHEARSAL, "reserve": complete["restored"],
            "mapped_source_hashes": {k: v["sha256"] for k, v in intent["mapped_legacy_sources"].items()},
            "all_reserve_inventories_verified": True, "originals_preserved": True,
            "legacy_start_authorized": False}


def generation_review(root, preparation):
    intent, _ = read_reserve(root, preparation)
    files = dict(intent["mapped_legacy_sources"])
    rel = "containers/systemd/ai-contained-m1.network"
    data, _ = cfg.read_file(root / "configuration/legacy" / rel, private=True)
    if cfg.preview.digest(data) != preparation["configuration"]["legacy"][rel]["sha256"]:
        raise Error("Captured retained network source changed")
    files[rel] = {"content": data.decode("utf-8")}
    expected = {name + ".service" for name in adoption.NAMES.values()} | {tx.KEEP}
    generated = install_checks.generator_check(files, expected=expected)
    if not generated["passed"]:
        raise Error("Mapped legacy Quadlet generation failed")
    return generated
