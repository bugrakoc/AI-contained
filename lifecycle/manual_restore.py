# SPDX-License-Identifier: GPL-3.0-only
"""Restore a verified local backup into fresh, unmounted volumes.

No live configuration changes, no overwrite, no automatic selection.
A failed attempt leaves its uniquely labeled partial volumes for inspection.
"""
import os
from pathlib import Path
import re
import secrets

from lifecycle import maintenance, migration_config as cfg
from lifecycle import migration_registry as reg, migration_archive as archive
from lifecycle import migration_volume_backup as vol, migration_mapping as mapping
from lifecycle import migration_diagnostics as diagnostic, migration_commands as commands
from lifecycle import migration_host_storage as storage, migration_rollback as rollback
from lifecycle import migration_quiescence as quiet, package_operations as ops
from lifecycle import core_build

Error = cfg.Error
LABEL = "io.ai-contained.manual-restore"
BACKUP = re.compile(r"manual-backup-[a-z0-9_]{8}")


def read_backup(root, name, plan, context):
    if not isinstance(name, str) or not BACKUP.fullmatch(name):
        raise Error("Select a local manual-backup directory by its name")
    directory = cfg.safe_dir(root / name, private=True)
    manifest = reg.read(directory / "backup.json")
    fields = {"schema", "transaction", "volumes", "images", "mode", "namespace",
              "configuration", "archives", "models_and_secrets_archived"}
    if (not isinstance(manifest, dict) or set(manifest) != fields
            or manifest["schema"] != 1 or manifest["transaction"] != reg.reference(plan)
            or manifest["namespace"] != context["namespace"]
            or manifest["mode"] != context["mode"]
            or mapping.checked(manifest["volumes"]) != plan["source_volumes"]
            or manifest["models_and_secrets_archived"] is not False
            or set(manifest["archives"]) != set(vol.KEYS)):
        raise Error("Backup does not belong to this accepted local deployment")
    archives = cfg.safe_dir(directory / "archives", private=True)
    for key in vol.KEYS:
        receipt = manifest["archives"][key]
        if reg.read(archives / (key + ".json")) != receipt:
            raise Error("Backup archive receipt mismatch: " + key)
        with archive.verified_stream(archives / (key + ".tar")) as stream:
            archive.verify(stream, receipt)
    return manifest


def restore(root, name, manifest, podman, approved_ids=(), *, run=commands.invoke, nonce=secrets.token_hex):
    """Only write new local named volumes; never touch source volume data."""
    token = nonce(12)
    if not isinstance(token, str) or not mapping.TOKEN.fullmatch(token):
        raise Error("Invalid restore identity")
    targets = {key: "ai-contained-m3-restore-" + token + "-" + key for key in vol.KEYS}
    mapping.checked(dict(manifest["volumes"], **targets))
    if set(targets.values()) & set(manifest["volumes"].values()):
        raise Error("Restore target overlaps source")
    directory = cfg.safe_dir(root / name, private=True)
    created = []
    namespace = manifest["namespace"]
    def stable():
        if vol.namespace_digest(podman) != namespace:
            raise Error("Rootless namespace changed during restore")
    try:
        stable()
        if set(targets.values()) & quiet.names(podman("volume", "ls", "--format", "{{.Name}}")):
            raise Error("Restore volume name collision")
        for key, target in targets.items():
            stable()
            if target in quiet.names(podman("volume", "ls", "--format", "{{.Name}}")):
                raise Error("Restore volume already exists")
            if run(("podman", "--remote=false", "volume", "create", "--label",
                    LABEL + "=" + token, target), root, 120) != target:
                raise Error("Unexpected restored volume identity")
            created.append(target)
            if podman("volume", "inspect", "--format", '{{index .Labels "' + LABEL + '"}}', target) != token:
                raise Error("Restore ownership mismatch")
            path, probe = vol.path_for(podman, target)
            receipt = manifest["archives"][key]
            if probe["available_bytes"] < receipt["logical_bytes"] + vol.bp.RESERVE:
                raise Error("Insufficient restore space")
            rollback.no_target_consumers(podman, set(targets.values()), approved_ids)
            result = vol.worker(lambda *args: run(("podman", "--remote=false", *args), root, 1800),
                                "restore", path, directory / "archives" / (key + ".tar"), receipt)
            if result != {"inventory_sha256": receipt["inventory_sha256"]}:
                raise Error("Restored volume verification failed: " + key)
            stable()
        # Verify the complete set again before publishing a selectable receipt.
        for key, target in targets.items():
            stable()
            if podman("volume", "inspect", "--format", '{{index .Labels "' + LABEL + '"}}', target) != token:
                raise Error("Restored volume ownership changed")
            path, _ = vol.path_for(podman, target)
            rollback.no_target_consumers(podman, set(targets.values()), approved_ids)
            receipt = manifest["archives"][key]
            result = vol.worker(lambda *args: run(("podman", "--remote=false", *args), root, 1800),
                                "verify", path, directory / "archives" / (key + ".tar"), receipt)
            if result != {"inventory_sha256": receipt["inventory_sha256"]}:
                raise Error("Restored volume inventory changed: " + key)
        record = {"schema": 1, "backup": name, "backup_sha256": core_build.canonical(manifest),
                  "transaction": manifest["transaction"], "namespace": namespace,
                  "restored_volumes": targets, "active_mapping_changed": False}
        reg.write(root / ("manual-restore-" + token + ".json"), record)
        return record
    except BaseException as error:
        diagnostic.note(error, "Restore aborted; original data untouched by this operation. "
                        "Fresh restore token: " + token + "; created: " + ", ".join(created))
        raise


def run(config, registry, name, podman, host_check, ask, show, *,
        apply=False, interactive=False, lock=diagnostic.lock_runtime):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    root = registry.root.parent
    def current():
        host_check()
        plan, context, _, _, _ = maintenance.baseline(config, registry)
        maintenance.check_prerequisites(context, "backup", podman, None)
        manifest = read_backup(root, name, plan, context)
        return ops.seal({"schema": 1, "operation": "restore", "backup": name,
                         "backup_sha256": core_build.canonical(manifest),
                         "archives": manifest["archives"], "target": "fresh named volumes",
                         "active_mapping_changed": False, "persistent_data_deletion": False}), manifest, context["approved_ids"]
    with lock():
        reviewed, manifest, approved_ids = current()
    if not apply:
        show(reviewed)
        return 0
    ops.approve(reviewed, "RESTORE", ask, show, interactive=interactive)
    with lock():
        if current() != (reviewed, manifest, approved_ids):
            raise Error("Backup changed after approval")
        result = restore(root, name, manifest, podman, approved_ids)
        show(dict(result, operation="restore", outcome="passed", deployment_changes=False))
    return 0
