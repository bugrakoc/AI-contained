# SPDX-License-Identifier: GPL-3.0-only
"""Material runtime checks shared by the local host lifecycle."""
import os
from pathlib import Path
from lifecycle import preview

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
