# SPDX-License-Identifier: GPL-3.0-only
"""Explicit optional Execution transitions; never delete persistent data."""
import os
from pathlib import Path
import re
import secrets
import stat
import sys

from lifecycle import config as c, core_build, s2_data as data, s2_images
from lifecycle.host import (HostError, decode, encode, owned_bytes, remove_owned,
                            replace_owned, write_new)

KEY = "ai-contained-execution-key"
COMPONENT = "ai-contained-execution"
IPC_PATH = "ai-contained-ipc"
SECRET_ID = re.compile(r"[a-zA-Z0-9]{12,64}")


def selection(value, operation, image=None):
    after = c.upgrade(value)
    if after["state"] != "installed":
        raise HostError("Installation must be attached")
    if operation == "add":
        if after["profile"] != "core":
            raise HostError("Execution is already installed")
        if not isinstance(image, str) or not c.IMAGE.fullmatch(image):
            raise HostError("Select a full immutable Execution image ID")
        after["profile"] = "local"
        after["images"]["execution"] = image
        after["previous"]["execution"] = None
        after["volumes"]["workspace"] = after["retained_workspace"] or c.PREFIX+"workspace"
        after["retained_workspace"] = None
    elif operation == "remove":
        if image is not None or after["profile"] != "local":
            raise HostError("Execution must be installed for removal")
        after["profile"] = "core"
        del after["images"]["execution"]
        del after["previous"]["execution"]
        after["retained_workspace"] = after["volumes"].pop("workspace")
    else:
        raise HostError("Unsupported Execution operation")
    return c.validate(after)


def credential_id(host):
    ident = host.podman("secret", "inspect", "--format", "{{.ID}}", KEY)
    if not isinstance(ident, str) or not SECRET_ID.fullmatch(ident):
        raise HostError("Unexpected Execution credential identity")
    return ident


def foreign_consumers(host, value, *, check_secrets=True):
    """Conservative metadata check; never request or print secret values.

    Podman secret rm itself permits removing in-use secrets. CLI provenance
    and secret mount metadata must establish that foreign containers do not
    declare secrets. API-created/ambiguous or secret-bearing containers block
    this transition, rather than guessing about environment secret consumers.
    """
    ipc = host.runtime / IPC_PATH
    selected = {c.PREFIX+k for k in value["images"]}
    for name in sorted(host.names("container") - selected):
        if check_secrets:
            args = decode(host.podman("container", "inspect", "--format",
                                     "{{json .Config.CreateCommand}}", name))
        mounts = decode(host.podman("container", "inspect", "--format",
                                   "{{json .Mounts}}", name))
        if check_secrets:
            mounted = decode(host.podman("container", "inspect", "--format",
                                        "{{json .Config.Secrets}}", name))
            if (not isinstance(args, list) or not args
                    or any(not isinstance(arg, str) for arg in args)
                    or Path(args[0]).name != "podman"
                    or not any(arg in ("run", "create") for arg in args[1:4])
                    or any(arg.startswith("--secret") for arg in args)
                    or mounted not in (None, [])):
                raise HostError("Foreign container secret use cannot be ruled out")
        if mounts is None:
            mounts = []
        if not isinstance(mounts, list):
            raise HostError("Unexpected foreign container mount metadata")
        for row in mounts:
            if not isinstance(row, dict):
                raise HostError("Unexpected foreign container mount metadata")
            if row.get("Type") == "bind":
                src = row.get("Source")
                if not isinstance(src, str) or not Path(src).is_absolute():
                    raise HostError("Unexpected foreign bind mount")
                path = Path(src).resolve()
                if path == ipc or path in ipc.parents or ipc in path.parents:
                    raise HostError("Unexpected IPC consumer")


def check_ipc(host, value, observed):
    path = host.runtime/IPC_PATH
    if value["profile"] == "core" or observed["state"] == "stopped":
        if os.path.lexists(path):
            raise HostError("Unexpected IPC path in inactive Execution profile")
        return
    # RuntimeDirectory removal must not recursively remove unknown objects.
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o770:
        raise HostError("Unexpected active IPC directory")
    entries = list(path.iterdir())
    if len(entries) != 1 or entries[0].name != "terminal.sock" or not stat.S_ISSOCK(entries[0].lstat().st_mode):
        raise HostError("Unexpected active IPC contents")


def transition_plan(host, operation, image=None):
    host.host_check()
    before = host.read()
    after = selection(before, operation, image)
    observed = data.observed(host, before)
    host.images(before)
    host.images(after)
    host.hardware(before["mode"])
    webui = s2_images.review_artifact(host, "webui", before["images"]["webui"])
    execution = s2_images.review_artifact(host, "execution", (
        after if operation == "add" else before)["images"]["execution"])
    foreign_consumers(host, before)
    check_ipc(host, before, observed)
    if operation == "add":
        workspace = after["volumes"]["workspace"]
        if before.get("retained_workspace") is None:
            if workspace in host.names("volume"):
                raise HostError("Workspace already exists without retained ownership mapping")
            reuse = False
        else:
            host.volume(before, "workspace")
            reuse = True
        ident = None
    else:
        workspace = before["volumes"]["workspace"]
        reuse = True
        ident = credential_id(host)
    host.generator(c.render(after, host.config))
    return {"operation": operation, "component": "execution", "requested_image": image,
            "configuration": before, "desired": after, "observed": observed,
            "webui_build_plan": webui, "execution_build_plan": execution,
            "workspace": workspace, "reuse_workspace": reuse,
            "execution_secret_id": ident, "downloads": False, "deletes_data": False}


def verify_profile(host, value):
    """Additional Core-only denial probe, without login or reading credentials.

    Full WebUI startup checks schema and authentication; Execution post-start
    additionally checks the socket owner/mode and authenticated cwd.
    """
    if value["profile"] == "core":
        if os.path.lexists(host.runtime/IPC_PATH):
            raise HostError("Core-only IPC path remains")
        probe = (
            "import urllib.request,urllib.error; "
            "u=urllib.request.build_opener(urllib.request.ProxyHandler({})); "
            "url='http://127.0.0.1:8080/api/v1/machines/ai-contained-execution/files/cwd'\n"
            "try:\n u.open(url,timeout=5)\n"
            "except urllib.error.HTTPError as e:\n assert e.code==403\n print('denied')\n"
            "else:\n raise SystemExit(1)\n")
        if host.podman("exec", "ai-contained-webui", "python", "-I", "-B", "-c", probe) != "denied":
            raise HostError("Core-only machine denial not established")


def publish_transition(host, before, after):
    """Only after verified shutdown and scoped credential/volume changes."""
    old, new = c.render(before, host.config), c.render(after, host.config)
    raw = owned_bytes(host.manifest, private=True)
    if decode(raw) != before or data.permit_present(host):
        raise HostError("Profile publication preconditions changed")
    host.verify_sources(before)
    host.resources(after)
    host.generator(new)
    # Replace only reviewed exact bytes. No recursive cleanup; new paths
    # are exclusive publications. The old manifest remains until the end.
    for rel in sorted(set(old) | set(new)):
        if data.permit_present(host):
            raise HostError("Startup permit appeared during transition")
        mode = 0o700 if rel.endswith(".sh") else 0o600
        path = host.config/rel
        if rel not in new:
            remove_owned(path, old[rel].encode(), mode=mode)
        elif rel not in old:
            write_new(path, new[rel].encode(), mode)
        elif old[rel] != new[rel]:
            replace_owned(path, old[rel].encode(), new[rel].encode(), mode=mode)
    if data.permit_present(host):
        raise HostError("Startup permit appeared before manifest publication")
    replace_owned(host.manifest, raw, encode(after))
    host.system("daemon-reload")
    data.quiescent(host, after)


def apply_transition(host, reviewed, ask, *, lock=core_build.lock_runtime):
    operation = reviewed["operation"]
    if operation not in ("add", "remove"):
        raise HostError("Unsupported Execution operation")
    if ask(operation.upper()+"-EXECUTION") is not True:
        raise HostError("Execution transition not authorized")
    with lock():
        if transition_plan(host, operation, reviewed["requested_image"]) != reviewed:
            raise HostError("Execution transition plan changed after approval")
        before, after = reviewed["configuration"], reviewed["desired"]
        published = False
        try:
            check_ipc(host, before, reviewed["observed"])
            data.freeze(host, before)
            if os.path.lexists(host.runtime/IPC_PATH):
                raise HostError("IPC directory remains after verified stop; inspect manually")
            foreign_consumers(host, before)
            host.images(after)
            if (s2_images.review_artifact(host, "webui", before["images"]["webui"])
                    != reviewed["webui_build_plan"] or
                    s2_images.review_artifact(host, "execution", (
                        after if operation == "add" else before)["images"]["execution"])
                    != reviewed["execution_build_plan"]):
                raise HostError("Artifact evidence changed before transition")
            data.quiescent(host, before)
            if operation == "add":
                if reviewed["reuse_workspace"]:
                    host.volume(before, "workspace")
                else:
                    host.create_volume(after, "workspace")
                host.create_secret(KEY, secrets.token_urlsafe(48))
            else:
                # Clear failed removed units only while still verified and
                # stopped; otherwise systemd may retain not-found failed units.
                for unit in (COMPONENT+".service", "ai-contained-ipc.service"):
                    if host.prop(unit, "ActiveState") == "failed":
                        host.system("reset-failed", unit)
                if credential_id(host) != reviewed["execution_secret_id"]:
                    raise HostError("Execution credential identity changed")
                foreign_consumers(host, before)
                host.podman("secret", "rm", reviewed["execution_secret_id"])
                if KEY in host.names("secret"):
                    raise HostError("Execution credential removal not established")
            publish_transition(host, before, after)
            published = True
            state = data.resume(host, after, reviewed["observed"], changed=True)
            if state == "running":
                verify_profile(host, after)
        except BaseException:
            if published:
                try:
                    data.freeze(host, after)
                except BaseException:
                    print("Transition containment not verified; inspect locally.", file=sys.stderr)
            print("Execution transition failed; inspect permit, exact sources, credential and retained "
                  "workspace. No automatic replay or persistent-data removal.", file=sys.stderr)
            raise
    return {"outcome": "passed", "operation": operation, "profile": after["profile"],
            "workspace": reviewed["workspace"], "workspace_reused": reviewed["reuse_workspace"],
            "execution_image": (after if operation == "add" else before)["images"]["execution"],
            "state": state, "runtime_validated": state == "running",
            "persistent_data_deleted": False, "downloads": False}
