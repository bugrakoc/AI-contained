# SPDX-License-Identifier: GPL-3.0-only
"""General runtime validation adapter, independent of historical reserve IDs."""
from lifecycle import migration_runtime as runtime, migration_mapping as mapping
from lifecycle import migration_host_storage as storage, migration_registry as registry
from lifecycle import migration_volume_backup as vol, install_checks

Error=registry.Error


def validate(config,root,role,plan,volumes,images,query,podman,system_query,approved_ids,mode,
             *,forward=None,probe=runtime.validate):
    registry.validate_plan(plan)
    volumes=mapping.checked(volumes)
    if role=="new":
        if forward is not None or volumes!=plan["source_volumes"] or images!=plan["candidate_images"]:
            raise Error("New runtime identity differs from plan")
    elif role=="legacy":
        if forward is None:
            raise Error("Missing rollback journal identity")
        registry.tx.validate_state(forward,plan["plan_sha256"])
        if volumes!=registry.rollback_mapping(plan,forward):
            raise Error("Legacy runtime mapping differs from rollback plan")
        if plan["source_hashes"].get("legacy_images")!=registry.cfg.core_build.canonical(images):
            raise Error("Legacy runtime images differ from plan")
    else:
        raise Error("Unsupported runtime role")
    if plan["source_hashes"].get("mode")!=registry.cfg.core_build.canonical(mode):
        raise Error("Runtime mode differs from plan")
    if plan["source_hashes"].get("external_approvals")!=registry.cfg.core_build.canonical(sorted(approved_ids)):
        raise Error("External consumer approvals differ from plan")
    if plan["source_hashes"].get("namespace")!=vol.namespace_digest(podman):
        raise Error("Runtime namespace differs from plan")
    if install_checks.hardware(system_query,mode)[1]:
        raise Error("Runtime hardware prerequisites changed")
    mapping.verify_live(podman,volumes,role)
    protected=storage.protected_names(podman,plan)
    report=probe(config,root,role,images,volumes,query,podman,
                 {"approved_stopped_external_ids":approved_ids},
                 protected_volumes=protected,mode=mode)
    if (not isinstance(report,dict) or report.get("passed") is not True
            or report.get("role")!=role or report.get("images")!=images
            or storage.protected_names(podman,plan)!=protected
            or mapping.verify_live(podman,volumes,role)!=volumes
            or plan["source_hashes"].get("namespace")!=vol.namespace_digest(podman)
            or install_checks.hardware(system_query,mode)[1]):
        raise Error("Runtime policy changed during validation")
    return report
