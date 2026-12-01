# SPDX-License-Identifier: GPL-3.0-only
"""Internal activation transaction coordinator.

Actual systemd/Podman operations are supplied by scoped adapters. No implicit fallback to legacy or destructive restore.
"""
import json
from pathlib import Path
from lifecycle import migration_config as cfg, migration_guard as guard
from lifecycle import migration_transaction as tx, migration_rollback as rollback
from lifecycle import migration_reserve as reserve
from lifecycle import migration_runtime as runtime, migration_switchback as switchback

Error = cfg.Error
INTENT = "activation-intent.json"
COMPLETE = "activation-complete.json"
CONTAINMENT_INTENT = "activation-containment-intent.json"
CONTAINMENT_COMPLETE = "activation-containment-complete.json"


def record(root, name, value):
    cfg.write_exclusive(root / name, json.dumps(value, sort_keys=True).encode())


def readiness(config, root, query, podman, system_query, legacy_inventory):
    from lifecycle import migration_staged_activation as staged_activation
    from lifecycle import migration_stage as stage
    review = staged_activation.proposal(config, root, query, podman, system_query, legacy_inventory)
    preparation, staged, state = stage.read_stage(root)
    def check():
        stage.stopped(config, root, preparation, staged, query, podman, legacy_inventory)
        return tx.Journal(root, preparation["plan_sha256"]).read() == state
    recovery = reserve.verify_reserve(root, preparation, podman, check)
    generation = reserve.generation_review(root, preparation)
    if not check():
        raise Error("Staged state changed during readiness review")
    if staged_activation.proposal(config, root, query, podman, system_query, legacy_inventory) != review:
        raise Error("Activation review changed during reserve checks")
    result = {"schema": 1, "operation": "review-controlled-activation",
              "preparation_sha256": preparation["plan_sha256"],
              "activation_review_sha256": review["plan_sha256"],
              "journal": state, "reserve": recovery, "rollback_generation": generation,
              "hardware": review["hardware"], "blockers": review["blockers"],
              "implementation_blockers": [],
              "source_hashes": {"migration_reserve.py": cfg.preview.digest(Path(reserve.__file__).read_bytes()),
                                "migration_live.py": cfg.preview.digest(Path(__file__).read_bytes()),
                                "migration_runtime.py": cfg.preview.digest(Path(runtime.__file__).read_bytes()),
                                "migration_switchback.py": cfg.preview.digest(Path(switchback.__file__).read_bytes()),
                                "migration_rollback.py": cfg.preview.digest(Path(rollback.__file__).read_bytes()),
                                "ai-contained": cfg.preview.digest((Path(__file__).resolve().parents[1] / "ai-contained").read_bytes())},
              "activation_authorized": False, "apply_allowed": False}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def execute(config, root, reviewed, answer, recheck, stopped, command, observe, validate,
            *, lock=cfg.core_build.lock_runtime, role=guard.verify, permit=guard.permit,
            fence=guard.block_all):
    """Internal state machine with fail-closed containment.

    A caller must supply a fully implemented readiness adapter with no
    implementation blockers, verified reserve and scoped runtime checks.
    Failure never starts legacy.
    """
    if (reviewed.get("operation") != "review-controlled-activation"
            or reviewed.get("activation_authorized") is not False
            or reviewed.get("apply_allowed") is not False
            or reviewed.get("blockers") != [] or reviewed.get("implementation_blockers") != []
            or reviewed.get("reserve", {}).get("all_reserve_inventories_verified") is not True
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "ACTIVATE " + reviewed["plan_sha256"]):
        raise Error("Activation not authorized or prerequisites incomplete")
    with lock():
        if recheck() != reviewed or role(config) is not None or stopped() is not True:
            raise Error("Activation readiness changed")
        journal = tx.Journal(root, reviewed["preparation_sha256"])
        state = journal.read()
        if (state != reviewed["journal"] or state["completed"] != list(tx.STEPS[:8])
                or state["pending"] is not None):
            raise Error("Activation journal mismatch")
        record(root, INTENT, reviewed)
        try:
            journal.advance("unfence_new", lambda: permit(config, "new", stopped),
                            lambda: role(config) == "new")
            def started():
                observed = observe()
                return role(config) == "new" and all(
                    observed["unit_states"][unit]["active"] == "active" for unit in tx.NEW)
            journal.advance("start_new", lambda: command("start", tx.NEW[0]), started)
            evidence = {}
            def validation():
                result = validate()
                if (not isinstance(result, dict) or result.get("passed") is not True
                        or role(config) != "new"):
                    raise Error("M3 runtime validation incomplete")
                evidence.update(result)
            journal.advance("validate_new", validation, lambda: evidence.get("passed") is True)
            complete = {"schema": 1, "activation_sha256": reviewed["plan_sha256"],
                        "journal": journal.read(), "runtime": evidence,
                        "legacy_start_authorized": False, "operator_acceptance_required": True}
            record(root, COMPLETE, complete)
            return complete
        except BaseException:
            # Once intent exists, new writes must be considered possible.
            # Attempt containment even if recording a containment intent
            # fails. The original activation intent remains durable.
            try:
                record(root, CONTAINMENT_INTENT, {"schema": 1,
                       "activation_sha256": reviewed["plan_sha256"], "journal": journal.read()})
            finally:
                contained = rollback.contain(config, command, observe, role=role, fence=fence)
                record(root, CONTAINMENT_COMPLETE, {"schema": 1,
                       "activation_sha256": reviewed["plan_sha256"], "quiescence": contained,
                       "legacy_start_authorized": False, "new_writes_possible": True})
            raise
