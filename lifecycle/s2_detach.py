# SPDX-License-Identifier: GPL-3.0-only
"""Reversible local detachment; one manifest, no persistent resource deletion."""
import os
import re
import stat
import sys

from lifecycle import config as c, core_build, s2_data as data, s2_execution as execution
from lifecycle import s2_images
from lifecycle.host import (HostError, NETWORK, NETWORK_UNIT, decode, encode,
                            owned_bytes, remove_owned, replace_owned, write_new,
                            unit_paths)


def selection(value, operation):
    after = c.upgrade(value)
    required = {"uninstall": "installed", "reinstall": "detached"}
    if operation not in required or after["state"] != required[operation]:
        raise HostError("Installation state does not permit " + operation)
    after["state"] = "detached" if operation == "uninstall" else "installed"
    return c.validate(after)


def retained_resources(host, value):
    """Check resource identities without inspecting secret payloads."""
    host.resources(value)
    credentials = {}
    for name in c.secret_names(value):
        ident = host.podman("secret", "inspect", "--format", "{{.ID}}", name)
        if not re.fullmatch(r"[a-zA-Z0-9]{12,64}", ident):
            raise HostError("Unexpected credential identity")
        credentials[name] = ident
    network = None
    if NETWORK in host.names("network"):
        network = host.podman("network", "inspect", "--format", "{{.ID}}", NETWORK)
        if not re.fullmatch(r"[0-9a-f]{64}", network):
            raise HostError("Unexpected Core network identity")
    return {"credentials": credentials, "network_id": network,
            "volumes": {key: str(host.volume(value, key)) for key in data.mappings(value)}}


def absent_runtime(host, value):
    if data.permit_present(host):
        raise HostError("Detached installation must be inhibited")
    if host.project_sources() or os.path.lexists(host.config/c.HELPER):
        raise HostError("Unexpected project source in detached installation")
    if host.project_units():
        raise HostError("Unexpected loaded project unit in detached installation")
    if host.names("container") & {c.PREFIX+k for k in c.MOUNTS}:
        raise HostError("Unexpected project container in detached installation")
    if os.path.lexists(host.runtime/execution.IPC_PATH):
        raise HostError("Unexpected IPC path in detached installation")
    host.resources(value)


def inspect_detached(host, value):
    if value.get("state") != "detached" or host.read() != value:
        raise HostError("Expected exact detached installation manifest")
    absent_runtime(host, value)
    return {"state": "detached", "profile": value["profile"],
            "images": value["images"], "previous": value["previous"],
            "volumes": value["volumes"], "retained_workspace": value["retained_workspace"],
            "network_retained": NETWORK in host.names("network"), "startup_inhibited": True}


def detach_plan(host, operation):
    host.host_check()
    before = host.read()
    after = selection(before, operation)
    files = c.render(before, host.config)
    if operation == "uninstall":
        observed = data.observed(host, before)
        verify_removal_files(host, files)
        execution.check_ipc(host, before, observed)
        network_state = host.prop(NETWORK_UNIT, "ActiveState")
        if network_state not in ("active", "inactive", "failed"):
            raise HostError("Core network service is not stable")
    else:
        observed = inspect_detached(host, before)
        network_state = "absent"
        host.hardware(after["mode"])
        host.images(after)
    if before["profile"] == "local":
        execution.foreign_consumers(host, before, check_secrets=False)
    retained = retained_resources(host, before)
    # Reinstall requires current local reviewed artifacts, not base images.
    evidence = {}
    if operation == "reinstall":
        for component, image in after["images"].items():
            evidence[component] = s2_images.review_artifact(host, component, image)
        host.generator(files)
    return {"operation": operation, "configuration": before, "desired": after,
            "observed": observed, "network_unit_state": network_state,
            "files": files, "retained": retained, "build_plans": evidence,
            "downloads": False, "deletes_data": False, "starts_deployment": False}


def verify_removal_files(host, files):
    # Check all files before removing any; also recheck each at unlink.
    for rel, text in files.items():
        path = host.config/rel
        mode = 0o700 if rel.endswith(".sh") else 0o600
        if owned_bytes(path, private=True) != text.encode() or stat.S_IMODE(path.stat().st_mode) != mode:
            raise HostError("Managed source bytes or mode differ: " + rel)


def uninstall(host, reviewed):
    before, after = reviewed["configuration"], reviewed["desired"]
    execution.check_ipc(host, before, reviewed["observed"])
    data.freeze(host, before)
    if os.path.lexists(host.runtime/execution.IPC_PATH):
        raise HostError("Unexpected IPC residue after stop")
    # Quadlet's network unit retains the actual network by default.
    host.system("stop", NETWORK_UNIT, timeout=180)
    if host.prop(NETWORK_UNIT, "ActiveState") not in ("inactive", "failed"):
        raise HostError("Core network service did not stop")
    data.quiescent(host, before)
    if retained_resources(host, before) != reviewed["retained"]:
        raise HostError("Retained resource identity changed")
    files = host.verify_sources(before)
    if files != reviewed["files"]:
        raise HostError("Managed sources changed")
    verify_removal_files(host, files)
    # Clear only failed units in the reviewed inventory, before removal.
    for unit in unit_paths(files):
        if host.prop(unit, "ActiveState") == "failed":
            host.system("reset-failed", unit)
    raw = owned_bytes(host.manifest, private=True)
    if decode(raw) != before:
        raise HostError("Installation manifest changed")
    for rel, text in sorted(files.items()):
        if data.permit_present(host):
            raise HostError("Startup permit appeared during uninstall")
        remove_owned(host.config/rel, text.encode(), mode=0o700 if rel.endswith(".sh") else 0o600)
    host.system("daemon-reload")
    absent_runtime(host, before)
    if retained_resources(host, before) != reviewed["retained"]:
        raise HostError("Retained resource identity changed")
    replace_owned(host.manifest, raw, encode(after))
    inspect_detached(host, after)


def reinstall(host, reviewed):
    before, after = reviewed["configuration"], reviewed["desired"]
    inspect_detached(host, before)
    raw = owned_bytes(host.manifest, private=True)
    if decode(raw) != before:
        raise HostError("Installation manifest changed")
    if retained_resources(host, before) != reviewed["retained"]:
        raise HostError("Retained resource identity changed")
    files = c.render(after, host.config)
    if files != reviewed["files"]:
        raise HostError("Reviewed source template changed")
    for rel, text in sorted(files.items()):
        if data.permit_present(host):
            raise HostError("Startup permit appeared during reinstall")
        write_new(host.config/rel, text.encode(), 0o700 if rel.endswith(".sh") else 0o600)
    host.system("daemon-reload")
    host.effective(after)
    host.resources(after)
    if any(host.prop(unit, "ActiveState") != "inactive" for unit in unit_paths(files)):
        raise HostError("Reinstalled units must remain inactive")
    if host.names("container") & {c.PREFIX+k for k in c.MOUNTS}:
        raise HostError("Unexpected project container during reinstall")
    if os.path.lexists(host.runtime/execution.IPC_PATH) or data.permit_present(host):
        raise HostError("Reinstalled runtime must remain inhibited")
    if retained_resources(host, after) != reviewed["retained"]:
        raise HostError("Retained resource identity changed")
    host.images(after)
    for component, image in after["images"].items():
        if s2_images.review_artifact(host, component, image) != reviewed["build_plans"][component]:
            raise HostError("Artifact evidence changed during reinstall")
    replace_owned(host.manifest, raw, encode(after))
    data.quiescent(host, after)


def apply_detach(host, reviewed, ask, *, lock=core_build.lock_runtime):
    operation = reviewed["operation"]
    if operation not in ("uninstall", "reinstall"):
        raise HostError("Unsupported detachment operation")
    if ask(operation.upper()) is not True:
        raise HostError("Detachment operation not authorized")
    with lock():
        if detach_plan(host, operation) != reviewed:
            raise HostError("Detachment plan changed after approval")
        try:
            (uninstall if operation == "uninstall" else reinstall)(host, reviewed)
        except BaseException:
            print("Detachment operation failed; inspect manifest, permit and exact source inventory. "
                  "No automatic replay or persistent resource deletion.", file=sys.stderr)
            raise
    return {"outcome": "passed", "operation": operation,
            "state": reviewed["desired"]["state"], "runtime_state": "stopped",
            "startup_inhibited": True, "runtime_validated": False,
            "persistent_data_deleted": False, "downloads": False,
            "retained_volumes": data.mappings(reviewed["desired"]),
            "network_retained": reviewed["retained"]["network_id"] is not None}
