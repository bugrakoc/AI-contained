# SPDX-License-Identifier: GPL-3.0-only
"""Internal first half of M3 adoption, stopping at verified backups.

No CLI invokes this yet. A future caller must supply an independent current
preflight, interactive human approval and the reviewed local command runners.
No M3 start, production restore, legacy file removal or automatic recovery.
"""
import json
from pathlib import Path
from lifecycle import core_build, migration_config as cfg, migration_guard as guard
from lifecycle import migration_quiescence as quiet, migration_storage as storage
from lifecycle import migration_transaction as tx, migration_volume_backup as volumes

Error = cfg.Error
STEPS = tx.STEPS[:6]


def proposal(config, adoption, preflight, backup, storage_check, baseline, root, allow_stopped):
    # Volatile live space readings are not approval identity. Every run must
    # recheck them; approval binds stable paths, inputs and exact external IDs.
    tx_plan = tx.proposal(adoption, preflight, backup)
    if (tx_plan["preliminary_blockers"] or storage_check["blockers"]
            or not baseline["legacy_baseline_matches"]):
        raise Error("Preparation preflight blocked")
    allowed = sorted(quiet.approved_ids(allow_stopped))
    if baseline["mount_scan"]["approved_stopped_container_ids"] != allowed:
        raise Error("Stopped external container evidence mismatch")
    old, new = cfg.snapshot(config, adoption)
    root = Path(root)
    cfg.safe_dir(root.parent, private=True)
    if root.parent != Path(backup["destination"]["path"]) or root.exists() or root.is_symlink():
        raise Error("Unexpected or existing preparation directory")
    source_root = Path(__file__).resolve().parent
    files = ("migration_prepare.py", "migration_volume_backup.py", "migration_config.py",
             "migration_guard.py", "migration_quiescence.py", "migration_storage.py",
             "migration_archive.py", "migration_transaction.py", "core_build.py",
             "adoption_preview.py", "adoption_checks.py", "backup_preview.py",
             "install_checks.py", "preview.py")
    source_hashes = {f: cfg.preview.digest((source_root / f).read_bytes()) for f in files}
    source_hashes["../ai-contained"] = cfg.preview.digest((source_root.parent / "ai-contained").read_bytes())
    result = {"schema": 1, "operation": "prepare-stopped-backups-only",
              "deployment_authorized": False, "adoption_preview_sha256": adoption["plan_sha256"],
              "preflight_sha256": core_build.canonical(preflight),
              "configuration": {"legacy": cfg.records(old), "staged": cfg.records(new)},
              "guards": storage_check["guard_preview"],
              "namespace_mapping_sha256": storage_check["namespace_mapping_sha256"],
              "approved_stopped_external_ids": allowed, "transaction_directory": str(root),
              "source_hashes": source_hashes, "steps": list(STEPS),
              "restore_copies_retained": True}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def approval_phrase(plan):
    return "PREPARE " + plan["plan_sha256"]


def execute(config, adoption, reviewed, answer, recheck, query, command, podman,
            lock=core_build.lock_runtime, backup_factory=volumes.Backups):
    """First six journaled steps only. No entry point exposes this function.

    query: successful read-only user systemctl output; command: checked
    user systemctl mutation runner (long timeout); podman: checked local
    runner with long timeout for archive subprocesses.
    recheck: independent full live preparation proposal, not stored bytes.
    """
    if (reviewed.get("operation") != "prepare-stopped-backups-only"
            or reviewed.get("deployment_authorized") is not False
            or reviewed.get("steps") != list(STEPS)
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or reviewed["adoption_preview_sha256"] != adoption["plan_sha256"]
            or answer != approval_phrase(reviewed)):
        raise Error("Preparation not authorized")
    with lock():
        if recheck() != reviewed:
            raise Error("Preparation plan changed after approval")
        root = Path(reviewed["transaction_directory"])
        cfg.safe_dir(root.parent, private=True)
        root.mkdir(mode=0o700)
        cfg.sync_dir(root.parent)
        cfg.write_exclusive(root / "preparation-plan.json", json.dumps(reviewed, sort_keys=True).encode())
        journal = tx.Journal(root, reviewed["plan_sha256"])
        journal.initialize()
        allowed = reviewed["approved_stopped_external_ids"]
        receipt = None
        backup = None

        def live():
            if not quiet.check(query, podman, allow_stopped=allowed)["legacy_baseline_matches"]:
                raise Error("Legacy live baseline changed")
            if volumes.namespace_digest(podman) != reviewed["namespace_mapping_sha256"]:
                raise Error("Namespace mapping changed")
            return True

        def capture():
            nonlocal receipt
            live()
            receipt = cfg.capture(config, adoption, root / "configuration")

        def captured():
            cfg.verify(root / "configuration", receipt)
            old, new = cfg.snapshot(config, adoption)
            return {"legacy": cfg.records(old), "staged": cfg.records(new)} == reviewed["configuration"]

        def loaded():
            guard.verify_loaded(config, query, tx.OLD)
            # Reject any unexpected loaded drop-in, even if ours is present.
            from lifecycle import adoption_checks
            for unit in tx.OLD:
                paths = query("show", unit, "-p", "DropInPaths", "--value").split()
                paths.remove(str(guard.guard_path(config, unit)))
                for row in adoption_checks.dropin_summary(" ".join(paths)):
                    if not row["reviewed_policy_matches"]:
                        raise Error("Unexpected effective legacy drop-in")
            return True

        def fenced():
            if guard.verify(config) is not None or not loaded():
                raise Error("Legacy and new startup fences not established")
            return True

        def fence():
            live()
            if not captured():
                raise Error("Configuration drift before fencing")
            guard.install(config, reviewed["guards"])
            command("daemon-reload")
            loaded()
            guard.block_all(config)

        def stopped():
            fenced()
            result = quiet.check(query, podman, allow_stopped=allowed)
            if not result["quiescent"]:
                raise Error("Shutdown not quiescent: " + "; ".join(result["quiescence_blockers"]))
            if not captured():
                raise Error("Configuration drift after shutdown")
            if volumes.namespace_digest(podman) != reviewed["namespace_mapping_sha256"]:
                raise Error("Namespace mapping changed after shutdown")
            return True

        def stop():
            fenced()
            # Explicitly include old M1 inference; stopping M2 target alone
            # does not necessarily stop it. The retained network is excluded.
            command("stop", *tx.OLD)

        def archive():
            nonlocal backup
            stopped()
            backup = backup_factory(root, podman, stopped,
                                    reviewed["namespace_mapping_sha256"], reviewed["plan_sha256"])
            backup.create()

        def restore():
            backup.restore_disposable()

        journal.advance("capture_configuration", capture, captured)
        journal.advance("fence_legacy", fence, fenced)
        journal.advance("stop_legacy", stop, stopped)
        journal.advance("verify_quiescent", stopped, stopped)
        def backup_verify():
            return backup.verify()

        journal.advance("backup_writable", archive, backup_verify)
        journal.advance("verify_disposable_restore", restore,
                        lambda: (root / "restore-receipt.json").is_file() and backup_verify())
        return journal.read()
