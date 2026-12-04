# SPDX-License-Identifier: GPL-3.0-only
"""Recovery before any M3 activation. Never overwrite original volumes."""
import json
import os
from pathlib import Path
from lifecycle import core_build, migration_config as cfg, migration_guard as guard
from lifecycle import migration_prepare as prep, migration_quiescence as quiet
from lifecycle import migration_transaction as tx, migration_volume_backup as vol
from lifecycle import adoption_checks

Error = cfg.Error


def read_json(path):
    raw, mode = cfg.read_file(path, private=True)
    if mode != 0o600:
        raise Error("Unsafe recovery record mode")
    return json.loads(raw)


def read_plan(root):
    cfg.safe_dir(root, private=True)
    plan = read_json(root / "preparation-plan.json")
    if (plan.get("operation") != "prepare-stopped-backups-only"
            or plan.get("deployment_authorized") is not False
            or plan.get("activation_authorized") is not False
            or plan.get("steps") != list(prep.STEPS)
            or plan.get("transaction_directory") != str(root)
            or plan.get("plan_sha256") != tx.digest_record(plan)):
        raise Error("Invalid preparation record")
    return plan


def partial_guards(config, plan):
    """Recognize only an exact subset of our intended publication.

    A temp file, unknown entry or unexpected symlink requires review.
    No permission is created or removed by this inspection.
    """
    cfg.safe_dir(config)
    root = guard.selector_path(config)
    expected = plan["guards"]["guards"]
    if set(expected) != set(tx.OLD + tx.NEW):
        raise Error("Guard plan inventory mismatch")
    present = []
    for role, units in guard.ROLES.items():
        for unit in units:
            path = guard.guard_path(config, unit)
            data = guard.guard_bytes(config, role)
            if expected[unit] != {"role": role, "sha256": cfg.preview.digest(data)}:
                raise Error("Guard plan bytes mismatch")
            if os.path.lexists(path.parent):
                cfg.safe_dir(path.parent, private=True)
                entries = {p.name for p in path.parent.iterdir()}
                if entries not in (set(), {path.name}):
                    raise Error("Unrecognized partial guard entries: " + unit)
                if entries:
                    if cfg.read_file(path, private=True) != (data, 0o600):
                        raise Error("Guard drift: " + unit)
                    present.append(unit)
    role = None
    permits = []
    if os.path.lexists(root):
        cfg.safe_dir(root, private=True)
        entries = {p.name for p in root.iterdir()}
        if not entries <= {"legacy", "new", "active"}:
            raise Error("Unexpected selector entries")
        for name in guard.ROLES:
            directory = root / name
            if name not in entries:
                continue
            cfg.safe_dir(directory, private=True)
            permit = directory / (name + ".permit")
            children = {p.name for p in directory.iterdir()}
            if children not in (set(), {permit.name}):
                raise Error("Unexpected permit directory entries")
            if children:
                if cfg.read_file(permit, private=True) != (b"", 0o600):
                    raise Error("Permit changed")
                permits.append(name)
        if "active" in entries:
            active = root / "active"
            if (not active.is_symlink() or active.lstat().st_uid != os.getuid()
                    or os.readlink(active) != "legacy" or set(permits) != set(guard.ROLES)):
                raise Error("Unexpected authorization; new writes cannot be excluded")
            role = "legacy"
    elif any(os.path.lexists(guard.guard_path(config, u).parent) for u in expected):
        raise Error("Guard directories without selector root")
    return {"selector_present": os.path.lexists(root), "role": role,
            "guard_units_present": sorted(present), "permits_present": sorted(permits)}


def verify_configuration(config, plan):
    cfg.safe_dir(config)
    if set(plan["configuration"]["legacy"]) != cfg.OLD or set(plan["configuration"]["staged"]) != cfg.NEW:
        raise Error("Recovery configuration inventory mismatch")
    old = {rel: cfg.read_file(config / rel) for rel in cfg.OLD}
    if cfg.records(old) != plan["configuration"]["legacy"]:
        raise Error("Original configuration changed")
    for rel in cfg.NEW | {"containers/systemd/ai-contained.network"}:
        if os.path.lexists(config / rel):
            raise Error("New configuration exists; preparation-only recovery refused")
    return True


def journal_safe(root, plan):
    state = tx.Journal(root, plan["plan_sha256"]).read()
    if len(state["completed"]) > len(prep.STEPS) or (state["pending"] is not None
            and state["pending"] not in prep.STEPS):
        raise Error("Journal beyond preparation; recovery refused")
    return state


def recovery_plan(config, root, query, podman, legacy_inventory):
    root = Path(root)
    plan = read_plan(root)
    state = journal_safe(root, plan)
    if os.path.lexists(root / "recovery-intent.json"):
        raise Error("Prior recovery attempt recorded; inspect evidence, do not replay")
    verify_configuration(config, plan)
    partial = partial_guards(config, plan)
    if not partial["selector_present"] and state["pending"] in prep.STEPS[2:]:
        raise Error("Expected guard root missing after fencing")
    if len(state["completed"]) >= 2 and (
            partial["role"] is not None or set(partial["guard_units_present"]) != set(tx.OLD + tx.NEW)
            or set(partial["permits_present"]) != set(guard.ROLES)):
        raise Error("Completed fencing evidence changed")
    inventory = legacy_inventory()
    if inventory["blockers"]:
        raise Error("Legacy image or inventory validation blocked")
    ids = {k: v["image_id"] for k, v in inventory["records"].items() if "image_id" in v}
    if ids != plan["legacy_images"]:
        raise Error("Original image identities changed")
    if vol.namespace_digest(podman) != plan["namespace_mapping_sha256"]:
        raise Error("Namespace mapping changed")
    obs = quiet.observe(query, podman, allow_stopped=plan["approved_stopped_external_ids"])
    states, pending, known, consumers, bind, network_ok = obs
    if (not network_ok or pending or known - quiet.OLD_CONTAINERS
            or any(states[u] != {"load": "not-found", "active": "inactive"} for u in tx.NEW)
            or bind["blocking_bind_mounts"] or bind["unmatched_stopped_approval_count"]
            or bind["unreviewed_mount_types"]):
        raise Error("Unexpected deployment state or external consumer")
    expected = {v: set() for v in quiet.VOLUMES}
    for component, mounts in vol.adoption.MOUNTS.items():
        for key in mounts:
            expected[vol.adoption.VOLUMES[key]] = {vol.adoption.NAMES[component]}
    if any(not consumers[k] <= expected[k] for k in expected):
        raise Error("Unexpected named volume consumer")
    # Only previously reviewed sources and drop-ins may be loaded. A partial
    # installation may require reload, but it cannot introduce a foreign unit.
    for unit in tx.OLD:
        if states[unit]["load"] != "loaded" or states[unit]["active"] not in ("active", "inactive", "failed"):
            raise Error("Unexpected legacy unit state")
        source = query("show", unit, "-p", "SourcePath", "--value") or query(
            "show", unit, "-p", "FragmentPath", "--value")
        suffix = unit.removesuffix(".service")
        expected_source = config / ("containers/systemd/" + suffix + ".container"
                                    if suffix in ("ai-contained-m1-inference", "ai-contained-m1-webui",
                                                  "ai-contained-m2-webui", "ai-contained-m2-execution")
                                    else "systemd/user/" + unit)
        if source != str(expected_source):
            raise Error("Unexpected legacy source")
        paths = query("show", unit, "-p", "DropInPaths", "--value").split()
        own = str(guard.guard_path(config, unit))
        if own in paths:
            if unit not in partial["guard_units_present"]:
                raise Error("Loaded guard missing from disk")
            paths.remove(own)
        if any(not r["reviewed_policy_matches"] for r in adoption_checks.dropin_summary(" ".join(paths))):
            raise Error("Unreviewed legacy drop-in")
    receipts = []
    for key in vol.KEYS:
        path = root / "archives" / (key + ".json")
        if os.path.lexists(path):
            item = read_json(path)
            receipts.append({"key": key, "receipt_sha256": core_build.canonical(item)})
    if "backup_writable" in state["completed"] and len(receipts) != len(vol.KEYS):
        raise Error("Completed backup receipts missing")
    report = {"schema": 1, "operation": "recover-legacy-before-activation",
              "preparation_sha256": plan["plan_sha256"], "journal": state,
              "guards": partial, "legacy_unit_states": {u: states[u] for u in tx.OLD},
              "legacy_containers_present": sorted(known), "archive_receipts": receipts,
              "unverified_source_keys": sorted(set(vol.KEYS) - {r["key"] for r in receipts}),
              "source_sha256": cfg.preview.digest(Path(__file__).read_bytes()),
              "legacy_images": ids, "approved_stopped_external_ids": plan["approved_stopped_external_ids"],
              "activation_authorized": False, "original_volumes_overwritten": False}
    report["plan_sha256"] = tx.digest_record(report)
    return report


def complete_guards(config, plan):
    # Reconcile a verified partial publication by completing it, never
    # deleting unknown entries. Keep selector blocked or legacy only.
    partial_guards(config, plan)
    root = guard.selector_path(config)
    if not os.path.lexists(root):
        root.mkdir(mode=0o700)
        cfg.sync_dir(root.parent)
    for role, units in guard.ROLES.items():
        directory = root / role
        if not os.path.lexists(directory):
            directory.mkdir(mode=0o700)
            cfg.sync_dir(root)
        permit = directory / (role + ".permit")
        if not os.path.lexists(permit):
            guard.publish(permit, b"")
        for unit in units:
            path = guard.guard_path(config, unit)
            if not os.path.lexists(path.parent):
                path.parent.mkdir(mode=0o700)
                cfg.sync_dir(path.parent.parent)
            if not os.path.lexists(path):
                guard.publish(path, guard.guard_bytes(config, role))
    guard.verify(config)


def recover(config, root, reviewed, answer, query, command, podman, legacy_inventory,
            lock=core_build.lock_runtime, health=lambda: False):
    if (reviewed.get("operation") != "recover-legacy-before-activation"
            or tx.digest_record(reviewed) != reviewed.get("plan_sha256")
            or answer != "RECOVER " + reviewed["plan_sha256"]):
        raise Error("Recovery not authorized")
    with lock():
        if recovery_plan(config, root, query, podman, legacy_inventory) != reviewed:
            raise Error("Recovery state changed after approval")
        plan = read_plan(root)
        cfg.write_exclusive(root / "recovery-intent.json", json.dumps(reviewed, sort_keys=True).encode())
        complete_guards(config, plan)
        command("daemon-reload")
        prep.loaded_legacy(config, query)
        guard.block_all(config)
        command("stop", *tx.OLD)

        def stopped():
            if guard.verify(config) is not None:
                raise Error("Recovery fences not blocked")
            prep.loaded_legacy(config, query)
            verify_configuration(config, plan)
            if legacy_inventory()["blockers"]:
                raise Error("Legacy inventory changed")
            if vol.namespace_digest(podman) != plan["namespace_mapping_sha256"]:
                raise Error("Namespace changed")
            if not quiet.check(query, podman, allow_stopped=plan["approved_stopped_external_ids"])["quiescent"]:
                raise Error("Recovery shutdown not quiescent")
            return True

        stopped()
        # Check any durable completed archive evidence against originals.
        # Never restore to originals. Partial archives without a receipt
        # are unverified and explicitly shown in the approved recovery plan.
        for item in reviewed["archive_receipts"]:
            stopped()
            key = item["key"]
            receipt = read_json(root / "archives" / (key + ".json"))
            if core_build.canonical(receipt) != item["receipt_sha256"]:
                raise Error("Archive receipt drift")
            path, _ = vol.path_for(podman, vol.adoption.VOLUMES[key])
            actual = vol.worker(podman, "verify", path, root / "archives" / (key + ".tar"), receipt)
            if actual != {"inventory_sha256": receipt["inventory_sha256"]}:
                raise Error("Original data or archive changed; explicit reconciliation required")
        guard.permit(config, "legacy", stopped)
        command("start", "ai-contained-m2.target")
        if health() is not True or guard.verify(config) != "legacy":
            raise Error("Legacy recovery health not verified")
        record = {"schema": 1, "recovery_sha256": reviewed["plan_sha256"],
                  "legacy_healthy": True, "activation_authorized": False,
                  "backups_retained": True}
        cfg.write_exclusive(root / "recovery-complete.json", json.dumps(record, sort_keys=True).encode())
        return record
