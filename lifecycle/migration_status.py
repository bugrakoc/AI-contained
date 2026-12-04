# SPDX-License-Identifier: GPL-3.0-only
"""Read-only consolidated lifecycle status; independent observations."""
from lifecycle import migration_registry as reg, migration_guard as guard
from lifecycle import migration_transaction as tx, migration_runtime as runtime
from lifecycle import migration_quiescence as quiet
from lifecycle import migration_diagnostics as diagnostic, migration_config as cfg

Error=reg.Error


def report(config,registry,query,podman):
    errors=[]
    def observe(area,callback,default=None):
        try:
            return callback()
        except Exception as error:
            errors.append({"area":area,"error":diagnostic.detail(error)})
            return default

    def present(path):
        try:
            path.lstat()
            return True
        except FileNotFoundError:
            return False

    guarded=observe("guard presence",lambda:present(guard.selector_path(config)))
    registry_present=observe("registry presence",lambda:present(registry.root))
    role=None
    integrity="unknown"
    if guarded is True:
        marker=len(errors)
        role=observe("startup guard",lambda:guard.verify(config))
        integrity="verified" if len(errors)==marker else "failed"
    view=None
    transaction_integrity="absent" if registry_present is False else "unknown"
    transaction=None
    if registry_present is True:
        marker=len(errors)
        view=observe("transaction registry",registry.inspect)
        transaction_integrity="verified" if len(errors)==marker else "failed"
    names=observe("container inventory",lambda:quiet.names(podman("ps","--all","--format","{{.Names}}")))
    roles={}
    for candidate in ("legacy","new"):
        services={}
        for key,name in runtime.names_for(candidate).items():
            active=observe(name+" unit state",lambda:query("show",name+".service","-p","ActiveState","--value"))
            health=None
            if names is not None and name in names:
                health=observe(name+" container health",lambda:podman("container","inspect","--format","{{.State.Status}} {{.State.Health.Status}}",name))
            services[key]={"unit_state":active,"container_health":health}
        roles[candidate]=services
    healthy=[candidate for candidate,services in roles.items() if all(
        v=={"unit_state":"active","container_health":"running healthy"} for v in services.values())]
    detected=healthy[0] if len(healthy)==1 else None
    if guarded is False:
        remnants=observe("guard remnants",lambda:any(present(guard.guard_path(config,u).parent) for u in tx.OLD+tx.NEW))
        sources=observe("standardized source inventory",lambda:any(present(config/rel) for rel in cfg.NEW))
        managed=(registry_present is True or remnants is True or sources is True or
                 (names is not None and bool(names & set(runtime.names_for("new").values()))) or
                 any(v["unit_state"] not in (None,"inactive") for v in roles["new"].values()))
        if managed:
            integrity="missing"
            errors.append({"area":"startup guard","error":"Managed deployment lacks selector; inspect without mutation"})
        elif registry_present is False and remnants is False and sources is False:
            integrity="absent"
    if view is not None:
        def transaction_view():
            ref=view["reference"]
            journal=view["journal"]
            result={"reference":ref,"completed":journal["completed"],"pending":journal["pending"],
                    "recovery_data":view["recovery_data"],"activated":view["activation"] is not None,
                    "rolled_back":view["terminal"] is not None}
            rbpath=registry.directory(ref)/"rollback-journal.json"
            if present(rbpath):
                rb=reg.RollbackJournal(registry.directory(ref),ref,journal).read()
                result["rollback"]={"completed":rb["completed"],"pending":rb["pending"]}
            receipt=view["terminal"] or view["activation"]
            if receipt is not None:
                result["recorded_live_volumes"]=receipt["live_volumes"]
            return result
        marker=len(errors)
        transaction=observe("transaction journal",transaction_view)
        if len(errors)!=marker:
            transaction_integrity="failed"
    other=set(runtime.names_for("new" if detected=="legacy" else "legacy").values())
    # A completed rollback may intentionally retain the failed forward
    # journal's pending intent. The verified terminal receipt is decisive.
    transaction_ready=(transaction is None or
                       (transaction["rolled_back"] and detected=="legacy") or
                       (transaction["pending"] is None and transaction["activated"] and
                        not transaction["rolled_back"] and "rollback" not in transaction and detected=="new"))
    other_inactive=(detected is not None and all(v["unit_state"]=="inactive" for v in
                    roles["new" if detected=="legacy" else "legacy"].values()))
    healthy_single=(not errors and transaction_ready and other_inactive and names is not None and detected is not None and not (names & other)
                    and not (names & {"ai-contained-m1-webui","ai-contained-m1-core"})
                    and (integrity=="verified" and role==detected or integrity=="absent" and detected=="legacy")
                    and transaction_integrity in ("absent","verified"))
    next_action="inspect"
    if not errors and integrity in ("absent","verified"):
        if transaction is not None:
            if transaction["rolled_back"]:
                if healthy_single and detected=="legacy":
                    next_action="migrate"
            elif integrity=="verified":
                next_action="rollback"
        elif healthy_single and detected=="legacy":
            next_action="migrate"
    return {"schema":1,"read_only":True,"startup_fences_present":guarded,
            "guard_integrity":integrity,"permitted_role":role if integrity in ("verified","absent") else "unknown",
            "detected_healthy_role":detected,"single_healthy_deployment":healthy_single,
            "services_by_role":roles,"transaction":transaction,"transaction_integrity":transaction_integrity,
            "observation_errors":errors,"next_action":next_action,
            "scope":"Observed on-disk guard integrity, service health and retained records; not full runtime security verification"}
