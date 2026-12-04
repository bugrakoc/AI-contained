# SPDX-License-Identifier: GPL-3.0-only
"""Explicit reconciliation of the observed M2 Execution exit 143.

Only a pending stop with intact configuration, complete blocked guards,
and no remaining consumers can continue. No replay of the stop, no startup,
no original data restore, no generic acceptance of failed units.
"""
import json
import os
from pathlib import Path
from lifecycle import core_build, migration_config as cfg, migration_guard as guard
from lifecycle import migration_prepare as prep, migration_recovery as rec
from lifecycle import migration_quiescence as quiet, migration_transaction as tx
from lifecycle import migration_volume_backup as vol

Error = cfg.Error
UNIT = "ai-contained-m2-execution.service"
EXPECTED = {"ActiveState": "failed", "SubState": "failed", "Result": "exit-code",
            "ExecMainCode": "1", "ExecMainStatus": "143", "MainPID": "0", "ControlPID": "0"}
# The original preparation plan remains immutable. Bind updated reviewed
# continuation code separately and reject drift in unchanged components.
CHANGED = {"../ai-contained", "migration_commands.py", "migration_transaction.py"}
INTENT = "stop-reconciliation-intent.json"


def source_evidence(plan):
    base = Path(__file__).resolve().parent
    current = {}
    for name, digest in plan["source_hashes"].items():
        if name != "../ai-contained" and (Path(name).name != name or not name.endswith(".py")):
            raise Error("Unexpected preparation source path")
        actual = cfg.preview.digest((base / name).read_bytes())
        if name not in CHANGED and actual != digest:
            raise Error("Unchanged preparation source drift: " + name)
        current[name] = actual
    current["migration_continue.py"] = cfg.preview.digest(Path(__file__).read_bytes())
    return current


def failure_state(query):
    result = {key: query("show", UNIT, "-p", key, "--value") for key in EXPECTED}
    if result != EXPECTED:
        raise Error("Execution failure does not match reviewed exit-143 shutdown")
    return result


def stopped_except_reviewed_failure(report):
    states = report["unit_states"]
    if (set(states) != set(quiet.UNITS)
            or states[UNIT] != {"active": "failed", "load": "loaded"}
            or any(states[u] != {"active": "inactive", "load": "loaded"} for u in tx.OLD if u != UNIT)
            or any(states[u] != {"active": "inactive", "load": "not-found"} for u in tx.NEW)
            or report["known_containers_present"] or report["queued_units"]
            or any(report["named_volume_consumer_counts"].values())
            or not report["retained_network_active"]
            or report["quiescence_blockers"] != ["Deployment units not all inactive"]):
        raise Error("Shutdown has blockers other than the reviewed Execution exit status")
    return True


def preserved(config, root, plan, query, podman, legacy_inventory):
    rec.verify_configuration(config, plan)
    if guard.verify(config) is not None:
        raise Error("Both deployments must remain fenced")
    prep.loaded_legacy(config, query)
    receipt = rec.read_json(root / "configuration/receipt.json")
    cfg.verify(root / "configuration", receipt)
    if (receipt["adoption_preview_sha256"] != plan["adoption_preview_sha256"]
            or {k: receipt[k] for k in ("legacy", "staged")} != plan["configuration"]):
        raise Error("Configuration bundle differs from original plan")
    inventory = legacy_inventory()
    if inventory["blockers"] or {k: v["image_id"] for k, v in inventory["records"].items()
                                if "image_id" in v} != plan["legacy_images"]:
        raise Error("Legacy resource identity drift")
    if vol.namespace_digest(podman) != plan["namespace_mapping_sha256"]:
        raise Error("Namespace mapping changed")
    return True


def proposal(config, root, query, podman, legacy_inventory):
    plan = rec.read_plan(root)
    state = rec.journal_safe(root, plan)
    if state["completed"] != list(prep.STEPS[:2]) or state["pending"] != "stop_legacy":
        raise Error("Only the exact pending-stop boundary is supported")
    # No archives or recovery intent may exist. No cleanup or reuse of
    # previous partial backup artifacts.
    if {p.name for p in root.iterdir()} != {"preparation-plan.json", "journal.json", "configuration"}:
        raise Error("Unexpected transaction entries; inspect before continuation")
    sources = source_evidence(plan)
    preserved(config, root, plan, query, podman, legacy_inventory)
    report = quiet.check(query, podman, allow_stopped=plan["approved_stopped_external_ids"])
    stopped_except_reviewed_failure(report)
    failure = failure_state(query)
    paths = {k: vol.path_for(podman, vol.adoption.VOLUMES[k]) for k in vol.KEYS}
    space = vol.capacity(podman, root, paths)
    # Capacity is checked again under lock but not bound to volatile bytes.
    result = {"schema": 1, "operation": "reconcile-stop-and-finish-backups",
              "preparation_sha256": plan["plan_sha256"], "journal": state,
              "unit": UNIT, "failure": failure, "quiescence": report,
              "source_hashes": sources, "configuration_receipt_sha256":
                  rec.read_json(root / "configuration/receipt.json")["receipt_sha256"],
              "approved_stopped_external_ids": plan["approved_stopped_external_ids"],
              "capacity_check": space["filesystems"], "activation_authorized": False,
              "original_volumes_overwritten": False}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def execute(config, root, reviewed, answer, query, command, podman, legacy_inventory,
            lock=core_build.lock_runtime, backup_factory=vol.Backups):
    if (reviewed.get("operation") != "reconcile-stop-and-finish-backups"
            or reviewed.get("activation_authorized") is not False
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "CONTINUE " + reviewed["plan_sha256"]):
        raise Error("Continuation not authorized")
    with lock():
        if proposal(config, root, query, podman, legacy_inventory) != reviewed:
            raise Error("Reconciliation plan changed after approval")
        plan = rec.read_plan(root)
        journal = tx.Journal(root, plan["plan_sha256"])
        cfg.write_exclusive(root / INTENT, json.dumps(reviewed, sort_keys=True).encode())

        def stopped():
            preserved(config, root, plan, query, podman, legacy_inventory)
            if not quiet.check(query, podman, allow_stopped=plan["approved_stopped_external_ids"])["quiescent"]:
                raise Error("Strict stopped-state verification failed")
            return True

        # Capture evidence before clearing only this unit's failed state.
        # reset-failed neither stops nor starts the container.
        preserved(config, root, plan, query, podman, legacy_inventory)
        stopped_except_reviewed_failure(quiet.check(query, podman,
                                            allow_stopped=plan["approved_stopped_external_ids"]))
        failure_state(query)
        command("reset-failed", UNIT)
        journal.reconcile_pending("stop_legacy", reviewed["journal"], stopped)
        journal.advance("verify_quiescent", stopped, stopped)
        backup = backup_factory(root, podman, stopped, plan["namespace_mapping_sha256"], plan["plan_sha256"])
        journal.advance("backup_writable", backup.create, backup.verify)
        journal.advance("verify_disposable_restore", backup.restore_disposable, backup.verify_restored)
        result = journal.read()
        cfg.write_exclusive(root / "stop-reconciliation-complete.json",
                            json.dumps({"schema": 1, "continuation_sha256": reviewed["plan_sha256"],
                                        "journal": result, "activation_authorized": False}, sort_keys=True).encode())
        return result
