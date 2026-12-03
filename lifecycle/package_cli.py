# SPDX-License-Identifier: GPL-3.0-only
"""Host-side package command dispatcher. No activation interface."""
import os
from pathlib import Path

from lifecycle import build_evidence, migration_registry, migration_status, migration_runtime, preview
from lifecycle import package_operations as ops, package_review as review
from lifecycle import package_apt_operations as apt_ops


def run(operation, path, config, *, host_check, query, podman, exists,
        interactive, ask, show):
    if operation not in ("request", "resolve-plan", "resolve", "plan", "acquire", "build-plan", "build"):
        raise ops.Error("Unsupported package operation")
    if operation in ("resolve", "acquire", "build") and not interactive:
        raise ops.Error("Interactive operator approval required")
    if operation == "request":
        show(review.request_report(ops.read_review(path)))
        return 0
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not base.is_absolute():
        raise ops.Error("XDG_DATA_HOME must be absolute")
    registry = migration_registry.Registry(base / "ai-contained/backups/migration-transactions")

    resolving = operation in ("resolve-plan", "resolve")
    initial = ops.read_review(path)
    if resolving:
        requested = review.request(initial)
        backend = apt_ops
    else:
        requested, _ = review.parse_review(initial)
        backend = apt_ops if requested["ecosystem"] == "apt" else ops

    def inspect():
        host_check()
        value = ops.read_review(path)
        evidence = build_evidence.check(podman)
        observed = migration_status.report(config, registry, query, podman)
        plan = (apt_ops.resolution_plan(value, evidence, observed) if resolving
                else backend.acquisition_plan(value, evidence, observed))
        image = plan["base"]["image_id"] if resolving else plan["review"]["base"]["image_id"]
        active = podman("container", "inspect", "--format", "{{.Image}}",
                        migration_runtime.names_for("new")["execution"])
        if preview.normalize_id(active) != image:
            raise ops.Error("Running Execution image differs from reviewed base")
        return plan

    if operation in ("plan", "resolve-plan"):
        show(inspect())
        return 0
    root = ops.cache_path()
    if operation == "resolve":
        apt_ops.resolve(root, inspect, ask, show, interactive=interactive)
    elif operation == "build-plan":
        show(backend.build_plan(root, inspect()))
    elif operation == "acquire":
        backend.acquire(root, inspect, ask, show, interactive=interactive)
    elif operation == "build":
        backend.build(root, inspect, ask, show, podman, exists, interactive=interactive)
    return 0
