# SPDX-License-Identifier: GPL-3.0-only
"""Review the exact locally tested staged adoption; no activation authority."""
import json
import os
from pathlib import Path
from lifecycle import build_evidence, install_checks, preview
from lifecycle import migration_stage as stage, migration_config as cfg
from lifecycle import migration_transaction as tx, migration_recovery as rec
from lifecycle import migration_volume_backup as vol
from lifecycle import migration_activation_preview as prior
from lifecycle import migration_backup_continue as continuation

Error = cfg.Error
REVIEWED_VERIFICATION = "16fef5419fb578050d9e75f0d7a3e4ac1321ffdd03eb24d379662a93a919dd33"
REVIEWED_BACKUP = "ead6c6eb1ef68dffb0eae936770ec6e62da60eb8fd3e0b0fdcba0ffc08338fbb"
REVIEWED_RESTORE = "12157d2807599b464f3eff762d76eda09a75f332d08db2ec7bd5c168f43a207d"


def completion(root, plan, staged, state):
    if (staged["plan_sha256"] != stage.REVIEWED_STAGE
            or state["completed"] != list(tx.STEPS[:8]) or state["pending"] is not None):
        raise Error("Exact completed staging boundary required")
    for name in (stage.REVERSE_INTENT, stage.REVERSE_COMPLETE, "activation-intent.json",
                 "recovery-intent.json", "recovery-complete.json"):
        if os.path.lexists(root / name):
            raise Error("Prior activation or recovery evidence exists")
    intent = rec.read_json(root / stage.VERIFY_INTENT)
    pending = dict(state, completed=list(tx.STEPS[:7]), pending="verify_effective_units")
    if (intent.get("plan_sha256") != REVIEWED_VERIFICATION
            or tx.digest_record(intent) != REVIEWED_VERIFICATION
            or intent.get("operation") != "finish-effective-verification"
            or intent.get("preparation_sha256") != plan["plan_sha256"]
            or intent.get("stage_sha256") != staged["plan_sha256"]
            or intent.get("activation_authorized") is not False
            or intent.get("journal") != pending
            or intent.get("effective", {}).get("native_systemd_verify_passed") is not True):
        raise Error("Stage verification intent mismatch")
    expected = {"schema": 1, "stage_sha256": staged["plan_sha256"], "journal": state,
                "effective": intent["effective"], "activation_authorized": False,
                "verification_reconciliation_sha256": REVIEWED_VERIFICATION}
    if any(rec.read_json(root / name) != expected for name in (stage.COMPLETE, stage.VERIFY_COMPLETE)):
        raise Error("Staging completion receipts mismatch")
    sources = stage.source_hashes()
    if set(sources) != set(intent["source_hashes"]):
        raise Error("Staged verifier source inventory changed")
    for name, digest in intent["source_hashes"].items():
        if name != "../ai-contained" and sources[name] != digest:
            raise Error("Validated verifier source drift: " + name)
    return intent, sources


def backups(root, plan, check, podman):
    intent = rec.read_json(root / continuation.INTENT)
    if (intent.get("plan_sha256") != REVIEWED_BACKUP
            or tx.digest_record(intent) != REVIEWED_BACKUP
            or intent.get("preparation_sha256") != plan["plan_sha256"]
            or intent.get("operation") != "reconcile-partial-backup"
            or intent.get("activation_authorized") is not False):
        raise Error("Backup continuation intent mismatch")
    state = {"schema": 1, "plan_sha256": plan["plan_sha256"],
             "completed": list(tx.STEPS[:6]), "pending": None}
    if rec.read_json(root / "backup-reconciliation-complete.json") != {
            "schema": 1, "continuation_sha256": REVIEWED_BACKUP,
            "journal": state, "activation_authorized": False}:
        raise Error("Backup completion receipt mismatch")
    diagnostic = intent["diagnostic"]
    if Path(diagnostic["name"]).name != diagnostic["name"]:
        raise Error("Unexpected diagnostic path")
    raw, mode = cfg.read_file(root / diagnostic["name"], private=True)
    if mode != 0o600 or preview.digest(raw) != diagnostic["sha256"]:
        raise Error("Original diagnostic changed")
    backup = vol.Backups(root, podman, check, plan["namespace_mapping_sha256"], plan["plan_sha256"])
    for key in vol.KEYS:
        receipt = rec.read_json(root / "archives" / (key + ".json"))
        if key in intent["existing_receipts"]:
            if receipt != intent["existing_receipts"][key]:
                raise Error("Reused archive receipt changed")
        else:
            expected = intent["pending_inventory"][key]
            if (receipt["inventory_sha256"] != expected["inventory_sha256"]
                    or receipt["entries"] != expected["entries"]):
                raise Error("Source inventory differs from approved record")
        backup.receipts[key] = receipt
    backup.restored_receipt = rec.read_json(root / "restore-receipt.json")
    if (backup.restored_receipt.get("receipt_sha256") != REVIEWED_RESTORE
            or backup.verify_restored() is not True):
        raise Error("Original backup or disposable restoration evidence changed")
    return {"archive_receipts": backup.receipts, "restore_receipt": backup.restored_receipt,
            "all_originals_and_disposable_restores_verified": True}


def captured_files(root, plan, staged):
    files = {}
    for rel in sorted(cfg.NEW):
        data, _ = cfg.read_file(root / "configuration/staged" / rel, private=True)
        original = plan["configuration"]["staged"][rel]
        if preview.digest(data) != original["sha256"]:
            raise Error("Original captured M3 source changed")
        if rel == prior.EXEC:
            data = prior.amendment(data)
        files[rel] = {"content": data.decode("utf-8"), "sha256": preview.digest(data),
                      "mode": original["mode"]}
    if files != staged["configuration"]:
        raise Error("Staged sources differ from captured amended proposal")
    return {rel: record["sha256"] for rel, record in files.items()}


def verified_fragments(query, expected, runtime=None):
    """Reuse only exact generated fragments bound to the approved receipt.

    The prior verification independently compared these bytes to regenerated
    Quadlets. Fresh generation is nondeterministic and is unnecessary if
    these exact bytes, their source files and live manager policy are intact.
    Never accept a changed fragment, including one regenerated after reload.
    """
    units = expected.get("units", {})
    if set(units) != set(tx.NEW) | {tx.KEEP}:
        raise Error("Incomplete approved effective-unit inventory")
    runtime = Path(os.environ["XDG_RUNTIME_DIR"]) if runtime is None else Path(runtime)
    if not runtime.is_absolute():
        raise Error("Invalid user runtime directory")
    result = {}
    for unit in sorted(stage.GENERATED | {tx.KEEP}):
        record = units[unit]
        if (record.get("regeneration_matches") is not True
                or record.get("source_matches") is not True):
            raise Error("Missing prior independent generated-service verification: " + unit)
        fragment = Path(query("show", unit, "-p", "FragmentPath", "--value"))
        if fragment not in {runtime / "systemd" / folder / unit
                            for folder in ("generator", "generator.early", "generator.late")}:
            raise Error("Generated service outside user generator directory: " + unit)
        data, _ = cfg.read_file(fragment)
        if preview.digest(data) != record.get("fragment_sha256"):
            raise Error("Previously verified generated fragment changed: " + unit)
        result[unit] = stage.normalized(data.decode("utf-8"))
    return result


def reverify_effective(config, staged, query, expected, verify=stage.effective):
    # stage.effective's comparison input is now authenticated by the
    # previously approved fragment hashes, not a new Quadlet run. Its
    # regeneration_matches fields preserve the historical receipt meaning.
    # The entire new observation must match that receipt exactly, including
    # the raw hashes of every fragment read again by stage.effective.
    if expected.get("native_systemd_verify_passed") is not True:
        raise Error("Missing completed native verification evidence")
    observed = verify(config, staged, query,
                      generate=lambda _: verified_fragments(query, expected))
    if observed != expected:
        raise Error("Loaded policy differs from completed staging verification")
    return observed


def proposal(config, root, query, podman, system_query, legacy_inventory):
    plan, staged, state = stage.read_stage(root)
    intent, sources = completion(root, plan, staged, state)
    def check():
        stage.stopped(config, root, plan, staged, query, podman, legacy_inventory)
        return True
    check()
    hashes = captured_files(root, plan, staged)
    effective = reverify_effective(config, staged, query, intent["effective"])
    backup = backups(root, plan, check, podman)
    build = build_evidence.check(podman)
    hardware, blockers = install_checks.hardware(system_query, staged["mode"])
    if system_query("ss", "-H", "-ltn", "sport = :18080"):
        blockers.append("TCP port 18080 occupied")
    network = "ai-contained-m1-net"
    subnets = json.loads(podman("network", "inspect", "--format", "{{json .Subnets}}", network))
    if (not isinstance(subnets, list) or len(subnets) != 1
            or subnets[0].get("subnet") != "10.203.71.0/29"
            or subnets[0].get("gateway") != "10.203.71.1"
            or podman("network", "inspect", "--format", "{{.Internal}}", network) != "true"
            or podman("network", "inspect", "--format", "{{.DNSEnabled}}", network) != "false"
            or podman("ps", "--all", "--filter", "network=" + network, "--format", "{{.Names}}")):
        blockers.append("Retained bridge policy or membership changed")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime or not Path(runtime).is_absolute() or os.path.lexists(Path(runtime) / "ai-contained-ipc"):
        blockers.append("New IPC runtime path collision or unavailable runtime directory")
    check()
    reverify_effective(config, staged, query, effective)
    if completion(root, plan, staged, state) != (intent, sources):
        raise Error("Completed staging evidence changed")
    if tx.Journal(root, plan["plan_sha256"]).read() != state:
        raise Error("Journal changed during review")
    result = {"schema": 1, "operation": "review-staged-activation",
              "preparation_sha256": plan["plan_sha256"], "stage_sha256": staged["plan_sha256"],
              "verification_sha256": REVIEWED_VERIFICATION, "journal": state,
              "staged_file_hashes": hashes, "effective": effective, "backups": backup,
              "generated_fragment_verification": "exact previously independently verified bytes; no fresh Quadlet regeneration",
              "build_evidence": build, "hardware": hardware, "blockers": blockers,
              "source_hashes": dict(sources, **{"migration_staged_activation.py":
                  preview.digest(Path(__file__).read_bytes())}),
              "both_roles_blocked": True, "activation_authorized": False,
              "apply_allowed": False, "data_may_change_after_unfencing": True,
              "remaining_gates": ["Implement and validate containment and rollback before startup",
                                  "Separate explicit startup approval and runtime validation"]}
    result["plan_sha256"] = tx.digest_record(result)
    return result
