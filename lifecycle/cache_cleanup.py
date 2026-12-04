# SPDX-License-Identifier: GPL-3.0-only
"""Abort, clean, retry. No operation resumption or publication reconciliation.

Only private, identity-bound disposable stages, exact stopped run
containers and eligible managed archive bundles are removable. Complete
receipts, slot directories, images and persistent data are preserved. All callers hold
the canonical lifecycle lock during observation/mutation.
"""
import json
import os
from pathlib import Path
import shutil
import stat

from lifecycle import cache_inventory as inventory, cache_ownership as own
from lifecycle import core_build, migration_diagnostics, migration_quiescence as quiet
from lifecycle import package_operations as ops, package_review

Error = core_build.BuildError
MAX_TREE = 4096
MAX_DEPTH = 12
MAX_CONTAINERS = 1024
MAX_MOUNT_SOURCES = 4096


def stopped_container(root, row, query, exists):
    if row["phase"] not in ("running", "failed", "returned") or row["observation"] != "identity-matches":
        return None, "No verified disposable run stage"
    cid = row["container_id"]
    if not cid:
        return None, "No immutable container ID retained; preserve resources"
    if not exists("container", cid):
        return None, "Recorded container absent; process quiescence not established"
    fmt = ('{"Id":{{json .ID}},"Name":{{json .Name}},'
           '"Config":{"Labels":{{json .Config.Labels}}},'
           '"State":{{json .State}},"Mounts":{{json .Mounts}},'
           '"RestartPolicy":{{json .HostConfig.RestartPolicy.Name}}}')
    raw = query("container", "inspect", "--format", fmt, cid)
    if len(raw) > 1024 * 1024:
        raise Error("Unexpected container inspection size")
    try:
        data = json.loads(raw, object_pairs_hook=package_review.unique_object,
                          parse_constant=lambda _: package_review.fail("Invalid inspect JSON constant"))
        if (data["Id"] != cid or data["Name"].removeprefix("/") != row["container"]
                or data["Config"]["Labels"].get(own.LABEL) != row["id"]):
            return None, "Container ID, name or ownership label differs"
        state = data["State"]
        if data["RestartPolicy"] not in ("", "no"):
            return None, "Container restart policy is not disabled"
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


def mount_id(fd):
    # Linux mount IDs distinguish same-device bind mounts too.
    with open("/proc/self/fdinfo/" + str(fd), encoding="ascii") as stream:
        for line in stream:
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
    raise Error("Filesystem mount identity unavailable")


def tree(stage, expected):
    """Bounded metadata snapshot; no symlinks, hardlinks or mount crossing."""
    if not shutil.rmtree.avoids_symlink_attacks:
        raise Error("Safe directory removal unavailable")
    parent = os.open(stage.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    rows = []
    def visit(fd, relative, mount, depth):
        if depth > MAX_DEPTH or len(rows) >= MAX_TREE:
            raise Error("Disposable stage tree exceeds cleanup limit")
        info = os.fstat(fd)
        if (info.st_uid != os.getuid() or info.st_mode & 0o022
                or mount_id(fd) != mount):
            raise Error("Unsafe stage owner, permissions or mount")
        directory = stat.S_ISDIR(info.st_mode)
        if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise Error("Unsafe disposable stage entry")
        rows.append([relative, info.st_dev, info.st_ino, info.st_mode,
                     info.st_size, info.st_mtime_ns, info.st_ctime_ns])
        if directory:
            with os.scandir(fd) as entries:
                names = []
                for entry in entries:
                    if len(names) >= MAX_TREE:
                        raise Error("Disposable stage tree exceeds cleanup limit")
                    names.append(entry.name)
            for name in sorted(names):
                # O_PATH avoids opening devices/FIFOs and permits fstat.
                child = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    kind = os.fstat(child).st_mode
                    if stat.S_ISDIR(kind):
                        real = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                        try:
                            if os.fstat(real) != os.fstat(child):
                                raise Error("Disposable stage directory changed")
                            visit(real, relative + "/" + name, mount, depth + 1)
                        finally:
                            os.close(real)
                    else:
                        visit(child, relative + "/" + name, mount, depth + 1)
                finally:
                    os.close(child)
    try:
        fd = os.open(stage.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if [info.st_dev, info.st_ino] != expected:
                raise Error("Disposable stage identity changed")
            visit(fd, ".", mount_id(parent), 0)
        finally:
            os.close(fd)
    finally:
        os.close(parent)
    return {"entries": len(rows), "tree_sha256": core_build.canonical(rows)}


def consumers(stage, query, allowed=(), allow_stopped=()):
    # Inspect every local container, including external storage/build
    # containers. An uninspectable external container blocks deletion.
    def ids():
        rows = query("ps", "--all", "--external", "--no-trunc", "--format", "{{.ID}}").splitlines()
        if (len(rows) > MAX_CONTAINERS or len(set(rows)) != len(rows)
                or any(not own.HASH.fullmatch(row) for row in rows)):
            raise Error("Invalid local container inventory")
        return set(rows)
    approved = quiet.approved_ids(allow_stopped)
    before = ids()
    sources = []
    volumes = {}
    for cid in sorted(before):
        if cid in allowed:
            continue
        mounts = json.loads(query("container", "inspect", "--format", "{{json .Mounts}}", cid))
        if mounts is None:
            mounts = []
        if not isinstance(mounts, list):
            raise Error("Unknown container mount inventory")
        for mount in mounts:
            if not isinstance(mount, dict):
                raise Error("Unknown container mount")
            kind = mount.get("Type")
            if kind == "tmpfs":
                continue
            if kind not in ("bind", "volume"):
                raise Error("Unknown container mount type")
            source = mount.get("Source")
            if not isinstance(source, str) or not Path(source).is_absolute():
                raise Error("Unknown mount source")
            sources.append((cid, source))
            if kind == "volume":
                name = mount.get("Name")
                if not isinstance(name, str) or not quiet.NAME.fullmatch(name):
                    raise Error("Unknown volume identity")
                if name not in volumes:
                    fmt = '{"name":{{json .Name}},"driver":{{json .Driver}},"options":{{json .Options}}}'
                    data = json.loads(query("volume", "inspect", "--format", fmt, name))
                    if not isinstance(data, dict) or data.get("name") != name or data.get("driver") != "local":
                        raise Error("Unknown volume driver or identity")
                    options = data.get("options")
                    if options is None:
                        options = {}
                    if not isinstance(options, dict):
                        raise Error("Unknown volume options")
                    # A local bind-backed named volume may alias the cache
                    # without exposing that alias in container Mounts.Source.
                    device = options.get("device")
                    if options and (not isinstance(device, str) or not Path(device).is_absolute()
                                    or not set(options) <= {"device", "type", "o"}
                                    or options.get("type") not in ("none", "bind")
                                    or "bind" not in str(options.get("o", "")).split(",")):
                        raise Error("Unreviewed local volume options")
                    volumes[name] = device
                if volumes[name] is not None:
                    sources.append((cid, volumes[name]))
            if len(sources) > MAX_MOUNT_SOURCES:
                raise Error("Mount inventory exceeds cleanup limit")
    # Resolve aliases in the rootless storage namespace, using the same
    # constant metadata-only adapter as migration quiescence.
    matches = {}
    for start in range(0, len(sources), 32):
        batch = sources[start:start+32]
        paths = [str(stage)] + [source for _, source in batch]
        resolved = json.loads(query("unshare", "python3", "-B", "-c", quiet.RESOLVE, json.dumps(paths)))
        if (not isinstance(resolved, list) or len(resolved) != len(paths)
                or any(not isinstance(p, str) or not Path(p).is_absolute() for p in resolved)):
            raise Error("Invalid canonical mount inventory")
        for (cid, source), canonical in zip(batch, resolved[1:]):
            if quiet.overlaps(source, stage) or quiet.overlaps(canonical, resolved[0]):
                matches.setdefault(cid, set()).add((source, canonical))
    # Never skip mount inspection for an approved external ID. The
    # exception applies only to a verified stopped overlapping consumer.
    accepted = []
    def external_identity(cid):
        fmt = ('{"name":{{json .Name}},'
               '"operation_label":{{json (index .Config.Labels "io.ai-contained.cache-operation")}},'
               '"component_label":{{json (index .Config.Labels "io.ai-contained.component")}}}')
        data = json.loads(query("container", "inspect", "--format", fmt, cid))
        if not isinstance(data, dict) or set(data) != {"name", "operation_label", "component_label"}:
            raise Error("Unexpected external container identity")
        name = data["name"]
        if not isinstance(name, str) or not quiet.NAME.fullmatch(name.removeprefix("/")):
            raise Error("Invalid external container name")
        name = name.removeprefix("/")
        if (name in quiet.KNOWN or name.startswith("ai-contained-")
                or data["operation_label"] not in ("", None)
                or data["component_label"] not in ("", None)):
            raise Error("Project containers cannot receive external cleanup exceptions")
        return name
    for cid in sorted(matches):
        if cid not in approved:
            continue
        name = external_identity(cid)
        state = quiet.stopped_state(query, cid)
        if state["id"] != cid or not quiet.safely_stopped(state):
            continue
        accepted.append({"container_id": cid, "container_name": name,
                         "state": state, "overlapping_sources": [list(s) for s in sorted(matches[cid])]})
    # Check the exact stopped state again after the inventory observation.
    if ids() != before:
        raise Error("Container inventory changed during cleanup preview")
    for item in accepted:
        cid = item["container_id"]
        if (external_identity(cid) != item["container_name"]
                or quiet.stopped_state(query, cid) != item["state"]):
            raise Error("Approved stopped consumer changed during inspection")
    return {"blocking_consumers": len(set(matches) - {item["container_id"] for item in accepted}),
            "approved_stopped_consumers": accepted}


def stage_action(root, row, query, exists, removable, allow_stopped=()):
    stage = root / row["stage"]
    phase = row["phase"]
    cleanup = row.get("stage_cleanup", "none")
    if row["schema"] != 2:
        return None, "Earlier ownership schema retained"
    if cleanup == "done":
        return None, None
    if phase == "intent":
        return None, "Unbound intent retained"
    if phase == "published" and not row["kind"].endswith("-build"):
        return None, None
    if row["observation"] == "publication-pending":
        return None, "Already published archive slot retained; no reconciliation"
    if phase == "running" and row["boot_id"] == own.boot_id():
        return None, "Interrupted runner may still be active; stage retained until reboot"
    if phase != "published" and os.path.lexists(stage / "resolution.json"):
        return None, "Resolution receipt retained; no reconciliation"
    if os.path.lexists(stage / "acquisition.json"):
        return None, "Acquisition receipt retained; no reconciliation"
    # A completed receipt is durable evidence even when the operation did
    # not advance its journal. Candidate/image cleanup is separate.
    if row["kind"].endswith("-build"):
        slot = root / row["slot"]
        if phase == "published":
            receipt = inventory.acquisition(slot)
            if (receipt["build_record"] != "verified"
                    or receipt.get("build_plan_sha256") != row["plan_sha256"]
                    or receipt.get("image_id") != row["image_id"]
                    or receipt.get("candidate") != row["candidate"]):
                return None, "Published build receipt differs; preserve context"
        elif os.path.lexists(slot / "build.json") or exists("image", row["candidate"]):
            return None, "Build receipt or candidate exists; preserve evidence and context"
        elif cleanup == "none" and row["observation"] == "identity-matches":
            from lifecycle import cache_images
            image = cache_images.retained_identity(stage)
            if image and exists("image",image):
                return None, "Untagged or renamed output image remains; preserve evidence"
    if row["container"]:
        cid = row["container_id"]
        if exists("container", row["container"]) and not removable:
            return None, "Named container still exists or identity unverified"
        if cid and exists("container", cid) and not removable:
            return None, "Recorded container still exists or identity unverified"
    if cleanup == "started" and row["observation"] == "cleanup-pending":
        return {"action": "finish-stage-cleanup", "stage": row["stage"]}, None
    if row["observation"] != "identity-matches":
        return None, "Disposable stage identity unavailable"
    observed = consumers(stage, query, allowed=(() if not removable else (removable["container_id"],)),
                         allow_stopped=allow_stopped)
    if observed["blocking_consumers"]:
        return None, "Container bind consumer overlaps disposable stage"
    return dict(tree(stage, row["stage_identity"]), action="remove-stage",
                stage=row["stage"], stage_identity=row["stage_identity"],
                approved_stopped_consumers=observed["approved_stopped_consumers"]), None


def plan(root, query, exists, allow_stopped=(), only_operation=None, discard=()):
    approved = sorted(quiet.approved_ids(allow_stopped))
    discard = tuple(discard)
    if len(set(discard)) != len(discard) or any(not own.HASH.fullmatch(x) for x in discard):
        raise Error("Archive discard requires unique full acquisition plan digests")
    if only_operation is not None and discard:
        raise Error("Explicit archive discard cannot be automatic")
    body = {"schema": 1, "operation": "scoped-cache-clean-v1",
            "actions": [], "retained": [], "blockers": [],
            "requested_stopped_container_ids": approved,
            "requested_discard_slots": sorted(discard),
            "persistent_data_deletion_authorized": False,
            "archive_deletion_authorized": False, "image_deletion_authorized": False, "activation_authorized": False}
    if not os.path.lexists(root):
        if discard:
            raise Error("Requested discard slot unavailable")
        return ops.seal(body)
    ops.private_root(root)
    rows, blockers = own.records(root)
    if only_operation is not None:
        if not own.IDENTITY.fullmatch(only_operation):
            raise Error("Invalid scoped cleanup operation ID")
        rows = [row for row in rows if row["id"] == only_operation]
        if len(rows) != 1:
            raise Error("New operation ownership unavailable for cleanup")
        # Do not treat unrelated unresolved operations as deletion targets.
        blockers = [b for b in blockers if b == "Unresolved owned operation: " + only_operation
                    or not b.startswith("Unresolved owned operation: ")]
    body["blockers"] = blockers
    for row in rows:
        action = {"operation_id": row["id"], "record_sha256": row["record_sha256"]}
        removable = None
        if (row["phase"] != "published" and row["container_id"]
                and exists("container", row["container_id"])):
            removable, reason = stopped_container(root, row, query, exists)
            if removable:
                body["actions"].append(dict(action, action="remove-stopped-container", resource=removable))
            else:
                body["retained"].append(dict(action, reason=reason))
        # Candidate removal requires its own explicit cache-clean approval.
        # Do not assume its postcondition when planning stage removal.
        if only_operation is None and row["kind"].endswith("-build") and row["phase"] != "published":
            from lifecycle import cache_images
            try:
                candidate, reason = cache_images.action(root,row,query,exists)
                if candidate:
                    body["actions"].append(dict(action,**candidate))
                    body["image_deletion_authorized"] = True
                    continue
                if reason:
                    body["retained"].append(dict(action,reason=reason))
            except (OSError,Error,ValueError,TypeError,KeyError,RuntimeError,AttributeError):
                body["retained"].append(dict(action,reason="Failed candidate ownership or consumer verification failed"))
        try:
            stage, reason = stage_action(root, row, query, exists, removable, approved)
            if stage:
                body["actions"].append(dict(action, **stage))
            elif reason:
                body["retained"].append(dict(action, reason=reason))
        except (OSError, Error, ValueError, TypeError, KeyError, RuntimeError):
            body["retained"].append(dict(action, reason="Stage safety or consumer verification failed"))
    # Archive disposal is a separate action after stage cleanup. Never
    # predict a future stage cleanup postcondition in the same plan.
    from lifecycle import cache_retention
    for row in rows:
        try:
            archive, reason = cache_retention.action(root, row, query, approved)
            if archive:
                body["actions"].append(dict(archive, operation_id=row["id"],
                                            record_sha256=row["record_sha256"]))
                body["archive_deletion_authorized"] = True
            elif reason:
                body["retained"].append({"operation_id":row["id"],
                                         "record_sha256":row["record_sha256"], "reason":reason})
        except (OSError, Error, ValueError, TypeError, KeyError, RuntimeError):
            body["retained"].append({"operation_id":row["id"],
                                     "record_sha256":row["record_sha256"],
                                     "reason":"Archive disposal verification failed"})
    from lifecycle import cache_eviction
    if only_operation is None:
        items = cache_eviction.candidates(root, exists)
    elif rows[0]["kind"].endswith("-build") and rows[0]["phase"] != "published" and rows[0].get("stage_cleanup") == "done":
        items = cache_eviction.candidates(root, exists, only_slot=rows[0]["slot"])
    else:
        items = []
    reasons = cache_eviction.reasons(items, discard)
    if set(discard) - set(reasons):
        raise Error("Requested discard is not a verified unbuilt managed slot")
    for item in items:
        owner = item["owner"]
        reason = reasons.get(owner["slot"])
        if not reason:
            continue
        # Automatic cleanup may retire only this no-cache failed build's
        # own acquisition. Older slots and retention victims need review.
        if only_operation is not None and (reason != "no-cache" or
                only_operation not in {r["id"] for r in item["builds"]}):
            continue
        bound = {"operation_id":owner["id"],"record_sha256":owner["record_sha256"]}
        try:
            action, blocked = cache_eviction.action(root,item,reason,query,approved)
            if action:
                body["actions"].append(dict(action,**bound))
                body["archive_deletion_authorized"] = True
            elif blocked:
                body["retained"].append(dict(bound,reason=blocked))
        except (OSError, Error, ValueError, TypeError, KeyError, RuntimeError):
            body["retained"].append(dict(bound,reason="Archive retirement safety verification failed"))
    return ops.seal(body)


def apply_stage(root, row, action, query, exists, allow_stopped=()):
    current, _ = stage_action(root, row, query, exists, None, allow_stopped)
    expected = {k: v for k, v in action.items() if k not in ("operation_id", "record_sha256")}
    if current != expected:
        raise Error("Disposable stage or consumers changed before cleanup")
    stage = root / row["stage"]
    if row["stage_cleanup"] == "none":
        row = own.mark_stage_cleanup(root, row, "started")
    if action["action"] == "remove-stage":
        # Recheck immediately before removal; rmtree uses fd-relative
        # traversal on Linux. No arbitrary concurrent same-UID writers
        # are within this cooperative lock's security boundary.
        observed = consumers(stage, query, allow_stopped=allow_stopped)
        if (observed["blocking_consumers"]
                or observed["approved_stopped_consumers"] != action["approved_stopped_consumers"]
                or tree(stage, row["stage_identity"]) != {
                    k: action[k] for k in ("entries", "tree_sha256")}):
            raise Error("Disposable stage changed after cleanup intent")
        # Recheck the approved external states immediately before removal.
        for item in action["approved_stopped_consumers"]:
            if quiet.stopped_state(query, item["container_id"]) != item["state"]:
                raise Error("Approved stopped consumer changed before removal")
        shutil.rmtree(stage)
        own.fsync_dir(root)
    if os.path.lexists(stage):
        raise Error("Disposable stage removal not verified")
    own.fsync_dir(root)
    own.mark_stage_cleanup(root, row, "done")


def run(root, query, exists, host_check, ask, show, *, interactive, dry_run=False,
        lock=migration_diagnostics.lock_runtime, allow_stopped=(), discard=()):
    approved = sorted(quiet.approved_ids(allow_stopped))
    if not dry_run and not interactive:
        raise Error("Interactive operator approval required")
    with lock():
        host_check()
        reviewed = plan(root, query, exists, approved, discard=discard)
    if dry_run or not reviewed["actions"]:
        complete = not reviewed["blockers"] and not reviewed["retained"]
        show(dict(reviewed, read_only=True, cleanup_complete=complete))
        return 0 if dry_run or complete else 1
    ops.approve(reviewed, "CLEAN-CACHE", ask, show, interactive=interactive)
    with lock():
        host_check()
        if plan(root, query, exists, approved, discard=discard) != reviewed:
            raise Error("Cache cleanup plan changed after approval")
        completed = apply_actions(root, reviewed, query, exists, approved)
        remaining = plan(root, query, exists, approved)
        complete = not (remaining["actions"] or remaining["retained"] or remaining["blockers"])
        show({"schema": 1, "plan_sha256": reviewed["plan_sha256"],
              "completed": completed, "remaining": remaining,
              "cleanup_complete": complete, "activation_authorized": False})
    return 0 if complete else 1


def apply_actions(root, reviewed, query, exists, approved):
    """Execute reviewed actions under the caller's existing lifecycle lock."""
    completed = []
    for action in reviewed["actions"]:
        rows, _ = own.records(root)
        row = next((r for r in rows if r["id"] == action["operation_id"]), None)
        if row is None or row["record_sha256"] != action["record_sha256"]:
            raise Error("Cleanup operation identity changed")
        if action["action"] == "remove-stopped-container":
            resource, _ = stopped_container(root, row, query, exists)
            if resource != action["resource"]:
                raise Error("Stopped container changed before cleanup")
            cid = resource["container_id"]
            query("container", "rm", cid)
            if exists("container", cid):
                raise Error("Container removal not verified")
        elif action["action"] == "remove-failed-candidate":
            from lifecycle import cache_images
            cache_images.apply(root,row,{k:v for k,v in action.items() if k not in ("operation_id","record_sha256")},query,exists)
        elif action["action"] == "retire-archive-bundle":
            from lifecycle import cache_eviction
            cache_eviction.apply(root, {k:v for k,v in action.items()
                                        if k not in ("operation_id","record_sha256")}, query, exists, approved,
                                 reviewed["requested_discard_slots"])
        elif action["action"] == "remove-archive-bundle":
            from lifecycle import cache_retention
            cache_retention.apply(root, row, {k:v for k,v in action.items()
                                             if k not in ("operation_id","record_sha256")}, query, approved)
        else:
            apply_stage(root, row, action, query, exists, approved)
        completed.append({"operation_id": row["id"], "action": action["action"]})
    return completed


def finish_new(root, operation, query, exists, show, allow_stopped=()):
    """Dispose this operation’s stages and its approved managed build bundle.

    Caller holds the canonical lock and original operation approval.
    Never remove images, receipts, unrelated or old stages.
    """
    operation_id = operation.record["id"]
    approved = sorted(quiet.approved_ids(allow_stopped))
    reviewed = plan(root, query, exists, approved, only_operation=operation_id)
    completed = apply_actions(root, reviewed, query, exists, approved)
    remaining = plan(root, query, exists, approved, only_operation=operation_id)
    # Stage removal is a prerequisite for archive disposal, which is
    # covered by the same managed-build approval, not another operation.
    if remaining["actions"] and all(a["action"] in ("remove-archive-bundle","retire-archive-bundle") for a in remaining["actions"]):
        completed.extend(apply_actions(root, remaining, query, exists, approved))
        remaining = plan(root, query, exists, approved, only_operation=operation_id)
    complete = not (remaining["actions"] or remaining["retained"] or remaining["blockers"])
    show({"operation": "automatic-disposable-cleanup", "operation_id": operation_id,
          "completed": completed, "cleanup_complete": complete,
          "remaining": remaining, "activation_authorized": False})
    return complete
