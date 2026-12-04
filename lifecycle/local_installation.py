# SPDX-License-Identifier: GPL-3.0-only
"""Reversible local removal of M3 application configuration.

The historical migration registry, retained network, all named volumes,
secrets, images and backups remain. Only reviewed M3 source files are
removed. A private configuration snapshot supports explicit reinstall.
"""
import os

from lifecycle import maintenance as m, migration_config as cfg
from lifecycle import migration_publication as pub, migration_registry as reg
from lifecycle import migration_stage as stage, migration_guard as guard
from lifecycle import migration_host_storage as storage, migration_host_policy as policy
from lifecycle import migration_transaction as tx, migration_diagnostics as diagnostic
from lifecycle import package_operations as ops

Error = cfg.Error
SNAPSHOT = "detached-installation.json"


def read_snapshot(registry, plan, context):
    root = cfg.safe_dir(registry.root.parent, private=True)
    saved = reg.read(root / SNAPSHOT)
    if (not isinstance(saved, dict) or set(saved) != {"schema", "transaction", "configuration"}
            or saved["schema"] != 1 or saved["transaction"] != reg.reference(plan)):
        raise Error("Invalid detached installation configuration")
    m.validate_config(registry, plan, context, saved["configuration"])
    return saved


def allowed_mixture(actual, target):
    if set(actual) != pub.PATHS or set(target) != pub.PATHS:
        raise Error("Unexpected source inventory")
    for rel in actual:
        if actual[rel] != target[rel] and not (rel in cfg.NEW and actual[rel] is None):
            raise Error("Unexpected source bytes: " + rel)


def remove_sources(config, target, stopped):
    for rel in sorted(cfg.NEW, key=lambda p: (not p.endswith(".target"), p)):
        if stopped() is not True:
            raise Error("Deployment no longer stopped")
        actual = pub.inspect(config)
        allowed_mixture(actual, target)
        if actual[rel] is not None:
            raw, mode = pub.unpack(target[rel])
            if cfg.read_file(config / rel) != (raw, mode):
                raise Error("Source changed before removal")
            (config / rel).unlink()
            cfg.sync_dir((config / rel).parent)
    final = pub.inspect(config)
    allowed_mixture(final, target)
    if any(final[rel] is not None for rel in cfg.NEW):
        raise Error("Uninstall source removal incomplete")


def install_sources(config, target, stopped):
    for rel in sorted(cfg.NEW, key=lambda p: (not p.endswith(".sh"), p.endswith(".target"), p)):
        if stopped() is not True:
            raise Error("Deployment no longer stopped")
        actual = pub.inspect(config)
        allowed_mixture(actual, target)
        if actual[rel] is None:
            raw, mode = pub.unpack(target[rel])
            stage.atomic_install(config / rel, raw, mode)
    if pub.inspect(config) != target:
        raise Error("Reinstall source publication incomplete")


def run(config, registry, operation, cache_root, query, podman, system_query, host_check,
        ask, show, *, apply=False, interactive=False, lock=diagnostic.lock_runtime,
        manager_factory=policy.Manager, verify_policy=policy.verify):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    root = registry.root.parent
    marker = root / SNAPSHOT

    def current():
        host_check()
        if operation == "uninstall":
            if os.path.lexists(marker):
                raise Error("Retained uninstall snapshot exists; use reinstall before a new uninstall")
            plan, context, actual, _, _ = m.baseline(config, registry)
            review = m.review(config, registry, "stop", None, cache_root, query, podman, system_query)
            saved = {"schema": 1, "transaction": reg.reference(plan), "configuration": actual}
            state = review["deployment_state"]
            role = review["permitted_role"]
        elif operation == "reinstall":
            plan, context = m.accepted(registry)
            m.check_prerequisites(context, "backup", podman, system_query)
            saved = read_snapshot(registry, plan, context)
            actual = pub.inspect(config)
            allowed_mixture(actual, saved["configuration"])
            role = guard.verify(config)
            if role not in (None, "new"):
                raise Error("Legacy role permitted")
            # A partially detached configuration must never be started.
            # Reinstall accepts only stopped known states; it never stops
            # unrelated units or attempts to recover live application data.
            from lifecycle import migration_quiescence as quiet
            if any(query("show", unit, "-p", "ActiveState", "--value") != "inactive"
                   for unit in tx.OLD + tx.NEW):
                raise Error("Reinstall requires inactive application units")
            if quiet.jobs(query("list-jobs", "--no-legend", "--no-pager", "--plain")):
                raise Error("Deployment jobs queued")
            if quiet.names(podman("ps", "--all", "--format", "{{.Names}}")) & quiet.KNOWN:
                raise Error("Deployment containers still exist")
            volumes = m.effective_volumes(plan, saved["configuration"])
            if not set(volumes.values()) <= quiet.names(podman("volume", "ls", "--format", "{{.Name}}")):
                raise Error("Retained volumes missing")
            if not set(context["secret_names"]) <= quiet.names(podman("secret", "ls", "--format", "{{.Name}}")):
                raise Error("Retained secrets missing")
            state = "stopped"
        else:
            raise Error("Unsupported local installation operation")
        review = ops.seal({"schema": 1, "operation": operation, "transaction": reg.reference(plan),
                           "deployment_state": state, "permitted_role": role,
                           "configuration_sha256": cfg.core_build.canonical(actual),
                           "snapshot_sha256": cfg.core_build.canonical(saved),
                           "volumes": m.effective_volumes(plan, saved["configuration"]),
                           "persistent_data_deletion": False, "network_downloads": False,
                           "starts_deployment": False, "scope": "local M3 application sources only"})
        return review, plan, context, saved

    with lock():
        reviewed = current()
    if not apply:
        show(reviewed[0])
        return 0
    ops.approve(reviewed[0], operation.upper(), ask, show, interactive=interactive)
    with lock():
        if current() != reviewed:
            raise Error("Installation plan changed after approval")
        review, plan, context, saved = reviewed
        manager = manager_factory(root, config, query)
        def stopped():
            return storage.stopped(config, query, podman, plan, context["approved_ids"],
                                   allow_inactive_network=True)
        try:
            manager.fence_existing()
            if review["deployment_state"] != "stopped":
                manager.stop_role(tx.NEW)
            stopped()
            target = saved["configuration"]
            if operation == "uninstall":
                manager.command("daemon-reload")
                if verify_policy(config, target, query, check=stopped,
                                 allow_inactive_network=True).get("passed") is not True:
                    raise Error("Effective policy verification failed")
                reg.write(marker, saved)
                remove_sources(config, target, stopped)
                manager.command("daemon-reload")
                stopped()
            else:
                install_sources(config, target, stopped)
                manager.command("daemon-reload")
                if verify_policy(config, target, query, check=stopped,
                                 allow_inactive_network=True).get("passed") is not True:
                    raise Error("Effective policy verification failed")
                if manager.permit("new", stopped) is not True:
                    raise Error("New role permission not established")
                if read_snapshot(registry, plan, context) != saved:
                    raise Error("Snapshot changed before retirement")
                marker.unlink()
                cfg.sync_dir(root)
        except BaseException as error:
            diagnostic.note(error, "No data deletion attempted. Inspect status and retained configuration; "
                            "use explicit reinstall if the detach snapshot exists.")
            raise
        show({"operation": operation, "outcome": "passed", "deployment_state": "stopped",
              "persistent_data_preserved": True, "configuration_detached": operation == "uninstall",
              "retained_network_and_legacy_sources": True, "host_policy_changed": False})
        return 0
