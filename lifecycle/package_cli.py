# SPDX-License-Identifier: GPL-3.0-only
"""Host-side package command dispatcher. No activation interface."""
import os
from pathlib import Path

from lifecycle import candidate_review, adoption_preview, migration_registry, migration_status, package_state
from lifecycle import package_operations as ops, package_review as review
from lifecycle import package_apt_operations as apt_ops


def local_evidence(podman):
    """Check accepted immutable base; no Git history or historical archive dependency."""
    image, _ = candidate_review.reviewed_base(podman)
    return {"local_execution_identity_matches": True, "components": {
        "execution": {"image_id": image, "plan_sha256": adoption_preview.REVIEWED["execution"][1],
                      "platform": "linux/amd64"}}}


def run(operation, path, config, *, host_check, query, podman, exists,
        interactive, ask, show, allow_stopped=(), container_exists=None,
        keep_cache=False, cache_max_age=None, cache_max_size=None, no_cache=False):
    if operation not in ("request", "resolve-plan", "resolve", "plan", "acquire", "build-plan", "build"):
        raise ops.Error("Unsupported package operation")
    if operation in ("resolve", "acquire", "build") and not interactive:
        raise ops.Error("Interactive operator approval required")
    from lifecycle import cache_cleanup, cache_reuse, cache_retention, cache_eviction, migration_quiescence
    if no_cache and (keep_cache or cache_max_age is not None or cache_max_size is not None
                     or operation not in ("plan","acquire","build-plan","build")):
        raise ops.Error("--no-cache conflicts with retention overrides and applies to acquisition/build operations only")
    if (keep_cache or cache_max_age is not None or cache_max_size is not None) and operation != "build":
        raise ops.Error("Archive retention options apply to packages build only")
    if (cache_max_age is not None or cache_max_size is not None) and not keep_cache:
        raise ops.Error("Retention limits require --keep-cache")
    archive_policy = cache_retention.policy(keep_cache, cache_max_age, cache_max_size)
    approved = sorted(migration_quiescence.approved_ids(allow_stopped))
    if approved and operation not in ("resolve", "acquire", "build"):
        raise ops.Error("Stopped container exceptions apply only to mutating package operations")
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
        portable = base / "ai-contained"
        if os.path.lexists(portable / "installation.json"):
            from lifecycle import portable_packages
            observed,evidence,running = portable_packages.observe(portable,config,query,podman)
        else:
            evidence = local_evidence(podman)
            observed = migration_status.report(config, registry, query, podman)
        plan = (apt_ops.resolution_plan(value, evidence, observed) if resolving
                else backend.acquisition_plan(value, evidence, observed))
        image = plan["base"]["image_id"] if resolving else plan["review"]["base"]["image_id"]
        if "installation" not in observed:
            from lifecycle import maintenance
            running = maintenance.package_image(config, registry, observed, image, podman)
        if package_state.verify(observed, query, podman, running) != plan["deployment_state"]:
            raise ops.Error("Package deployment observation changed")
        if running != image:
            plan = ops.seal(dict({k:v for k,v in plan.items() if k != "plan_sha256"},
                                 running_execution_image=running))
        if not resolving:
            plan = ops.seal(dict({k:v for k,v in plan.items() if k != "plan_sha256"},
                                 archive_lifecycle=cache_retention.MANAGED))
            if no_cache:
                plan = ops.seal(dict({k:v for k,v in plan.items() if k != "plan_sha256"},archive_reuse=False))
            plan = cache_eviction.current_plan(ops.cache_path(),plan)
        return plan

    if operation in ("plan", "resolve-plan"):
        show(inspect())
        return 0
    root = ops.cache_path()
    cleanup_scope = {"scope": "newly-owned-disposable-resources-of-this-operation-only",
                     "stopped_external_container_ids": approved,
                     "archive_deletion_authorized": operation == "build", "image_deletion_authorized": False,
                     "diagnostics": {"structured_only":True,"rotate_count":3,"max_age_days":30,"max_bytes":20971520}}
    if operation == "build":
        cleanup_scope["archive_policy"] = archive_policy
        cleanup_scope["retire_unbuilt_on_failure"] = no_cache
    def cleanup(operation):
        complete=False
        try:
            host_check()
            if container_exists is None:
                raise ops.Error("Container existence adapter unavailable")
            complete=cache_cleanup.finish_new(root, operation, podman,
                                 lambda kind, ref: exists(ref) if kind == "image" else container_exists(ref),
                                 show, approved)
        finally:
            from lifecycle import cache_diagnostics
            try:
                cache_diagnostics.write(root,operation,complete)
            except Exception:
                show({"operation":"diagnostic-retention","recorded":False,
                      "reason":"Diagnostic ownership or rotation could not be verified"})
    # Subsequent mutating invocations surface older eligible bundles,
    # without silently deleting anything under a new package approval.
    if operation in ("resolve","acquire","build") and os.path.lexists(root):
        from lifecycle import migration_diagnostics
        with migration_diagnostics.lock_runtime():
            host_check()
            items=cache_eviction.candidates(root,lambda kind,ref: exists(ref) if kind=="image" else True)
            pending=cache_eviction.reasons(items)
            if pending:
                show({"operation":"cache-retention-advisory","read_only":True,
                      "retirement_candidates":[{"slot":k,"reason":v} for k,v in sorted(pending.items())],
                      "next_action":"cache clean --dry-run","deletion_authorized":False})
    if operation == "resolve":
        apt_ops.resolve(root, inspect, ask, show, interactive=interactive,
                        cleanup=cleanup, cleanup_scope=cleanup_scope)
    elif operation == "build-plan":
        plan = inspect()
        from lifecycle import migration_diagnostics
        with migration_diagnostics.lock_runtime():
            if inspect() != plan:
                raise ops.Error("Package plan changed before build preview")
            cache_reuse.verified(root, plan, backend)
            show(backend.build_plan(root, plan))
    elif operation == "acquire":
        backend.acquire(root, inspect, ask, show, interactive=interactive, reuse=True,
                        cleanup=cleanup, cleanup_scope=cleanup_scope)
    elif operation == "build":
        backend.build(root, inspect, ask, show, podman, exists, interactive=interactive,
                      reuse=True, cleanup=cleanup, cleanup_scope=cleanup_scope)
    return 0
