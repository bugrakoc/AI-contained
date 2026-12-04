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


REFRESH = "post-reboot-verification.json"


def boot_id():
    import re
    value = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value):
        raise Error("Invalid kernel boot identity")
    return value


def same_policy(previous, current):
    """Only generated-fragment byte hashes may differ across reboot.

    All live dependency summaries, native hashes, assertions, enablement and
    source verification must match the original independently approved record.
    """
    import copy
    if (set(previous.get("units", {})) != set(tx.NEW) | {tx.KEEP}
            or set(current.get("units", {})) != set(previous["units"])):
        raise Error("Unexpected effective unit inventory after reboot")
    projected = copy.deepcopy(current)
    for unit in stage.GENERATED | {tx.KEEP}:
        record = projected["units"][unit]
        if (record.get("regeneration_matches") is not True
                or not preview.ID.fullmatch(record.get("fragment_sha256", ""))):
            raise Error("Incomplete regenerated service evidence: " + unit)
        record["fragment_sha256"] = previous["units"][unit]["fragment_sha256"]
    if projected != previous:
        raise Error("Effective policy changed beyond regenerated fragment hashes")
    return True


def independent_match(config, loaded, generate=stage.generated_fragments, attempts=48):
    """Find an independently regenerated exact normalized match per unit.

    Repeated Quadlet dry-runs are bounded. No new argv normalization, no
    arbitrary argument sorting, no acceptance of a mismatch after timeout.
    """
    if set(loaded) != stage.GENERATED | {tx.KEEP}:
        raise Error("Incomplete loaded generated inventory")
    pending = set(loaded)
    for _ in range(attempts):
        regenerated = generate(config)
        if set(regenerated) != set(loaded):
            raise Error("Unexpected regenerated inventory")
        pending = {unit for unit in pending if regenerated[unit] != loaded[unit]}
        if not pending:
            return loaded
    raise Error("Independent regenerated comparison failed: " + ", ".join(sorted(pending)))


def fresh_effective(config, staged, query, original):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    if not runtime.is_absolute():
        raise Error("Invalid user runtime directory")
    hashes, loaded = {}, {}
    for unit in sorted(stage.GENERATED | {tx.KEEP}):
        path = Path(query("show", unit, "-p", "FragmentPath", "--value"))
        if path not in {runtime / "systemd" / folder / unit
                        for folder in ("generator", "generator.early", "generator.late")}:
            raise Error("Unexpected generated fragment location: " + unit)
        data, _ = cfg.read_file(path)
        hashes[unit] = preview.digest(data)
        loaded[unit] = stage.normalized(data.decode("utf-8"))
    # Existing stage verifier independently re-reads each fragment and
    # checks exact sources, guard policy, dependencies and native verification.
    observed = stage.effective(config, staged, query,
                              generate=lambda _: independent_match(config, loaded))
    if any(observed["units"][u]["fragment_sha256"] != h for u, h in hashes.items()):
        raise Error("Generated fragment changed during independent verification")
    same_policy(original, observed)
    return reverify_effective(config, staged, query, observed)


def refresh_proposal(config, root, query, podman, legacy_inventory):
    if os.path.lexists(root / REFRESH):
        raise Error("Post-reboot verification already recorded; do not replay")
    plan, staged, state = stage.read_stage(root)
    intent, sources = completion(root, plan, staged, state)
    boot = boot_id()
    report = stage.stopped(config, root, plan, staged, query, podman, legacy_inventory)
    hashes = captured_files(root, plan, staged)
    effective = fresh_effective(config, staged, query, intent["effective"])
    if effective == intent["effective"]:
        raise Error("Original verified fragments already match; refresh unnecessary")
    stage.stopped(config, root, plan, staged, query, podman, legacy_inventory)
    if (boot_id() != boot or tx.Journal(root, plan["plan_sha256"]).read() != state
            or completion(root, plan, staged, state) != (intent, sources)):
        raise Error("Staging checkpoint changed during revalidation")
    result = {"schema": 1, "operation": "revalidate-fenced-checkpoint",
              "preparation_sha256": plan["plan_sha256"], "stage_sha256": staged["plan_sha256"],
              "original_verification_sha256": REVIEWED_VERIFICATION, "journal": state,
              "boot_id": boot, "effective": effective, "staged_file_hashes": hashes,
              "source_hashes": sources, "refresh_verifier_sha256": preview.digest(Path(__file__).read_bytes()),
              "quiescence": report, "activation_authorized": False}
    result["plan_sha256"] = tx.digest_record(result)
    return result


def finish_refresh(config, root, reviewed, answer, query, podman, legacy_inventory,
                   lock=cfg.core_build.lock_runtime):
    if (reviewed.get("operation") != "revalidate-fenced-checkpoint"
            or reviewed.get("activation_authorized") is not False
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "REVALIDATE-STAGE " + reviewed["plan_sha256"]):
        raise Error("Post-reboot verification not authorized")
    with lock():
        if refresh_proposal(config, root, query, podman, legacy_inventory) != reviewed:
            raise Error("Post-reboot verification changed after approval")
        cfg.write_exclusive(root / REFRESH, json.dumps(reviewed, sort_keys=True).encode())
    return {"schema": 1, "revalidation_sha256": reviewed["plan_sha256"],
            "journal_unchanged": True, "activation_authorized": False,
            "both_roles_blocked": True}


def effective_reference(root, plan, staged, state, intent, sources):
    if not os.path.lexists(root / REFRESH):
        return intent["effective"], REVIEWED_VERIFICATION
    refresh = rec.read_json(root / REFRESH)
    if (refresh.get("schema") != 1 or refresh.get("operation") != "revalidate-fenced-checkpoint"
            or tx.digest_record(refresh) != refresh.get("plan_sha256")
            or refresh.get("original_verification_sha256") != REVIEWED_VERIFICATION
            or refresh.get("preparation_sha256") != plan["plan_sha256"]
            or refresh.get("stage_sha256") != staged["plan_sha256"]
            or refresh.get("journal") != state or refresh.get("boot_id") != boot_id()
            or refresh.get("activation_authorized") is not False
            or refresh.get("source_hashes") != sources
            or refresh.get("refresh_verifier_sha256") != preview.digest(Path(__file__).read_bytes())
            or refresh.get("quiescence", {}).get("quiescent") is not True
            or refresh.get("staged_file_hashes") != {k: v["sha256"] for k, v in staged["configuration"].items()}):
        raise Error("Post-reboot verification receipt mismatch; do not replay")
    same_policy(intent["effective"], refresh["effective"])
    return refresh["effective"], refresh["plan_sha256"]


def proposal(config, root, query, podman, system_query, legacy_inventory):
    plan, staged, state = stage.read_stage(root)
    intent, sources = completion(root, plan, staged, state)
    def check():
        stage.stopped(config, root, plan, staged, query, podman, legacy_inventory)
        return True
    check()
    hashes = captured_files(root, plan, staged)
    reference, verification_digest = effective_reference(root, plan, staged, state, intent, sources)
    effective = reverify_effective(config, staged, query, reference)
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
    if (tx.Journal(root, plan["plan_sha256"]).read() != state
            or effective_reference(root, plan, staged, state, intent, sources) != (reference, verification_digest)):
        raise Error("Journal or effective reference changed during review")
    result = {"schema": 1, "operation": "review-staged-activation",
              "preparation_sha256": plan["plan_sha256"], "stage_sha256": staged["plan_sha256"],
              "verification_sha256": verification_digest, "journal": state,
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
