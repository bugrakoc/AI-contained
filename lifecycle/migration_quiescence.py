# SPDX-License-Identifier: GPL-3.0-only
"""Observe migration quiescence without stopping services.

A snapshot is not a lock: callers must hold the lifecycle lock, ensure
cooperating writers are fenced, and repeat checks before each mutation.
No claim is made about arbitrary host processes or other container stores.
"""
import json
from pathlib import Path
import re
from lifecycle import adoption_preview as adoption, core_build
from lifecycle import migration_transaction as tx

Error = core_build.BuildError
UNITS = tx.OLD + tx.NEW + (tx.KEEP,)
VOLUMES = tuple(sorted(set(adoption.VOLUMES.values()) |
                       {"ai-contained-m1-cache", "ai-contained-m1-ui"}))
OLD_CONTAINERS = set(adoption.NAMES.values())
NEW_CONTAINERS = {"ai-contained-" + name for name in adoption.NAMES}
KNOWN = OLD_CONTAINERS | NEW_CONTAINERS | {"ai-contained-m1-core", "ai-contained-m1-webui"}
ACTIVE_LEGACY = {name + ".service" for name in OLD_CONTAINERS} | {
    "ai-contained-m2.target", "ai-contained-m2-ipc.service"}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
# Resolve paths in the actual storage namespace (not inside an application).
# This is a metadata query only; do not enumerate file contents.
RESOLVE = "import json,os,sys; print(json.dumps([os.path.realpath(p) for p in json.loads(sys.argv[1])]))"


def names(raw):
    rows = raw.splitlines()
    if len(set(rows)) != len(rows) or any(not NAME.fullmatch(row) for row in rows):
        raise Error("Malformed container inventory")
    return set(rows)


def jobs(raw):
    found = []
    ids = set()
    for line in raw.splitlines():
        fields = line.split()
        if (len(fields) != 4 or not fields[0].isascii() or not fields[0].isdigit()
                or fields[0] in ids or fields[3] not in ("waiting", "running")):
            raise Error("Malformed systemd job inventory")
        ids.add(fields[0])
        if fields[1] in UNITS:
            found.append(fields[1])
    return sorted(found)


def overlaps(a, b):
    a, b = Path(a), Path(b)
    if not a.is_absolute() or not b.is_absolute() or ".." in a.parts or ".." in b.parts:
        raise Error("Invalid mount source path")
    return a == b or a in b.parents or b in a.parents


def stopped_state(podman, name):
    # Selected fields only. Never read full container configuration or env.
    # Native Podman Go struct field is ID; JSON key is Id.
    fmt = ('{"id":{{json .ID}},"status":{{json .State.Status}},'
           '"pid":{{json .State.Pid}},"running":{{json .State.Running}},'
           '"paused":{{json .State.Paused}},"restarting":{{json .State.Restarting}},'
           '"restart_policy":{{json .HostConfig.RestartPolicy.Name}}}')
    state = json.loads(podman("container", "inspect", "--format", fmt, name))
    if (not isinstance(state, dict) or set(state) != {"id", "status", "pid", "running",
                                                     "paused", "restarting", "restart_policy"}
            or not isinstance(state["id"], str) or not re.fullmatch(r"[0-9a-f]{64}", state["id"])
            or type(state["pid"]) is not int or state["pid"] < 0
            or any(type(state[k]) is not bool for k in ("running", "paused", "restarting"))
            or not isinstance(state["status"], str) or not isinstance(state["restart_policy"], str)):
        raise Error("Unexpected external container state")
    return state


def safely_stopped(state):
    return (state["status"] in ("exited", "stopped") and state["pid"] == 0
            and not any(state[k] for k in ("running", "paused", "restarting"))
            and state["restart_policy"] in ("", "no"))


def approved_ids(values):
    ids = tuple(values)
    if (len(ids) != len(set(ids)) or any(not isinstance(i, str)
            or not re.fullmatch(r"[0-9a-f]{64}", i) for i in ids)):
        raise Error("Stopped external container approvals require unique full container IDs")
    return frozenset(ids)


def bind_scan(podman, containers, store, show_details=False, allow_stopped=()):
    allowed = approved_ids(allow_stopped)
    mounts = []
    unknown = 0
    for name in sorted(containers):
        rows = json.loads(podman("container", "inspect", "--format", "{{json .Mounts}}", name))
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise Error("Malformed mount inventory")
        for row in rows:
            if not isinstance(row, dict):
                raise Error("Malformed mount entry")
            kind = row.get("Type")
            if kind == "bind":
                source = row.get("Source")
                if not isinstance(source, str) or not Path(source).is_absolute():
                    raise Error("Unexpected bind mount source")
                mounts.append((name, source, row.get("Destination"), row.get("RW")))
            elif kind not in ("volume", "tmpfs"):
                unknown += 1
    roots = [str(Path(store) / name) for name in VOLUMES]
    sources = [row[1] for row in mounts]
    paths = roots + sources
    canonical = []
    # Bound command-line size; resolve paths in small batches.
    for i in range(0, len(paths), 32):
        batch = paths[i:i+32]
        result = json.loads(podman("unshare", "python3", "-B", "-c", RESOLVE,
                                   json.dumps(batch)))
        if (not isinstance(result, list) or len(result) != len(batch)
                or any(not isinstance(p, str) or not Path(p).is_absolute() for p in result)):
            raise Error("Malformed canonical mount path response")
        canonical.extend(result)
    n = len(roots)
    details = []
    count = 0
    approved_count = 0
    observed = {}
    matched_ids = set()
    for (name, source, destination, writable), resolved in zip(mounts, canonical[n:]):
        matches = []
        for j, root in enumerate(roots):
            lexical = overlaps(source, root)
            canonical_match = overlaps(resolved, canonical[j])
            if lexical or canonical_match:
                matches.append({"volume": VOLUMES[j], "lexical": lexical,
                                "canonical": canonical_match})
        if matches:
            count += 1
            accepted = False
            # Never exempt any project container, even by explicit ID.
            if allowed and name not in KNOWN and not name.startswith("ai-contained-"):
                if name not in observed:
                    observed[name] = stopped_state(podman, name)
                state = observed[name]
                accepted = state["id"] in allowed and safely_stopped(state)
                if accepted:
                    matched_ids.add(state["id"])
                    approved_count += 1
            if show_details:
                details.append({"container": name, "source": source,
                                "resolved_source": resolved, "destination": destination,
                                "writable": writable, "matches": matches,
                                "approved_stopped": accepted})
    # A name swap, restart, or changed restart policy invalidates the snapshot.
    for name, state in observed.items():
        if state["id"] in matched_ids and stopped_state(podman, name) != state:
            raise Error("Approved external container changed during inspection")
    result = {"bind_mounts_checked": len(sources), "overlapping_bind_mounts": count,
              "blocking_bind_mounts": count - approved_count,
              "approved_stopped_bind_mounts": approved_count,
              "approved_stopped_container_ids": sorted(matched_ids),
              "unmatched_stopped_approval_count": len(allowed - matched_ids),
              "unreviewed_mount_types": unknown}
    if show_details:
        result["overlap_details"] = details
    return result


def observe(query, podman, show_details=False, allow_stopped=()):
    states = {}
    for unit in UNITS:
        load = query("show", unit, "-p", "LoadState", "--value")
        active = query("show", unit, "-p", "ActiveState", "--value")
        if load not in ("loaded", "not-found") or active not in (
                "active", "inactive", "failed", "activating", "deactivating", "reloading", "maintenance"):
            raise Error("Unexpected systemd unit state: " + unit)
        states[unit] = {"load": load, "active": active}
    pending = jobs(query("list-jobs", "--no-legend", "--no-pager", "--plain"))
    all_names = names(podman("ps", "--all", "--format", "{{.Names}}"))
    consumers = {}
    for volume in VOLUMES:
        rows = names(podman("ps", "--all", "--filter", "volume=" + volume,
                            "--format", "{{.Names}}"))
        if not rows <= all_names:
            raise Error("Container inventory changed during query")
        consumers[volume] = rows
    store = podman("info", "--format", "{{.Store.VolumePath}}")
    if not Path(store).is_absolute() or ".." in Path(store).parts:
        raise Error("Unexpected volume storage path")
    bind = bind_scan(podman, all_names, store, show_details=show_details,
                     allow_stopped=allow_stopped)
    if all_names != names(podman("ps", "--all", "--format", "{{.Names}}")):
        raise Error("Container inventory changed during query")
    # Check that the retained bridge has not disappeared.
    network_ok = (podman("network", "inspect", "--format", "{{.Name}}",
                         "ai-contained-m1-net") == "ai-contained-m1-net"
                  and states[tx.KEEP] == {"load": "loaded", "active": "active"})
    return states, pending, all_names & KNOWN, consumers, bind, network_ok


def evaluate(observation):
    states, pending, known, consumers, bind, network_ok = observation
    expected = {volume: set() for volume in VOLUMES}
    for component, mounts in adoption.MOUNTS.items():
        for key in mounts:
            expected[adoption.VOLUMES[key]] = {adoption.NAMES[component]}
    no_jobs = not pending
    no_bind = (bind.get("blocking_bind_mounts", bind["overlapping_bind_mounts"]) == 0
               and bind["unreviewed_mount_types"] == 0
               and bind.get("unmatched_stopped_approval_count", 0) == 0)
    baseline = (all(states[u] == {"load": "loaded", "active":
                                 "active" if u in ACTIVE_LEGACY else "inactive"}
                    for u in tx.OLD)
                and all(states[u] == {"load": "not-found", "active": "inactive"} for u in tx.NEW)
                and known == OLD_CONTAINERS and consumers == expected
                and no_jobs and no_bind and network_ok)
    blockers = []
    if any(states[u]["active"] != "inactive" for u in tx.OLD + tx.NEW):
        blockers.append("Deployment units not all inactive")
    if not no_jobs:
        blockers.append("Deployment or retained network jobs queued")
    if known:
        blockers.append("Deployment containers still exist")
    if any(consumers.values()):
        blockers.append("Named volume consumers still exist")
    if not no_bind:
        blockers.append("Blocking bind mounts, unmatched stopped approvals or unreviewed mount types")
    if not network_ok:
        blockers.append("Retained network not active")
    return {"schema": 1, "read_only": True, "apply_allowed": False,
            "legacy_baseline_matches": baseline, "quiescent": not blockers,
            "unit_states": states, "queued_units": pending,
            "known_containers_present": sorted(known),
            "named_volume_consumer_counts": {k: len(v) for k, v in consumers.items()},
            "mount_scan": bind, "retained_network_active": network_ok,
            "quiescence_blockers": blockers,
            "scope": "Snapshot of user systemd and local Podman; no host process or other store scan"}


def check(query, podman, show_details=False, allow_stopped=()):
    return evaluate(observe(query, podman, show_details=show_details,
                            allow_stopped=allow_stopped))


def require_quiescent(query, podman):
    result = check(query, podman)
    if not result["quiescent"]:
        raise Error("Quiescence not established: " + "; ".join(result["quiescence_blockers"]))
    return True
