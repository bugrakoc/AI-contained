# SPDX-License-Identifier: GPL-3.0-only
"""Scoped local host operations; no historical deployment state."""
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

from lifecycle import config as c, core_build, install_checks, runtime_checks

LABEL = "io.ai-contained.installation"
NETWORK = "ai-contained-net"
TARGET = "ai-contained.target"
NETWORK_UNIT = "ai-contained-network.service"
MANIFEST = "ai-contained/s1/installation.json"
DESTINATIONS = {
    "models": ("/models", False), "ollama-state": ("/root/.ollama", True),
    "ui": ("/app/backend/data", True), "cache": ("/cache", True),
    "workspace": ("/home/user/workspace", True),
}


class HostError(RuntimeError):
    pass


def directory(path, *, create=False, private=False):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise HostError("Noncanonical managed directory")
    if not path.exists() and create:
        directory(path.parent, create=True)
        path.mkdir(mode=0o700)
        sync_directory(path.parent)
    if not path.exists():
        return
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & (0o077 if private else 0o022)):
        raise HostError("Unsafe managed directory: " + path.name)


def owned_bytes(path, *, private=False):
    path = Path(path)
    directory(path.parent)
    if path.resolve() != path:
        raise HostError("Unsafe managed file path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & (0o077 if private else 0o022)):
            raise HostError("Unsafe managed file")
        data = stream.read(1024*1024+1)
        if len(data) > 1024*1024:
            raise HostError("Oversized managed file")
        return data


def write_new(path, data, mode=0o600):
    """Publish without replacing any existing object, including a symlink."""
    path = Path(path)
    directory(path.parent, create=True)
    fd, temporary = tempfile.mkstemp(prefix=".ai-contained-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path, follow_symlinks=False)
        sync_directory(path.parent)
    finally:
        os.unlink(temporary)


def replace_owned(path, before, after, *, mode=0o600):
    """Replace one reviewed private file; caller holds lock and startup fence."""
    path = Path(path)
    if owned_bytes(path, private=True) != before:
        raise HostError("Managed file changed before replacement")
    if stat.S_IMODE(path.stat().st_mode) != mode:
        raise HostError("Unexpected managed file mode")
    fd, temporary = tempfile.mkstemp(prefix=".ai-contained-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(after)
            stream.flush()
            os.fsync(stream.fileno())
        if owned_bytes(path, private=True) != before or stat.S_IMODE(path.stat().st_mode) != mode:
            raise HostError("Managed file changed during replacement")
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def remove_owned(path, before, *, mode=0o600):
    """Remove exactly one reviewed private file, never a directory or volume."""
    path = Path(path)
    if owned_bytes(path, private=True) != before or stat.S_IMODE(path.stat().st_mode) != mode:
        raise HostError("Managed file changed before removal")
    path.unlink()
    sync_directory(path.parent)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def decode(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise HostError("Duplicate configuration field")
            result[key] = value
        return result
    return json.loads(data, object_pairs_hook=unique)


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def command(*args, timeout=60, input_text=None):
    options = {"input": input_text} if input_text is not None else {"stdin": subprocess.DEVNULL}
    try:
        result = subprocess.run(args, capture_output=True, text=True,
                                check=False, timeout=timeout, **options)
    except (OSError, subprocess.TimeoutExpired):
        raise HostError("Local command unavailable or timed out: " + args[0]) from None
    if result.returncode:
        # Do not disclose raw output, command arguments or secret input.
        raise HostError("Local command failed: " + args[0])
    return result.stdout.strip()


def unit_for(rel):
    if rel.endswith(".network"):
        return Path(rel).stem + "-network.service"
    if rel.endswith(".container"):
        return Path(rel).stem + ".service"
    return Path(rel).name


def unit_paths(files):
    return {unit_for(rel): rel for rel in files if not rel.endswith(".sh")}


def selected_names(value):
    return {c.PREFIX + component for component in value["images"]}


def scope(value, component):
    if component is None:
        return (TARGET, *c.service_names(value))
    if component not in value["images"]:
        raise HostError("Component not installed")
    return (c.PREFIX + component + ".service",)


class Host:
    def __init__(self, config_root=None, data_root=None):
        self.config = Path(config_root or os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
        self.data = Path(data_root or Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")/"ai-contained")
        self.runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or "/invalid-runtime")
        self.manifest = self.config / MANIFEST
        self.preview_only = False

    def podman(self, *args, **kwargs):
        return command("podman", "--remote=false", *args, **kwargs)

    def system(self, *args, **kwargs):
        return command("systemctl", "--user", *args, **kwargs)

    def prop(self, unit, prop):
        return self.system("show", unit, "-p", prop, "--value")

    def names(self, kind):
        if kind == "container":
            raw = self.podman("ps", "--all", "--format", "{{.Names}}")
        else:
            raw = self.podman(kind, "ls", "--format", "{{.Name}}")
        return set(raw.splitlines())

    def host_check(self):
        if os.geteuid() == 0 or os.environ.get("CONTAINER_HOST") or os.environ.get("CONTAINER_CONNECTION"):
            raise HostError("Run as the unprivileged local deployment owner")
        if not os.environ.get("XDG_RUNTIME_DIR") or not self.runtime.is_dir():
            raise HostError("Private XDG_RUNTIME_DIR required")
        directory(self.runtime, private=True)
        directory(self.config)
        directory(self.data)
        if self.podman("info", "--format", "{{.Host.Security.Rootless}}") != "true":
            raise HostError("Rootless Podman required")
        if command("getenforce") != "Enforcing":
            raise HostError("SELinux must be enforcing")

    def detect_mode(self):
        # Hardware presence is not permission to relax SELinux or silently
        # fall back after failed NVIDIA prerequisites.
        for device in Path("/sys/bus/pci/devices").iterdir():
            if ((device/"vendor").read_text().strip() == "0x10de"
                    and (device/"class").read_text().strip().startswith("0x03")):
                self.hardware("nvidia")
                return "nvidia"
        return "cpu"

    def hardware(self, mode):
        _, errors = install_checks.hardware(command, mode)
        if errors:
            raise HostError("; ".join(errors))

    def project_sources(self):
        found = set()
        for folder in ("containers/systemd", "systemd/user"):
            root = self.config / folder
            directory(root)
            if root.exists():
                found.update(folder+"/"+p.name for p in root.iterdir()
                             if p.name.startswith("ai-contained"))
        return found

    def project_units(self):
        raw = self.system("list-unit-files", "--no-legend", "--no-pager")
        raw += "\n" + self.system("list-units", "--all", "--plain", "--no-legend", "--no-pager")
        return {line.split()[0] for line in raw.splitlines()
                if line.split() and line.split()[0].startswith("ai-contained")}

    def clean(self):
        if self.project_sources() or self.project_units():
            raise HostError("Existing project units; no automatic adoption")
        if any(os.path.lexists(self.config / name) for name in (
                "ai-contained/s1", "ai-contained/m3", "ai-contained/m3-deployment")):
            raise HostError("Existing management configuration; inspect manually")
        if os.path.lexists(self.runtime / "ai-contained-ipc"):
            raise HostError("Existing project IPC path")
        for kind in ("container", "volume", "network", "secret"):
            if any(n.startswith("ai-contained") for n in self.names(kind)):
                raise HostError("Existing project " + kind + " resources; no automatic adoption")

    def images(self, value, *, receipts=False):
        if receipts:
            # Temporary bridge to current reviewed build receipts; no migration
            # transaction, role, journal or historical source reconstruction.
            from lifecycle import artifacts
        for component, image in value["images"].items():
            info = core_build.image_info(self.podman, image)
            if (info["id"].removeprefix("sha256:"), info["os"], info["arch"]) != (image, "linux", "amd64"):
                raise HostError("Image identity or platform mismatch: " + component)
            if receipts:
                record = artifacts.read(self.data, image, component, self.podman)
                if component == "webui" and value["profile"] == "core":
                    inputs = record["plan"]["inputs"]
                    for name in ("execution_webui_start.py", "execution_guard.py",
                                 "execution_config_policy.py", "execution_http_policy.py",
                                 "execution_schema_policy.py"):
                        rel = "core/" + name
                        if inputs.get(rel) != core_build.preview.digest((core_build.ROOT/rel).read_bytes()):
                            raise HostError("Core-only requires the current reviewed WebUI build")

    def generator(self, files):
        if self.preview_only:
            return  # Real generator uses temporary files; defer to approved application.
        expected = {unit for unit, rel in unit_paths(files).items()
                    if rel.startswith("containers/systemd/")}
        result = install_checks.generator_check(
            {rel: {"content": data} for rel, data in files.items()}, expected=expected)
        if not result["passed"]:
            raise HostError("Quadlet dry-run failed")

    def check_install_environment(self, mode, files=None):
        self.host_check()
        self.clean()
        # Check port, network, unit and hardware conflicts before any downloads.
        # The generated configuration is validated again once real images exist.
        report, blockers = install_checks.checks(
            command, self.podman, mode, {}, self.config,
            {rel: {"content": text} for rel, text in (files or {}).items()},
            generate=(lambda _: self.generator_report(files)) if files is not None
                     else (lambda _: {"passed":True,"scope":"deferred until image selection"}))
        if blockers:
            raise HostError("; ".join(blockers))
        return report

    def preflight(self, value, files):
        self.images(value, receipts=True)
        return self.check_install_environment(value["mode"],files)

    def generator_report(self, files):
        self.generator(files)
        return {"passed": True}

    def read(self):
        directory(self.manifest.parent, private=True)
        return c.validate(decode(owned_bytes(self.manifest, private=True)))

    def verify_sources(self, value):
        if value.get("state", "installed") != "installed":
            raise HostError("Installation detached; runtime operations refused")
        files = c.render(value, self.config)
        expected = {rel for rel in files if rel.startswith(("containers/systemd/", "systemd/user/"))}
        if self.project_sources() != expected:
            raise HostError("Unexpected project unit source inventory")
        for rel, text in files.items():
            if owned_bytes(self.config/rel, private=True) != text.encode():
                raise HostError("Managed source differs from approved configuration")
        if value["profile"] == "core" and os.path.lexists(self.config/c.HELPER):
            raise HostError("Unexpected Execution helper in Core-only profile")
        return files

    def effective(self, value):
        files = self.verify_sources(value)
        units = unit_paths(files)
        if self.project_units() - set(units):
            raise HostError("Unexpected loaded project unit")
        self.generator(files)
        fragments = []
        for unit, rel in units.items():
            fragment = self.prop(unit, "FragmentPath")
            source = self.prop(unit, "SourcePath") or fragment
            if (self.prop(unit, "LoadState") != "loaded"
                    or self.prop(unit, "NeedDaemonReload") != "no"
                    or self.prop(unit, "UnitFileState") not in ("static", "generated")
                    or source != str(self.config/rel)):
                raise HostError("Effective source or reload mismatch: " + unit)
            if rel.startswith("containers/systemd/"):
                expected = {str(self.runtime/"systemd"/d/unit)
                            for d in ("generator", "generator.early", "generator.late")}
                if fragment not in expected:
                    raise HostError("Unexpected generated unit path")
            elif fragment != str(self.config/rel):
                raise HostError("Unexpected native unit path")
            fragments.append(fragment)
            if any(not row["reviewed_policy_matches"] for row in
                   runtime_checks.dropin_summary(self.prop(unit, "DropInPaths"))):
                raise HostError("Unreviewed effective drop-in")
            for prop in ("RequiredBy", "BoundBy", "ConsistsOf", "PropagatesStopTo",
                         "WantedBy", "Triggers", "TriggeredBy"):
                if set(self.prop(unit, prop).split()) - set(units):
                    raise HostError("Dependency outside approved project scope: " + unit)
            for prop in ("Wants", "Requires", "BindsTo", "PartOf"):
                if any(n.startswith("ai-contained") and n not in units
                       for n in self.prop(unit, prop).split()):
                    raise HostError("Dependency on omitted or historical component")
        if not self.preview_only:
            command("systemd-analyze", "--user", "verify", "--man=no", "--generators=no",
                    *fragments, timeout=60)
        return files

    def volume(self, value, key):
        dormant = key == "workspace" and key not in value["volumes"]
        name = value.get("retained_workspace") if dormant else value["volumes"][key]
        if not name:
            raise HostError("Volume mapping absent: " + key)
        def prop(field):
            return self.podman("volume", "inspect", "--format", "{{"+field+"}}", name)
        if (prop(".Driver") != "local" or json.loads(prop("json .Options")) not in ({}, None)
                or prop('index .Labels "'+LABEL+'"') != value["identity"]):
            raise HostError("Volume ownership or driver differs: " + key)
        store = Path(self.podman("info", "--format", "{{.Store.VolumePath}}"))
        path = Path(prop(".Mountpoint"))
        if not store.is_absolute() or path != store/name/"_data":
            raise HostError("Unexpected volume storage path")
        component = next(k for k, keys in c.MOUNTS.items() if key in keys)
        for source in (name, str(path)):
            users = set(self.podman("ps", "--all", "--filter", "volume="+source,
                                    "--format", "{{.Names}}").splitlines())
            if users - (set() if dormant else {c.PREFIX+component}):
                raise HostError("Unexpected volume consumer: " + key)
        return path

    def maintenance_mounts(self, value):
        """Reject foreign mounts overlapping selected data or project IPC.

        Podman volume filters alone need not detect parent-directory binds.
        Read mount metadata only, not environment variables or secret data.
        Cooperative host check; not a sandbox against other host processes.
        """
        foreign = self.names("container") - selected_names(value)
        if not foreign:
            return
        paths = [self.volume(value, key).resolve() for key in value["volumes"]]
        if value.get("retained_workspace") is not None:
            paths.append(self.volume(value, "workspace").resolve())
        paths.append(self.runtime/"ai-contained-ipc")
        for name in sorted(foreign):
            mounts = decode(self.podman("container", "inspect", "--format",
                                        "{{json .Mounts}}", name))
            if mounts is None:
                mounts = []
            if not isinstance(mounts, list):
                raise HostError("Unexpected foreign mount inventory")
            for mount in mounts:
                if not isinstance(mount, dict):
                    raise HostError("Unexpected foreign mount metadata")
                kind = mount.get("Type")
                if kind == "tmpfs":
                    continue
                source = mount.get("Source")
                if not isinstance(source, str) or not Path(source).is_absolute():
                    raise HostError("Unverified foreign mount source")
                path = Path(source).resolve()
                if any(path == root or path in root.parents or root in path.parents
                       for root in paths):
                    raise HostError("Foreign mount overlaps project data or IPC")

    def maintenance_ipc(self, value, *, stopped=False):
        """Do not let systemd recursively clean an unexpected IPC object."""
        path = self.runtime/"ai-contained-ipc"
        if not os.path.lexists(path):
            return
        if stopped or value["profile"] != "local":
            raise HostError("Unexpected IPC directory in inactive Execution profile")
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o770):
            raise HostError("Unexpected IPC directory ownership or mode")
        for entry in path.iterdir():
            if entry.name != "terminal.sock" or not stat.S_ISSOCK(entry.lstat().st_mode):
                raise HostError("Unexpected IPC contents; no automatic cleanup")

    def resources(self, value):
        for key in value["volumes"]:
            self.volume(value, key)
        if value.get("retained_workspace") is not None:
            self.volume(value, "workspace")
        names = self.names("secret")
        if not set(c.secret_names(value)) <= names:
            raise HostError("Required credential reference missing")
        if value["profile"] == "core" and "ai-contained-execution-key" in names:
            raise HostError("Unexpected Execution secret in Core-only profile")
        if self.names("container") & ({"ai-contained-"+k for k in c.MOUNTS} - selected_names(value)):
            raise HostError("Container for omitted component exists")
        if any(n.startswith(("ai-contained-m1", "ai-contained-m2")) for n in self.names("container")):
            raise HostError("Historical container exists")
        self.network(value)

    def network(self, value):
        if NETWORK not in self.names("network"):
            return
        def prop(field):
            return self.podman("network", "inspect", "--format", "{{"+field+"}}", NETWORK)
        subnets = json.loads(prop("json .Subnets"))
        if (not isinstance(subnets, list) or len(subnets)!=1
                or subnets[0].get("subnet")!="10.203.71.0/29"
                or subnets[0].get("gateway")!="10.203.71.1"
                or any(prop("."+key)!=wanted for key,wanted in
                       (("Internal","true"),("DNSEnabled","false"),("IPv6Enabled","false")))):
            raise HostError("Unexpected internal network policy")
        members = set(self.podman("ps", "--all", "--filter", "network="+NETWORK,
                                  "--format", "{{.Names}}").splitlines())
        if members - {"ai-contained-inference","ai-contained-webui"}:
            raise HostError("Unexpected internal network member")

    def container(self, value, component, *, running=False):
        name = c.PREFIX + component
        if name not in self.names("container"):
            if running:
                raise HostError("Expected running component missing: " + component)
            return None
        def prop(field):
            return self.podman("container", "inspect", "--format", "{{"+field+"}}", name)
        if (prop(".Image").removeprefix("sha256:") != value["images"][component]
                or prop('index .Config.Labels "io.ai-contained.component"') != component):
            raise HostError("Unexpected container identity: " + component)
        expected = {value["volumes"][k]: DESTINATIONS[k] for k in c.MOUNTS[component]}
        mounts, binds = {}, []
        for row in json.loads(prop("json .Mounts")):
            if row["Type"] == "volume":
                if row["Name"] in mounts:
                    raise HostError("Duplicate volume mount")
                mounts[row["Name"]] = (row["Destination"], row["RW"])
            elif row["Type"] == "bind":
                binds.append((row["Source"], row["Destination"], row["RW"]))
            elif row["Type"] != "tmpfs":
                raise HostError("Unexpected mount type")
        ipc = value["profile"] == "local" and component != "inference"
        expected_binds = [(str(self.runtime/"ai-contained-ipc"), "/ipc", component=="execution")] if ipc else []
        if mounts != expected or binds != expected_binds:
            raise HostError("Unexpected container mounts: " + component)
        state = prop(".State.Status")
        if running:
            if (state != "running" or prop(".State.Health.Status") != "healthy"
                    or prop(".HostConfig.ReadonlyRootfs") != "true"
                    or prop(".HostConfig.Privileged") != "false"
                    or json.loads(prop("json .EffectiveCaps")) not in (None, [])
                    or json.loads(prop("json .BoundingCaps")) not in (None, [])
                    or "no-new-privileges" not in (json.loads(prop("json .HostConfig.SecurityOpt")) or [])
                    or "container_t:" not in prop(".ProcessLabel")):
                raise HostError("Runtime health or confinement differs: " + component)
            for field in (".NetworkSettings.Ports", ".HostConfig.PortBindings"):
                ports = {k:v for k,v in (json.loads(prop("json "+field)) or {}).items() if v}
                if component == "webui":
                    if (set(ports)!={"8080/tcp"} or len(ports["8080/tcp"])!=1
                            or ports["8080/tcp"][0].get("HostIp")!="127.0.0.1"
                            or ports["8080/tcp"][0].get("HostPort")!="18080"):
                        raise HostError("WebUI loopback publication differs")
                elif ports:
                    raise HostError("Unexpected published port")
            networks = json.loads(prop("json .NetworkSettings.Networks"))
            if component == "execution":
                interfaces = decode(self.podman("exec", name, "python", "-I", "-B", "-c",
                    "import socket,json; print(json.dumps(sorted(n for _,n in socket.if_nameindex())))"))
                if not runtime_checks.execution_network(prop(".HostConfig.NetworkMode"), networks, interfaces)["passed"]:
                    raise HostError("Execution network isolation differs")
            else:
                ip = "10.203.71.2" if component == "inference" else "10.203.71.3"
                if set(networks or {}) != {NETWORK} or networks[NETWORK].get("IPAddress") != ip:
                    raise HostError("Unexpected Core network endpoint")
        return {"id": prop(".Id"), "state": state, "health": prop(".State.Health.Status")}

    def snapshot(self, value):
        return {component: {"unit": self.prop(c.PREFIX+component+".service", "ActiveState"),
                            "container": self.container(value, component)}
                for component in value["images"]}

    def create_volume(self, value, key):
        c.validate(value)
        name = (value.get("retained_workspace") if key == "workspace"
                and key not in value["volumes"] else value["volumes"][key])
        if not name:
            raise HostError("Volume mapping absent: " + key)
        if name in self.names("volume"):
            raise HostError("Volume appeared after approval")
        if self.podman("volume", "create", "--label", LABEL+"="+value["identity"], name) != name:
            raise HostError("Volume creation identity mismatch")
        return self.volume(value, key)

    def create_secret(self, name, text):
        if name in self.names("secret"):
            raise HostError("Secret appeared after approval")
        self.podman("secret", "create", name, "-", input_text=text)

    def permit(self):
        path = self.config / c.PERMIT
        if os.path.lexists(path):
            if owned_bytes(path, private=True) != b"":
                raise HostError("Invalid startup permit")
        else:
            write_new(path, b"")

    def inhibit(self):
        path = self.config / c.PERMIT
        if os.path.lexists(path):
            if owned_bytes(path, private=True) != b"":
                raise HostError("Invalid startup permit")
            path.unlink()
            sync_directory(path.parent)
