# SPDX-License-Identifier: GPL-3.0-only
"""Read-only package maintenance eligibility for active or stopped local M3.

No start, stop, fencing, network or data-volume operation. This is a
cooperative snapshot, not proof against arbitrary same-UID host code.
"""
from lifecycle import core_build, migration_quiescence as quiet
from lifecycle import migration_transaction as tx, migration_runtime as runtime, preview

Error = core_build.BuildError


def portable_binding(value):
    from lifecycle import migration_registry as reg
    if (not isinstance(value,dict) or set(value)!={"identity","base"}
            or not isinstance(value["identity"],str) or not reg.ID.fullmatch(value["identity"])
            or not isinstance(value["base"],dict) or set(value["base"])!={"image_id","plan_sha256","platform"}
            or value["base"]["platform"]!="linux/amd64"
            or not all(reg.valid_digest(value["base"][k]) for k in ("image_id","plan_sha256"))):
        raise Error("Invalid portable package installation binding")
    return value


def binding(observed):
    if "installation" in observed:
        return {"installation":portable_binding(observed["installation"])}
    return {"transaction":observed["transaction"]}


def mode(observed):
    if "installation" in observed:
        portable_binding(observed["installation"])
        if set(observed)!={"installation","deployment_state"} or observed["deployment_state"] not in ("active","stopped"):
            raise Error("Healthy or fully stopped portable deployment required")
        return observed["deployment_state"]
    transaction = observed.get("transaction")
    if (observed.get("permitted_role") != "new"
            or observed.get("transaction_integrity") != "verified"
            or observed.get("guard_integrity") != "verified"
            or not isinstance(transaction, dict)
            or transaction.get("completed") != list(tx.STEPS)
            or transaction.get("activated") is not True
            or transaction.get("rolled_back") is not False
            or "pending" not in transaction or transaction["pending"] is not None
            or "rollback" in transaction
            or observed.get("observation_errors") != []):
        raise Error("Completed verified M3 transaction required for package maintenance")
    if (observed.get("single_healthy_deployment") is True
            and observed.get("detected_healthy_role") == "new"):
        return "active"
    if (observed.get("single_healthy_deployment") is False
            and observed.get("detected_healthy_role") is None):
        roles = observed.get("services_by_role")
        if (isinstance(roles, dict) and set(roles) == {"legacy", "new"}
                and all(isinstance(rows, dict) and set(rows) == {"inference","webui","execution"}
                        and all(v == {"unit_state":"inactive","container_health":None}
                                for v in rows.values()) for rows in roles.values())):
            return "stopped"
    raise Error("Package maintenance requires healthy M3 or a completely stopped deployment")


def verify(observed, query, podman, image):
    state = mode(observed)
    if state == "active":
        active = podman("container", "inspect", "--format", "{{.Image}}",
                        runtime.names_for("new")["execution"])
        if preview.normalize_id(active) != image:
            raise Error("Running Execution image differs from reviewed base")
        return state
    # Status covers three component units per role. Also check the complete
    # fenced unit set, queued jobs and exact project container inventory.
    # The retained bridge itself need not be active for offline maintenance.
    def snapshot():
        states = {unit: query("show", unit, "-p", "ActiveState", "--value")
                  for unit in tx.OLD + tx.NEW}
        pending = quiet.jobs(query("list-jobs", "--no-legend", "--no-pager", "--plain"))
        present = quiet.names(podman("ps", "--all", "--format", "{{.Names}}")) & quiet.KNOWN
        if any(v != "inactive" for v in states.values()) or pending or present:
            raise Error("Stopped package maintenance requires inactive units, no queued jobs or deployment containers")
        return states
    first = snapshot()
    if snapshot() != first:
        raise Error("Stopped deployment observation changed")
    return state
