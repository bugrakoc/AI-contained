# SPDX-License-Identifier: GPL-3.0-only
"""Explicit scoped recovery of M3.5 journal publication and stopped runs.

No archive, stage, image, volume, or unrelated container deletion. A
failed or interrupted Podman call may outlive the CLI's lifecycle lock.
The absence of a named container is not proof of process quiescence.
"""
import json
import os

from lifecycle import cache_inventory as inventory, cache_ownership as own
from lifecycle import core_build, execution_build as old, migration_diagnostics
from lifecycle import package_operations as ops, package_review, preview

Error = core_build.BuildError


def find(root, operation_id):
    if not isinstance(operation_id, str) or not own.IDENTITY.fullmatch(operation_id):
        raise Error("Expected full operation ID")
    ops.private_root(root)
    rows, _ = own.records(root)
    matches = [row for row in rows if row["id"] == operation_id]
    if len(matches) != 1:
        raise Error("Operation record or exact stage identity unavailable")
    return matches[0]


def stopped_container(root, row, query, exists):
    cid = row["container_id"]
    if not cid:
        return None, "No immutable container ID retained; preserve resources"
    if not exists("container", cid):
        return None, "Recorded container absent; process quiescence not established"
    raw = query("container", "inspect", "--format", "{{json .}}", cid)
    if len(raw) > 1024 * 1024:
        raise Error("Unexpected container inspection size")
    try:
        data = json.loads(raw, object_pairs_hook=package_review.unique_object,
                          parse_constant=lambda _: package_review.fail("Invalid inspect JSON constant"))
        if (data["Id"] != cid or data["Name"].removeprefix("/") != row["container"]
                or data["Config"]["Labels"].get(own.LABEL) != row["id"]):
            return None, "Container ID, name or ownership label differs"
        state = data["State"]
        if (state["Status"] not in ("exited", "stopped")
                or any(state.get(key) is not False for key in ("Running", "Paused", "Restarting"))
                or type(state.get("Pid")) is not int or state["Pid"] != 0):
            return None, "Container is not verified stopped"
        stage = root / row["stage"]
        expected = {(str(stage / "bundle"), "/bundle")}
        if row["kind"] == "apt-acquire":
            expected.add((str(stage / "acquire.py"), "/opt/ai-contained/apt-acquire-v1.py"))
        elif row["kind"] == "apt-resolve":
            expected.add((str(stage / "resolve.py"), "/opt/ai-contained/apt-resolve-v1.py"))
        mounts = data["Mounts"]
        if (not isinstance(mounts, list) or len(mounts) != len(expected)
                or any(m.get("Type") != "bind" for m in mounts)
                or {(m["Source"], m["Destination"]) for m in mounts} != expected):
            return None, "Container mount layout differs; preserve resources"
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None, "Unexpected container inspection; preserve resources"
    return {"container_id": cid, "container_name": row["container"],
            "state": state["Status"], "bind_mounts": [list(x) for x in sorted(expected)]}, None


def publication(root, row, query):
    kind = row["kind"]
    if kind.endswith("-acquire"):
        if row["observation"] != "publication-pending":
            return None
        verified = inventory.acquisition(root / row["slot"])
        if verified["id"] != row["plan_sha256"] or verified["kind"] != kind.split("-")[0]:
            raise Error("Interrupted acquisition receipt identity differs")
        return {"target": row["slot"], "image_id": None}
    if kind == "apt-resolve":
        stage = root / row["stage"]
        if not os.path.lexists(stage / "resolution.json"):
            return None
        verified = inventory.resolution(stage)
        if verified["plan_sha256"] != row["plan_sha256"]:
            raise Error("Interrupted resolution receipt identity differs")
        return {"target": row["stage"], "image_id": None}
    if kind.endswith("-build"):
        slot = root / row["slot"]
        if not os.path.lexists(slot / "build.json"):
            return None
        verified = inventory.acquisition(slot)
        if (verified["build_record"] != "verified"
                or verified.get("build_plan_sha256") != row["plan_sha256"]
                or verified.get("candidate") != row["candidate"]
                or verified["kind"] != kind.split("-")[0]):
            raise Error("Interrupted build receipt identity differs")
        image = verified["image_id"]
        iid = preview.normalize_id(old.regular(root / row["stage"] / "image-id", 256).decode("ascii").strip())
        info = core_build.image_info(query, row["candidate"])
        if (iid != image or preview.normalize_id(info["id"]) != image
                or (info["os"], info["arch"]) != ("linux", "amd64")
                or core_build.image_info(query, image) != info):
            raise Error("Interrupted candidate immutable identity differs")
        config, labels = ops.image_config(query, image)
        base = inventory.record(slot / "acquisition.json")["plan"]["review"]["base"]["image_id"]
        if (config != ops.image_config(query, base)[0]
                or labels.get(own.LABEL) != row["id"]
                or labels.get("io.ai-contained.component") != "execution"
                or labels.get("io.ai-contained.package-plan") != row["plan_sha256"]):
            raise Error("Interrupted candidate configuration or labels differ")
        return {"target": row["slot"], "image_id": image}
    return None


def plan(root, operation_id, query, exists):
    row = find(root, operation_id)
    body = {"schema": 1, "operation": "scoped-cache-recovery-v1",
            "operation_id": operation_id, "record_sha256": row["record_sha256"],
            "phase": row["phase"], "action": None, "resource": None,
            "reason": "No recovery action proven safe",
            "archive_deletion_authorized": False, "activation_authorized": False}
    if row["phase"] == "returned":
        result = publication(root, row, query)
        if result is not None:
            body.update(action="reconcile-publication", resource=result,
                        reason="Verified durable publication; update only the operation journal")
        else:
            body["reason"] = "No verified completed publication; retain stage"
    elif row["phase"] == "running" and row["container"] is not None:
        result, reason = stopped_container(root, row, query, exists)
        if result is not None:
            body.update(action="remove-stopped-container", resource=result,
                        reason="Exact stopped disposable container verified; retain stage and journal")
        else:
            body["reason"] = reason
    elif row["phase"] == "published":
        body["reason"] = "Operation already published"
    elif row["phase"] == "running":
        body["reason"] = "Interrupted build; builder and image cleanup not authorized"
    else:
        body["reason"] = "Incomplete stage; no deletion authorized"
    return ops.seal(body)


def run(root, operation_id, query, exists, host_check, ask, show, *,
        interactive, apply=False, lock=migration_diagnostics.lock_runtime):
    if apply and not interactive:
        raise Error("Interactive operator approval required")
    with lock():
        host_check()
        reviewed = plan(root, operation_id, query, exists)
    if not apply:
        show(reviewed)
        return 0
    if reviewed["action"] is None:
        raise Error("No verified scoped recovery action; inspect recovery plan")
    ops.approve(reviewed, "RECOVER-CACHE", ask, show, interactive=interactive)
    with lock():
        host_check()
        if plan(root, operation_id, query, exists) != reviewed:
            raise Error("Cache recovery plan changed after approval")
        row = find(root, operation_id)
        resource = reviewed["resource"]
        if reviewed["action"] == "reconcile-publication":
            own.reconcile(root, row, resource["target"], resource["image_id"])
            outcome = "journal-publication-reconciled"
        elif reviewed["action"] == "remove-stopped-container":
            cid = resource["container_id"]
            # Never force, remove volumes, use a prefix/name, or ignore an
            # error. Podman itself refuses removal if the container is active.
            query("container", "rm", cid)
            if exists("container", cid):
                raise Error("Container removal not verified")
            outcome = "exact-stopped-container-removed"
        else:
            raise Error("Unsupported cache recovery action")
        show({"schema": 1, "operation_id": operation_id,
              "plan_sha256": reviewed["plan_sha256"], "outcome": outcome,
              "stage_deleted": False, "archive_deleted": False,
              "image_deleted": False, "activation_authorized": False,
              "further_recovery_required": outcome == "exact-stopped-container-removed"})
    return 0
