# SPDX-License-Identifier: GPL-3.0-only
"""Host-side package command dispatcher. No activation interface."""
import os
from pathlib import Path

from lifecycle import build_evidence, migration_registry, migration_status, migration_runtime, preview
from lifecycle import package_operations as ops, package_review as review


def run(operation, path, config, *, host_check, query, podman, exists,
        interactive, ask, show):
    if operation not in ("request", "plan", "acquire", "build-plan", "build"):
        raise ops.Error("Unsupported package operation")
    if operation in ("acquire", "build") and not interactive:
        raise ops.Error("Interactive operator approval required")
    if operation == "request":
        show(review.request_report(ops.read_review(path)))
        return 0
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not base.is_absolute():
        raise ops.Error("XDG_DATA_HOME must be absolute")
    registry = migration_registry.Registry(base / "ai-contained/backups/migration-transactions")

    def inspect():
        host_check()
        value = ops.read_review(path)
        evidence = build_evidence.check(podman)
        observed = migration_status.report(config, registry, query, podman)
        plan = ops.acquisition_plan(value, evidence, observed)
        active = podman("container", "inspect", "--format", "{{.Image}}",
                        migration_runtime.names_for("new")["execution"])
        if preview.normalize_id(active) != plan["review"]["base"]["image_id"]:
            raise ops.Error("Running Execution image differs from reviewed base")
        return plan

    if operation == "plan":
        host_check()
        value = ops.read_review(path)
        requested, _ = review.parse_review(value)
        if requested["ecosystem"] == "apt":
            show(review.plan_report(value, build_evidence.check(podman)))
        else:
            show(inspect())
        return 0
    root = ops.cache_path()
    if operation == "build-plan":
        show(ops.build_plan(root, inspect()))
    elif operation == "acquire":
        ops.acquire(root, inspect, ask, show, interactive=interactive)
    elif operation == "build":
        ops.build(root, inspect, ask, show, podman, exists, interactive=interactive)
    return 0
