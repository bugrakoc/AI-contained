# SPDX-License-Identifier: GPL-3.0-only
"""Finish the specific interrupted backup with two complete archive pairs.

No retry of shutdown, no original-volume extraction, no automatic replay.
Preserve earlier reconciliation and private diagnostic evidence.
"""
import json
import os
from pathlib import Path
from lifecycle import core_build, migration_config as cfg, migration_recovery as rec
from lifecycle import migration_continue as previous, migration_prepare as prep
from lifecycle import migration_quiescence as quiet, migration_transaction as tx
from lifecycle import migration_volume_backup as vol

Error = cfg.Error
EXISTING = ("cache", "ollama-state")
PENDING = ("ui", "workspace")
INTENT = "backup-reconciliation-intent.json"
CHANGED = {"../ai-contained", "migration_archive.py", "migration_volume_backup.py",
           "migration_commands.py", "migration_transaction.py"}


def stopped(config, root, plan, query, podman, legacy_inventory):
    previous.preserved(config, root, plan, query, podman, legacy_inventory)
    if not quiet.check(query, podman, allow_stopped=plan["approved_stopped_external_ids"])["quiescent"]:
        raise Error("Strict stopped-state verification failed")
    return True


def sources(prior):
    result = {}
    base = Path(__file__).resolve().parent
    for name, digest in prior["source_hashes"].items():
        if name != "../ai-contained" and (Path(name).name != name or not name.endswith(".py")):
            raise Error("Unexpected continuation source path")
        actual = cfg.preview.digest((base / name).read_bytes())
        if name not in CHANGED and actual != digest:
            raise Error("Unchanged continuation source drift: " + name)
        result[name] = actual
    result["migration_backup_continue.py"] = cfg.preview.digest(Path(__file__).read_bytes())
    return result


def evidence(root, plan):
    # Only the observed failure boundary is accepted. Unknown partial
    # archives, restore copies or previous continuation intents block.
    entries = {p.name for p in root.iterdir()}
    base = {"preparation-plan.json", "journal.json", "configuration", "archives", previous.INTENT}
    logs = entries - base
    if not base <= entries or len(logs) != 1:
        raise Error("Unexpected backup transaction entries")
    log = next(iter(logs))
    if not log.startswith("command-failure-") or not log.endswith(".log"):
        raise Error("Unexpected diagnostic entry")
    raw, mode = cfg.read_file(root / log, private=True)
    if mode != 0o600:
        raise Error("Unsafe diagnostic mode")
    # Match this exact reported failure class; don't print private content.
    if b'in symlink_target' not in raw or b'Unsafe archive member path' not in raw:
        raise Error("Diagnostic does not match reviewed link-validation failure")
    prior = rec.read_json(root / previous.INTENT)
    if (prior.get("operation") != "reconcile-stop-and-finish-backups"
            or prior.get("plan_sha256") != tx.digest_record(prior)
            or prior.get("preparation_sha256") != plan["plan_sha256"]
            or prior.get("activation_authorized") is not False):
        raise Error("Earlier reconciliation evidence mismatch")
    archive_root = cfg.safe_dir(root / "archives", private=True)
    expected = {key + suffix for key in EXISTING for suffix in (".tar", ".json")}
    if {p.name for p in archive_root.iterdir()} != expected:
        raise Error("Unexpected partial archive inventory")
    return prior, {"name": log, "sha256": cfg.preview.digest(raw)}


def proposal(config, root, query, podman, legacy_inventory):
    plan = rec.read_plan(root)
    journal = rec.journal_safe(root, plan)
    if journal["completed"] != list(prep.STEPS[:4]) or journal["pending"] != "backup_writable":
        raise Error("Only the exact interrupted backup boundary is supported")
    prior, diagnostic = evidence(root, plan)
    hashes = sources(prior)
    check = lambda: stopped(config, root, plan, query, podman, legacy_inventory)
    check()
    backup = vol.Backups(root, podman, check, plan["namespace_mapping_sha256"], plan["plan_sha256"])
    existing = {}
    for key in EXISTING:
        receipt = rec.read_json(root / "archives" / (key + ".json"))
        backup.verify_existing(key, receipt)
        existing[key] = receipt
    paths = {k: backup.source(k) for k in vol.KEYS}
    vol.capacity(podman, root, paths)
    pending = {}
    for key in PENDING:
        check()
        path, _ = paths[key]
        # No writes, just full source inventory and safe link graph.
        pending[key] = vol.worker(podman, "inventory", path, root / "archives" / (key + ".tar"))
    check()
    report = {"schema": 1, "operation": "reconcile-partial-backup",
              "preparation_sha256": plan["plan_sha256"], "journal": journal,
              "stop_reconciliation_sha256": prior["plan_sha256"], "diagnostic": diagnostic,
              "source_hashes": hashes, "existing_receipts": existing, "pending_inventory": pending,
              "activation_authorized": False, "original_volumes_overwritten": False}
    report["plan_sha256"] = tx.digest_record(report)
    return report


def execute(config, root, reviewed, answer, query, command, podman, legacy_inventory,
            lock=core_build.lock_runtime, backup_factory=vol.Backups):
    if (reviewed.get("operation") != "reconcile-partial-backup"
            or reviewed.get("activation_authorized") is not False
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "FINISH-BACKUP " + reviewed["plan_sha256"]):
        raise Error("Backup continuation not authorized")
    with lock():
        if proposal(config, root, query, podman, legacy_inventory) != reviewed:
            raise Error("Backup continuation plan changed after approval")
        plan = rec.read_plan(root)
        check = lambda: stopped(config, root, plan, query, podman, legacy_inventory)
        journal = tx.Journal(root, plan["plan_sha256"])
        cfg.write_exclusive(root / INTENT, json.dumps(reviewed, sort_keys=True).encode())
        backup = backup_factory(root, podman, check, plan["namespace_mapping_sha256"], plan["plan_sha256"])
        backup.resume(reviewed["existing_receipts"], reviewed["pending_inventory"])
        journal.reconcile_pending("backup_writable", reviewed["journal"], backup.verify)
        journal.advance("verify_disposable_restore", backup.restore_disposable, backup.verify_restored)
        result = journal.read()
        cfg.write_exclusive(root / "backup-reconciliation-complete.json",
                            json.dumps({"schema": 1, "continuation_sha256": reviewed["plan_sha256"],
                                        "journal": result, "activation_authorized": False}, sort_keys=True).encode())
        return result
