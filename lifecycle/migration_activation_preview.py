# SPDX-License-Identifier: GPL-3.0-only
"""Read-only activation review of completed preparation. No apply authority."""
import os
from pathlib import Path
from lifecycle import core_build as core, preview, install_checks
from lifecycle import migration_config as cfg, migration_recovery as rec
from lifecycle import migration_prepare as prep, migration_transaction as tx
from lifecycle import migration_backup_continue as continuation, migration_volume_backup as vol
from lifecycle import build_evidence

Error = cfg.Error
EXEC = "containers/systemd/ai-contained-execution.container"


def require_completed(state):
    if state["completed"] != list(prep.STEPS) or state["pending"] is not None:
        raise Error("Preparation is not complete")
    return True


def amendment(data):
    # Preserve existing staged bytes and bind exact one-line policy amendment.
    # Explicit operator stop is not restarted by systemd; unexpected 143
    # still restarts (same pattern as the reviewed WebUI service).
    marker = b"Restart=on-failure\nRestartSec=10\nTimeoutStartSec=180\nTimeoutStopSec=45\n"
    if (data.count(marker) != 1 or b"SuccessExitStatus=" in data
            or b"RestartForceExitStatus=" in data or data.count(b"[Service]") != 1):
        raise Error("Unexpected captured Execution stop policy")
    return data.replace(marker, marker.replace(b"TimeoutStartSec=180\n",
        b"SuccessExitStatus=143\nRestartForceExitStatus=143\nTimeoutStartSec=180\n"))


def verified_checkpoint(config, root, query, podman, legacy_inventory):
    plan = rec.read_plan(root)
    state = rec.journal_safe(root, plan)
    require_completed(state)
    for name in ("recovery-intent.json", "recovery-complete.json"):
        if os.path.lexists(root / name):
            raise Error("Recovery attempted; activation review refused")
    intent = rec.read_json(root / continuation.INTENT)
    if (intent.get("operation") != "reconcile-partial-backup"
            or intent.get("preparation_sha256") != plan["plan_sha256"]
            or intent.get("plan_sha256") != tx.digest_record(intent)
            or intent.get("activation_authorized") is not False
            or intent.get("journal", {}).get("pending") != "backup_writable"):
        raise Error("Backup reconciliation intent mismatch")
    complete = rec.read_json(root / "backup-reconciliation-complete.json")
    if complete != {"schema": 1, "continuation_sha256": intent["plan_sha256"],
                    "journal": state, "activation_authorized": False}:
        raise Error("Backup completion evidence differs from journal")
    # Check historical preparation and approved continuation chain; do not
    # pretend the newly added review code was part of an earlier approval.
    prior = rec.read_json(root / "stop-reconciliation-intent.json")
    if (prior.get("plan_sha256") != tx.digest_record(prior)
            or prior.get("plan_sha256") != intent["stop_reconciliation_sha256"]
            or prior.get("preparation_sha256") != plan["plan_sha256"]):
        raise Error("Stop reconciliation evidence mismatch")
    diagnostic = intent["diagnostic"]
    if Path(diagnostic["name"]).name != diagnostic["name"]:
        raise Error("Unexpected diagnostic path")
    raw, mode = cfg.read_file(root / diagnostic["name"], private=True)
    if mode != 0o600 or preview.digest(raw) != diagnostic["sha256"]:
        raise Error("Preserved diagnostic changed")
    source_root = Path(__file__).resolve().parent
    for name, digest in intent["source_hashes"].items():
        if name != "../ai-contained":
            if Path(name).name != name or not name.endswith(".py"):
                raise Error("Unexpected historical continuation source path")
            if preview.digest((source_root / name).read_bytes()) != digest:
                raise Error("Completed backup implementation drift: " + name)
    check = lambda: continuation.stopped(config, root, plan, query, podman, legacy_inventory)
    check()
    backup = vol.Backups(root, podman, check, plan["namespace_mapping_sha256"], plan["plan_sha256"])
    for key in vol.KEYS:
        receipt = rec.read_json(root / "archives" / (key + ".json"))
        if key in intent["existing_receipts"]:
            if receipt != intent["existing_receipts"][key]:
                raise Error("Reused archive receipt differs from approved record")
        elif (receipt["inventory_sha256"] != intent["pending_inventory"][key]["inventory_sha256"]
              or receipt["entries"] != intent["pending_inventory"][key]["entries"]):
            raise Error("New archive receipt differs from approved source inventory")
        backup.receipts[key] = receipt
    backup.restored_receipt = rec.read_json(root / "restore-receipt.json")
    if not backup.verify_restored():
        raise Error("Restoration checkpoint not verified")
    return plan, {"journal": state, "backup_continuation_sha256": intent["plan_sha256"],
                  "archive_receipts": backup.receipts,
                  "restore_receipt": backup.restored_receipt,
                  "all_originals_and_disposable_restores_verified": True}


def proposal(config, root, mode, query, podman, system_query, legacy_inventory):
    plan, checkpoint = verified_checkpoint(config, root, query, podman, legacy_inventory)
    provenance = build_evidence.check(podman)
    # Re-read staged files only; use preserved old version as the starting
    # point for one explicit proposed amendment, not a fresh render.
    files = {}
    for rel in sorted(cfg.NEW):
        data, _ = cfg.read_file(root / "configuration/staged" / rel, private=True)
        if preview.digest(data) != plan["configuration"]["staged"][rel]["sha256"]:
            raise Error("Captured staged configuration drift")
        if rel == EXEC:
            data = amendment(data)
        files[rel] = {"content": data.decode("utf-8"), "sha256": preview.digest(data),
                      "mode": plan["configuration"]["staged"][rel]["mode"]}
    inference = files["containers/systemd/ai-contained-inference.container"]["content"]
    if ("AddDevice=nvidia.com/gpu=all\n" in inference) != (mode == "nvidia"):
        raise Error("Hardware mode differs from captured preparation")
    hardware, blockers = install_checks.hardware(system_query, mode)
    if system_query("ss", "-H", "-ltn", "sport = :18080"):
        blockers.append("TCP port 18080 occupied")
    network = "ai-contained-m1-net"
    subnets = __import__("json").loads(podman("network", "inspect", "--format", "{{json .Subnets}}", network))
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
    network_rel = "containers/systemd/ai-contained-m1.network"
    network_bytes, _ = cfg.read_file(config / network_rel)
    generate_files = dict(files)
    generate_files[network_rel] = {"content": network_bytes.decode("utf-8")}
    expected = {"ai-contained-" + c + ".service" for c in preview.COMPONENTS} | {tx.KEEP}
    generated = install_checks.generator_check(generate_files, expected=expected)
    if not generated["passed"]:
        blockers.append("Proposed Quadlet generation incomplete")
    continuation.stopped(config, root, plan, query, podman, legacy_inventory)
    result = {"schema": 1, "operation": "activation-review-only",
              "preparation_sha256": plan["plan_sha256"], "checkpoint": checkpoint,
              "build_evidence": provenance, "mode": mode, "hardware": hardware,
              "quadlet_generation": generated, "configuration": files,
              "amendment": {"path": EXEC, "original_sha256": plan["configuration"]["staged"][EXEC]["sha256"],
                            "proposed_sha256": files[EXEC]["sha256"],
                            "added_directives": ["SuccessExitStatus=143", "RestartForceExitStatus=143"]},
              "blockers": blockers, "apply_allowed": False,
              "activation_authorized": False,
              "remaining_gates": ["Review exact amendment and local build evidence; no independent attestation",
                                  "Native and effective systemd unit policy; fenced installation",
                                  "Explicit activation and rollback review; actual GPU/runtime/reboot tests"]}
    result["plan_sha256"] = tx.digest_record(result)
    return result
