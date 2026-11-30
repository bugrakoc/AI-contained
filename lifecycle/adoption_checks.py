# SPDX-License-Identifier: GPL-3.0-only
"""Read-only adoption checks; never start, stop, install or reload units."""
import json
import os
from pathlib import Path
from lifecycle import adoption_preview as adoption, install_checks, preview, core_build

NETWORK = "ai-contained-m1-net"
LEGACY_UNITS = {
    "inference": "ai-contained-m1-inference.service",
    "webui": "ai-contained-m2-webui.service",
    "execution": "ai-contained-m2-execution.service",
    "network": "ai-contained-m1-network.service",
    "ipc": "ai-contained-m2-ipc.service",
    "target": "ai-contained-m2.target",
    "old-webui": "ai-contained-m1-webui.service",
    "old-target": "ai-contained-m1.target",
}
PROPERTIES = ("LoadState", "ActiveState", "UnitFileState", "FragmentPath", "SourcePath",
              "DropInPaths", "Wants", "Requires", "After", "PartOf", "WantedBy", "RequiredBy")


def parse_properties(raw):
    result = {}
    for line in raw.splitlines():
        key, sep, value = line.partition("=")
        if not sep or key not in PROPERTIES or key in result:
            raise core_build.BuildError("Malformed systemd property response")
        result[key] = value
    if set(result) != set(PROPERTIES):
        raise core_build.BuildError("Incomplete systemd property response")
    return result


def consumers(rows, expected):
    # Report counts rather than unrelated container names.
    names = rows.splitlines()
    return {"count": len(names), "expected_only": sorted(names) == sorted(expected)}


def unit_summary(properties, expected_path):
    p = properties
    known = set(LEGACY_UNITS.values()) | set(install_checks.SERVICE_NAMES)
    deps = {}
    for key in ("Wants", "Requires", "After", "PartOf", "WantedBy", "RequiredBy"):
        names = set(p[key].split())
        deps[key] = {"known": sorted(names & known),
                     "other_count": len(names - known),
                     "default_target": "default.target" in names}
    # Generated units use SourcePath; native services use FragmentPath.
    source = p["SourcePath"] or p["FragmentPath"]
    return {"load": p["LoadState"], "active": p["ActiveState"],
            "enablement": p["UnitFileState"],
            "source_matches": source == str(expected_path),
            "dropin_count": len(p["DropInPaths"].split()),
            "dependencies": deps}


# Narrow reviewed Fedora/systemd vendor policy, not a blanket drop-in exemption.
VENDOR_TIMEOUT = Path("/usr/lib/systemd/user/service.d/10-timeout-abort.conf")


def timeout_policy(data):
    try:
        directives = [line.strip() for line in data.decode("utf-8").splitlines()
                      if line.strip() and not line.lstrip().startswith(("#", ";"))]
    except UnicodeError:
        return False
    return directives == ["[Service]", "TimeoutStopFailureMode=abort"]


def vendor_timeout(path):
    import stat
    if path != VENDOR_TIMEOUT or path.resolve() != path:
        return False, None
    # Reject writable/foreign ancestors and symlinks, not just the final file.
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return False, None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or info.st_mode & 0o022 or info.st_size > 16384):
            return False, None
        data = stream.read(16385)
    return len(data) <= 16384 and timeout_policy(data), preview.digest(data)


def dropin_summary(raw):
    records = []
    for name in raw.split():
        path = Path(name)
        if path == VENDOR_TIMEOUT:
            accepted, digest = vendor_timeout(path)
            records.append({"kind": "vendor-service-timeout-abort",
                            "reviewed_policy_matches": accepted, "sha256": digest})
        else:
            # Never print unrelated paths or unknown file contents.
            records.append({"kind": "unreviewed", "reviewed_policy_matches": False})
    return records


def execution_network(mode, networks, interfaces):
    # Podman may report a synthetic 'none' endpoint. Never infer isolation
    # from that key alone: require explicit mode and actual loopback-only
    # namespace, and reject addresses on a placeholder.
    placeholder = False
    if isinstance(networks, dict) and set(networks) == {"none"}:
        endpoint = networks["none"]
        placeholder = isinstance(endpoint, dict) and all(
            endpoint.get(k) in (None, "", 0) for k in
            ("IPAddress", "Gateway", "GlobalIPv6Address", "IPv6Gateway",
             "MacAddress", "IPPrefixLen", "GlobalIPv6PrefixLen"))
    shape = ("empty" if networks in ({}, None) else
             "none-placeholder" if placeholder else "unexpected")
    return {"mode_none": mode == "none", "inspect_shape": shape,
            "loopback_only": interfaces == ["lo"],
            "passed": mode == "none" and shape != "unexpected" and interfaces == ["lo"]}


def run_checks(config, plan, query, podman, read_owned, generate=None):
    if generate is None:
        generate = install_checks.generator_check
    result, blockers = {}, []
    def attempt(key, callback):
        try:
            result[key] = callback()
        except (OSError, ValueError, RuntimeError) as exc:
            result[key] = {"error": type(exc).__name__, "passed": False}
            blockers.append("Unable to complete " + key)

    def all_consumers():
        data = {}
        for component, mounts in adoption.MOUNTS.items():
            for key in mounts:
                record = consumers(podman("ps", "--all", "--filter",
                    "volume=" + adoption.VOLUMES[key], "--format", "{{.Names}}"),
                    [adoption.NAMES[component]])
                data[key] = record
                if not record["expected_only"]:
                    blockers.append("Unexpected active or stopped volume consumer: " + key)
        return data

    def network():
        expected = [adoption.NAMES["inference"], adoption.NAMES["webui"]]
        record = consumers(podman("ps", "--all", "--filter", "network=" + NETWORK,
                                  "--format", "{{.Names}}"), expected)
        endpoint_matches = {}
        for component, name in adoption.NAMES.items():
            networks = json.loads(podman("container", "inspect", "--format",
                                         "{{json .NetworkSettings.Networks}}", name))
            if component == "execution":
                mode = podman("container", "inspect", "--format", "{{.HostConfig.NetworkMode}}", name)
                interfaces = json.loads(podman("exec", name, "python", "-B", "-c",
                    "import socket,json; print(json.dumps(sorted(n for _,n in socket.if_nameindex())))"))
                record["execution_isolation"] = execution_network(mode, networks, interfaces)
                endpoint_matches[component] = record["execution_isolation"]["passed"]
            else:
                address = "10.203.71.2" if component == "inference" else "10.203.71.3"
                endpoint_matches[component] = (isinstance(networks, dict)
                    and set(networks) == {NETWORK}
                    and isinstance(networks[NETWORK], dict)
                    and networks[NETWORK].get("IPAddress") == address)
        if not record["expected_only"] or not all(endpoint_matches.values()):
            blockers.append("Unexpected network membership or endpoint")
        record["endpoint_matches"] = endpoint_matches
        return record

    def units():
        records = {}
        for key, name in LEGACY_UNITS.items():
            if key == "old-webui":
                expected = config / "containers/systemd/ai-contained-m1-webui.container"
            elif key == "old-target":
                expected = config / "systemd/user/ai-contained-m1.target"
            else:
                expected = config / plan["legacy"][key]["path"]
            raw = query("systemctl", "--user", "show", name,
                        *("-p" + prop for prop in PROPERTIES))
            properties = parse_properties(raw)
            item = unit_summary(properties, expected)
            item["dropins"] = dropin_summary(properties["DropInPaths"])
            records[key] = item
            if any(not d["reviewed_policy_matches"] for d in item["dropins"]):
                blockers.append("Unreviewed systemd drop-ins: " + key)
            if key not in ("old-webui", "old-target"):
                if item["load"] != "loaded" or not item["source_matches"]:
                    blockers.append("Unexpected effective unit source: " + key)
            elif item["active"] != "inactive":
                blockers.append("Legacy extra unit not inactive: " + key)
        # Report startup/reverse dependencies for review; do not infer safe
        # deactivation solely from these fields.
        new = []
        for name in install_checks.SERVICE_NAMES:
            if query("systemctl", "--user", "show", name, "-p", "LoadState", "--value") != "not-found":
                new.append(name)
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        if not runtime or not Path(runtime).is_absolute():
            raise core_build.BuildError("Missing runtime directory")
        collisions = [p.name for p in (config / "ai-contained/m3/ipc-lifecycle.sh",
                                      Path(runtime) / "ai-contained-ipc") if os.path.lexists(p)]
        if new or collisions:
            blockers.append("New unit/helper/runtime path collision")
        return {"legacy": records, "new_unit_collisions": new, "new_path_collisions": collisions}

    def model_layout():
        # No mount creation, no file writes, no listing of model names.
        # The exact existing inference container is queried in its namespace.
        code = (
            "import json,os,stat; from pathlib import Path; "
            "p=Path('/models'); "
            "print(json.dumps({'read_only':bool(os.statvfs(p).f_flag & os.ST_RDONLY),"
            "'directories':{n:((p/n).is_dir() and not (p/n).is_symlink()) "
            "for n in ('blobs','manifests','manifests-v2')}}))"
        )
        data = json.loads(podman("exec", adoption.NAMES["inference"], "python", "-B", "-c", code))
        if (data.get("read_only") is not True
                or data.get("directories") != dict.fromkeys(("blobs", "manifests", "manifests-v2"), True)):
            blockers.append("Read-only model store layout not ready")
        return data

    def quadlets():
        files = dict(plan["files"])
        rel = plan["legacy"]["network"]["path"]
        content = read_owned(config / rel)
        if preview.digest(content) != plan["legacy"]["network"]["sha256"]:
            raise core_build.BuildError("Network Quadlet changed during preview")
        files[rel] = {"content": content.decode("utf-8")}
        expected = {"ai-contained-" + c + ".service" for c in adoption.NAMES}
        expected.add(LEGACY_UNITS["network"])
        data = generate(files, expected=expected)
        if not data["passed"]:
            blockers.append("Adoption Quadlet generation incomplete")
        return data

    def hardware():
        data, errors = install_checks.hardware(query, plan["mode"])
        blockers.extend(errors)
        return data

    for key, callback in (("all_volume_consumers", all_consumers), ("network_membership", network),
                          ("effective_units", units), ("model_layout", model_layout),
                          ("quadlet", quadlets), ("hardware", hardware)):
        attempt(key, callback)
    return {"schema": 1, "operation": "adoption-preflight", "apply_allowed": False,
            "preview_sha256": plan["plan_sha256"], "checks": result,
            "blockers": list(plan["blockers"]) + blockers,
            "remaining_gates": ["Review startup/reverse dependencies and legacy disable/mask strategy",
                                "Consistent backup, capacity and rollback implementation",
                                "Native systemd validation and safe transition ordering",
                                "Portable provenance and explicit migration approval",
                                "Actual workload and reboot validation"]}
