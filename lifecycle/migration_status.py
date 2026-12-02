# SPDX-License-Identifier: GPL-3.0-only
"""Read-only consolidated lifecycle status; no secret values or commands."""
import os
from lifecycle import migration_registry as reg, migration_guard as guard
from lifecycle import migration_transaction as tx, migration_runtime as runtime
from lifecycle import migration_quiescence as quiet

Error=reg.Error


def report(config,registry,query,podman):
    guarded=os.path.lexists(guard.selector_path(config))
    role=guard.verify(config) if guarded else None
    view=registry.inspect() if os.path.lexists(registry.root) else None
    names=quiet.names(podman("ps","--all","--format","{{.Names}}"))
    roles={}
    for candidate in ("legacy","new"):
        services={}
        for key,name in runtime.names_for(candidate).items():
            active=query("show",name+".service","-p","ActiveState","--value")
            health=None
            if name in names:
                health=podman("container","inspect","--format","{{.State.Status}} {{.State.Health.Status}}",name)
            services[key]={"unit_state":active,"container_health":health}
        roles[candidate]=services
    healthy=[candidate for candidate,services in roles.items() if all(
        v=={"unit_state":"active","container_health":"running healthy"} for v in services.values())]
    detected=healthy[0] if len(healthy)==1 else None
    other=set(runtime.names_for("new" if detected=="legacy" else "legacy").values())
    healthy_single=(detected is not None and not (names & other)
                    and not (names & {"ai-contained-m1-webui","ai-contained-m1-core"})
                    and (not guarded or role==detected))
    transaction=None
    next_action="inspect"
    if view is not None:
        ref=view["reference"]
        journal=view["journal"]
        transaction={"reference":ref,"completed":journal["completed"],"pending":journal["pending"],
                     "recovery_data":view["recovery_data"],"activated":view["activation"] is not None,
                     "rolled_back":view["terminal"] is not None}
        rbpath=registry.directory(ref)/"rollback-journal.json"
        if os.path.lexists(rbpath):
            rb=reg.RollbackJournal(registry.directory(ref),ref,journal).read()
            transaction["rollback"]={"completed":rb["completed"],"pending":rb["pending"]}
        next_action=("migrate-preview" if healthy_single and detected=="legacy" else "inspect") if view["terminal"] is not None else "rollback-preview"
        receipt=view["terminal"] or view["activation"]
        if receipt is not None:
            transaction["recorded_live_volumes"]=receipt["live_volumes"]
    elif healthy_single and detected=="legacy":
        next_action="migrate-preview"
    return {"schema":1,"read_only":True,"startup_fences_present":guarded,
            "permitted_role":role,"detected_healthy_role":detected,
            "single_healthy_deployment":healthy_single,"services_by_role":roles,
            "transaction":transaction,"next_action":next_action,
            "scope":"Observed service health and retained transaction records; not full runtime security verification"}
