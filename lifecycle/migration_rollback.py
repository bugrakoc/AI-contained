# SPDX-License-Identifier: GPL-3.0-only
"""Rollback primitives for staged adoption.

No legacy startup or live configuration replacement in this module.
Mutation adapters are internal until activation/rollback are integrated.
Callers must hold the lifecycle lock and persist approval/intent before
stopping anything; restore targets must be newly created empty volumes.
"""
import json
import os
from pathlib import Path
from lifecycle import adoption_preview as adoption, backup_preview as bp
from lifecycle import migration_config as cfg, migration_guard as guard
from lifecycle import migration_transaction as tx, migration_recovery as rec
from lifecycle import migration_volume_backup as vol

Error = cfg.Error
LABEL = "io.ai-contained.migration-rollback"


def contain(config, command, observe, role=guard.verify, fence=guard.block_all):
    """Stop only the new deployment. Caller has recorded containment intent.

    A failed stop is never treated as quiescence; preserve pending journal,
    original volumes and backup evidence. No old-role permit is published.
    """
    if role(config) not in (None, "new"):
        raise Error("Refusing containment of a permitted legacy deployment")
    fence(config)
    if role(config) is not None:
        raise Error("Both roles must be fenced before stopping M3")
    command("stop", *tx.NEW)
    report = observe()
    if (role(config) is not None or report.get("quiescent") is not True
            or report.get("queued_units") != []
            or report.get("known_containers_present") != []
            or any(report["named_volume_consumer_counts"].values())):
        raise Error("Containment not verified; no rollback or restart authorized")
    return report


def volume_names(token):
    if not isinstance(token, str) or not tx.preview.ID.fullmatch(token):
        raise Error("Invalid rollback identity")
    return {key: "ai-contained-m3-rollback-" + token[:24] + "-" + key
            for key in vol.KEYS}


def remap_sources(original, names):
    """Amend only exact named-volume source fields in three legacy Quadlets.

    Keep the immutable old image, mount destination/options, secrets,
    security policy and every other byte. Read-only models stay in place.
    """
    if set(names) != set(vol.KEYS) or len(set(names.values())) != len(names):
        raise Error("Unexpected rollback volume mapping")
    if set(names.values()) & set(adoption.VOLUMES.values()):
        raise Error("Rollback target overlaps original volume")
    expected = {"containers/systemd/" + adoption.NAMES[c] + ".container": c
                for c in adoption.NAMES}
    if set(original) != set(expected):
        raise Error("Unexpected legacy rollback source inventory")
    result = {}
    seen = set()
    for rel, component in expected.items():
        raw, mode = original[rel]
        data = raw.decode("utf-8")
        for key, (dest, writable) in adoption.MOUNTS[component].items():
            old = "Volume=" + adoption.VOLUMES[key] + ":" + dest
            # Require exactly one whole source/destination directive, not
            # an arbitrary substring or occurrence in a comment/command.
            matches = [line for line in data.splitlines()
                       if line == old or line.startswith(old + ":")]
            if len(matches) != 1:
                raise Error("Unexpected legacy volume directive: " + key)
            if writable:
                line = matches[0]
                new = line.replace("Volume=" + adoption.VOLUMES[key] + ":",
                                   "Volume=" + names[key] + ":", 1)
                data = data.replace(line + "\n", new + "\n", 1)
                if new + "\n" not in data or line + "\n" in data:
                    raise Error("Legacy rollback source amendment failed")
                seen.add(key)
        result[rel] = {"content": data, "mode": format(mode, "04o"),
                       "sha256": cfg.preview.digest(data.encode("utf-8")),
                       "original_sha256": cfg.preview.digest(raw)}
    if seen != set(vol.KEYS):
        raise Error("Incomplete rollback volume mapping")
    return result


def plan(root, preparation, review, activation_sha=None):
    """Construct a private, exact recovery proposal from reviewed evidence.

    Before activation this is a rehearsal only, and never authorizes writes.
    The future post-activation coordinator supplies the actual activation
    intent digest, after containment and fresh receipt checks.
    """
    if (review.get("preparation_sha256") != preparation["plan_sha256"]
            or tx.digest_record(review) != review.get("plan_sha256")
            or review.get("backups", {}).get("all_originals_and_disposable_restores_verified") is not True):
        raise Error("Rollback basis not verified")
    basis = {"preparation_sha256": preparation["plan_sha256"],
             "review_sha256": review["plan_sha256"], "activation_sha256": activation_sha}
    token = cfg.core_build.canonical(basis)
    names = volume_names(token)
    source_files = {}
    for component, name in adoption.NAMES.items():
        rel = "containers/systemd/" + name + ".container"
        raw, _ = cfg.read_file(root / "configuration/legacy" / rel, private=True)
        original = preparation["configuration"]["legacy"][rel]
        if cfg.preview.digest(raw) != original["sha256"]:
            raise Error("Captured legacy source drift: " + rel)
        source_files[rel] = (raw, int(original["mode"], 8))
    mapped = remap_sources(source_files, names)
    receipts = review["backups"]["archive_receipts"]
    if set(receipts) != set(vol.KEYS):
        raise Error("Incomplete rollback archive set")
    result = {"schema": 1, "operation": "prepare-fresh-rollback-volumes",
              **basis, "rollback_identity": token, "namespace_mapping_sha256": preparation["namespace_mapping_sha256"],
              "fresh_volumes": names, "archive_receipts": receipts,
              "verified_disposable_restores": review["backups"]["restore_receipt"],
              "mapped_legacy_sources": mapped,
              "archive_logical_bytes": sum(x["logical_bytes"] for x in receipts.values()),
              "originals_preserved": True, "legacy_start_authorized": False,
              "restore_authorized": False, "rehearsal_only": activation_sha is None}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def restore_fresh(root, reviewed, answer, podman, check):
    """Internal approved restore adapter; no live source publication.

    Caller holds lock, revalidates plan and post-containment state, supplies
    narrowly scoped Podman adapter and check that verifies both role fences,
    original/configuration identity, absence of consumers and mapping.
    Original source data can differ from pre-migration backup; do not
    compare it to that backup or restore into it. Keep it in place.
    """
    if (reviewed.get("operation") != "prepare-fresh-rollback-volumes"
            or reviewed.get("rehearsal_only") is not False
            or reviewed.get("legacy_start_authorized") is not False
            or reviewed.get("restore_authorized") is not False
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "RESTORE-ROLLBACK " + reviewed["plan_sha256"]):
        raise Error("Fresh rollback restoration not authorized")
    token = reviewed["rollback_identity"]
    names = volume_names(token)
    if names != reviewed["fresh_volumes"]:
        raise Error("Rollback target identity mismatch")
    cfg.safe_dir(root, private=True)
    destination = root / ("rollback-" + token[:24])
    if os.path.lexists(destination):
        raise Error("Existing rollback preparation evidence")
    def quiet():
        if check() is not True or vol.namespace_digest(podman) != reviewed["namespace_mapping_sha256"]:
            raise Error("Rollback quiescence or mapping changed")
    quiet()
    existing = set(podman("volume", "ls", "--format", "{{.Name}}").splitlines())
    if existing & set(names.values()):
        raise Error("Fresh rollback volume collision")
    evidence = reviewed["verified_disposable_restores"]
    body = dict(evidence)
    digest = body.pop("receipt_sha256", None)
    if (digest != cfg.core_build.canonical(body)
            or evidence["transaction_sha256"] != reviewed["preparation_sha256"]
            or set(evidence["restored"]) != set(vol.KEYS)):
        raise Error("Original restoration receipt mismatch")
    # Verify every archive against the retained, separately tested restore
    # volume before creating any new volume. No original data comparison.
    for key in vol.KEYS:
        quiet()
        archive = root / "archives" / (key + ".tar")
        receipt = reviewed["archive_receipts"][key]
        if rec.read_json(root / "archives" / (key + ".json")) != receipt:
            raise Error("Backup receipt changed")
        item = evidence["restored"][key]
        expected_name = "ai-contained-m3-restore-" + reviewed["preparation_sha256"][:24] + "-" + key
        if item != {"volume": expected_name, "inventory_sha256": receipt["inventory_sha256"]}:
            raise Error("Disposable restore identity mismatch")
        if podman("volume", "inspect", "--format",
                  '{{index .Labels "' + vol.LABEL + '"}}', expected_name) != reviewed["preparation_sha256"]:
            raise Error("Disposable restore label mismatch")
        path, _ = vol.path_for(podman, expected_name)
        if vol.worker(podman, "verify", path, archive, receipt) != {"inventory_sha256": receipt["inventory_sha256"]}:
            raise Error("Verified backup or disposable restore changed")
    quiet()
    destination.mkdir(mode=0o700)
    cfg.sync_dir(root)
    cfg.write_exclusive(destination / "intent.json", json.dumps(reviewed, sort_keys=True).encode())
    restored = {}
    for key in vol.KEYS:
        quiet()
        name = names[key]
        if name in podman("volume", "ls", "--format", "{{.Name}}").splitlines():
            raise Error("Rollback volume appeared after approval")
        if podman("volume", "create", "--label", LABEL + "=" + token, name) != name:
            raise Error("Fresh rollback volume creation failed")
        if podman("volume", "inspect", "--format", '{{index .Labels "' + LABEL + '"}}', name) != token:
            raise Error("Rollback volume label mismatch")
        path, probe = vol.path_for(podman, name)
        protected = [vol.path_for(podman, n)[0] for n in adoption.VOLUMES.values()]
        protected += [vol.path_for(podman, evidence["restored"][k]["volume"])[0] for k in vol.KEYS]
        if any(path == p or path in p.parents or p in path.parents for p in protected):
            raise Error("Fresh rollback volume overlaps protected data")
        receipt = reviewed["archive_receipts"][key]
        if probe["available_bytes"] < receipt["logical_bytes"] + bp.RESERVE:
            raise Error("Insufficient fresh rollback volume capacity")
        quiet()
        archive = root / "archives" / (key + ".tar")
        expected = {"inventory_sha256": receipt["inventory_sha256"]}
        if vol.worker(podman, "restore", path, archive, receipt) != expected:
            raise Error("Fresh rollback restoration failed")
        quiet()
        if vol.worker(podman, "verify", path, archive, receipt) != expected:
            raise Error("Fresh rollback restoration verification failed")
        restored[key] = {"volume": name, **expected}
        cfg.write_exclusive(destination / (key + ".json"), json.dumps(restored[key], sort_keys=True).encode())
    # Preserve the proposed mapping privately, never install legacy units here.
    for rel, item in reviewed["mapped_legacy_sources"].items():
        if rel not in cfg.OLD or not rel.endswith(".container"):
            raise Error("Unexpected rollback source path")
        data = item["content"].encode("utf-8")
        if cfg.preview.digest(data) != item["sha256"]:
            raise Error("Rollback mapping digest mismatch")
        cfg.write_exclusive(destination / Path(rel).name, data)
    quiet()
    result = {"schema": 1, "plan_sha256": reviewed["plan_sha256"],
              "restored": restored, "legacy_start_authorized": False,
              "originals_retained": True}
    cfg.write_exclusive(destination / "complete.json", json.dumps(result, sort_keys=True).encode())
    return result
