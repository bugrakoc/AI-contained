#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in synthetic startup fencing test. No legacy or M3 unit is modified."""
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time

IMAGE = "aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397"
PLAN = "8029a8e358b6672ca914a3b3e08cd9024bf605743897b00d92d436c6ec42cae0"


def run(*args, check=True):
    p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, timeout=90)
    if check and p.returncode:
        raise RuntimeError("Command failed: " + " ".join(args[:4]) + "\n" + p.stderr[-2000:])
    return p


def ctl(*args, check=True):
    return run("systemctl", "--user", *args, check=check)


def podman(*args, check=True):
    return run("podman", "--remote=false", *args, check=check)


def prop(unit, name):
    return ctl("show", unit, "-p", name, "--value").stdout.strip()


def safe_dir(p):
    if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(p)) or p.resolve() != p:
        raise RuntimeError("Unsafe configuration path")
    for parent in (p, *p.parents):
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid())
                or info.st_mode & 0o022):
            raise RuntimeError("Unsafe configuration directory")
    if p.stat().st_uid != os.getuid():
        raise RuntimeError("Configuration directory must be owned by operator")


def main():
    if len(sys.argv) != 1 or os.getuid() == 0 or not sys.stdin.isatty():
        raise RuntimeError("Run interactively as the unprivileged operator")
    if os.environ.get("CONTAINER_HOST") or os.environ.get("CONTAINER_CONNECTION"):
        raise RuntimeError("Remote Podman not allowed")
    if podman("info", "--format", "{{.Host.Security.Rootless}}").stdout.strip() != "true":
        raise RuntimeError("Rootless Podman required")
    if run("getenforce").stdout.strip() != "Enforcing":
        raise RuntimeError("SELinux enforcing required")
    info = podman("image", "inspect", "--format",
                  '{{.Id}} {{index .Labels "io.ai-contained.build-plan"}}', IMAGE).stdout.split()
    if len(info) != 2 or info[0].removeprefix("sha256:") != IMAGE or info[1] != PLAN:
        raise RuntimeError("Reviewed M3 Execution image required")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    native = config / "systemd/user"
    quadlet = config / "containers/systemd"
    for p in (config, native, quadlet):
        safe_dir(p)
    token = secrets.token_hex(8)
    prefix = "ai-contained-fence-test-" + token
    legacy = prefix + "-native.service"
    new = prefix + "-quadlet.service"
    targets = {legacy: prefix + "-native.target", new: prefix + "-quadlet.target"}
    container = prefix + "-container"
    units = [*targets.values(), legacy, new]
    files = [native / legacy, quadlet / (prefix + "-quadlet.container"),
             *(native / u for u in targets.values())]
    dropdirs = [native / (u + ".d") for u in (legacy, new)]
    for p in (*files, *dropdirs):
        if os.path.lexists(p):
            raise RuntimeError("Synthetic path collision")
    for u in units:
        if prop(u, "LoadState") != "not-found":
            raise RuntimeError("Synthetic unit collision")
    if podman("container", "exists", container, check=False).returncode != 1:
        raise RuntimeError("Synthetic container collision or query failure")
    print("This test writes unique disposable user units and reloads the user systemd manager.")
    print("Only synthetic units are started/stopped; no production volume, secret or GPU is mounted.")
    phrase = "TEST FENCE " + token
    print("Type exactly: " + phrase, flush=True)
    if input() != phrase:
        raise RuntimeError("Not authorized; no test resources created")
    os.umask(0o077)
    state = Path(tempfile.mkdtemp(prefix=prefix + "-", dir=config))
    created = {}
    made_dirs = []
    reload_needed = False

    def write(path, content):
        data = content.encode()
        with path.open("xb") as f:
            f.write(data)
        created[path] = data

    def selector(which):
        active = state / "active"
        if which is None:
            if os.path.lexists(active):
                if not active.is_symlink() or os.readlink(active) not in ("legacy", "new"):
                    raise RuntimeError("Unexpected selector")
                active.unlink()
        else:
            pending = state / "pending"
            pending.symlink_to(which)
            os.replace(pending, active)
        fd = os.open(state, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def denied(unit):
        if ctl("start", unit, check=False).returncode == 0:
            raise RuntimeError("Unexpected permitted start: " + unit)
        if prop(unit, "AssertResult") != "no" or prop(unit, "ActiveState") != "inactive":
            raise RuntimeError("Start did not fail on the expected assertion")
        if ctl("start", targets[unit], check=False).returncode == 0:
            raise RuntimeError("Dependency start unexpectedly succeeded")
        if prop(unit, "ActiveState") != "inactive":
            raise RuntimeError("Fenced dependency became active")

    def diagnostics(unit):
        # Only uniquely named synthetic service state/logs, never production logs.
        result = ctl("show", unit, "-p", "ActiveState", "-p", "SubState",
                     "-p", "Result", "-p", "ExecMainCode", "-p", "ExecMainStatus",
                     "-p", "ExecStop", "-p", "ExecStopPost", check=False)
        print("Synthetic service diagnostics:\n" + result.stdout[-4000:], file=sys.stderr)
        if unit == new:
            exists = podman("container", "exists", container, check=False)
            print("Synthetic container exists exit=" + str(exists.returncode), file=sys.stderr)
        journal = run("journalctl", "--user", "-u", unit, "-n", "30",
                      "--no-pager", "-o", "short-monotonic", check=False)
        print("Synthetic journal tail:\n" + journal.stdout[-6000:], file=sys.stderr)

    def allowed(unit):
        ctl("start", targets[unit])
        if prop(unit, "ActiveState") != "active":
            raise RuntimeError("Permitted service did not start")
        if unit == new:
            found = podman("container", "inspect", "--format",
                            '{{.State.Running}} {{index .Config.Labels "io.ai-contained.test"}}',
                            container).stdout.split()
            if found != ["true", token]:
                raise RuntimeError("Synthetic container identity/state mismatch")
            # Wait until the synthetic PID 1 has installed its SIGTERM handler.
            # Container running alone does not prove application readiness.
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                logs = podman("logs", container, check=False)
                if logs.returncode == 0 and "FENCE_FIXTURE_READY" in logs.stdout.splitlines():
                    break
                time.sleep(0.25)
            else:
                diagnostics(unit)
                raise RuntimeError("Synthetic shutdown handler readiness not confirmed")
        stop = ctl("stop", targets[unit], unit, check=False)
        active = prop(unit, "ActiveState")
        result = prop(unit, "Result")
        removed = unit != new or podman("container", "exists", container, check=False).returncode == 1
        if stop.returncode != 0 or active != "inactive" or result != "success" or not removed:
            diagnostics(unit)
            raise RuntimeError("Synthetic clean stop not verified")
        print("PASS clean stop: " + ("Quadlet" if unit == new else "native service"), flush=True)

    def cleanup():
        # If any file was unexpectedly changed, retain evidence and do not
        # stop units whose definitions may now belong to another operation.
        if any(not p.is_file() or p.is_symlink() or p.read_bytes() != data
               for p, data in created.items()):
            raise RuntimeError("Synthetic definition changed; manual cleanup required: " + str(state))
        selector(None)
        if reload_needed:
            ctl("stop", *units)
        if podman("container", "exists", container, check=False).returncode != 1:
            raise RuntimeError("Synthetic container remains; manual cleanup required")
        for p in reversed(list(created)):
            p.unlink()
        for p in reversed(made_dirs):
            p.rmdir()
        if reload_needed:
            ctl("daemon-reload")
            if any(prop(u, "LoadState") != "not-found" for u in units):
                raise RuntimeError("Synthetic units still loaded")
        shutil.rmtree(state)

    try:
        for role in ("legacy", "new"):
            (state / role).mkdir()
            (state / role / (role + ".permit")).touch()
        write(files[0], "[Unit]\nDescription=Synthetic native fence test\n"
                        "[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/bin/true\n")
        write(files[1], "[Unit]\nDescription=Synthetic Quadlet fence test\n"
                        "[Container]\nContainerName=" + container + "\nImage=" + IMAGE +
                        "\nPull=never\nNetwork=none\nReadOnly=true\nDropCapability=all\n"
                        "NoNewPrivileges=true\nLabel=io.ai-contained.test=" + token +
                        "\nEntrypoint=python\n"
                        "Exec=-B -u -c 'import signal,sys,time; signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); print(\"FENCE_FIXTURE_READY\", flush=True); time.sleep(120)'\n"
                        "PodmanArgs=--memory=256m --memory-swap=256m\n"
                        "[Service]\nTimeoutStartSec=30\nTimeoutStopSec=20\n")
        for unit in (legacy, new):
            write(native / targets[unit], "[Unit]\nDescription=Synthetic dependency test\n"
                  "Requires=" + unit + "\nAfter=" + unit + "\n")
        for directory, role in zip(dropdirs, ("legacy", "new")):
            directory.mkdir(mode=0o700)
            made_dirs.append(directory)
            write(directory / "90-ai-contained-test.conf",
                  "[Unit]\nAssertPathExists=" + str(state / "active" / (role + ".permit")) + "\n")
        reload_needed = True
        ctl("daemon-reload")
        for unit, directory in zip((legacy, new), dropdirs):
            if prop(unit, "LoadState") != "loaded" or str(directory / "90-ai-contained-test.conf") not in prop(unit, "DropInPaths").split():
                raise RuntimeError("Synthetic guard not loaded")
        denied(legacy)
        denied(new)
        print("PASS missing selector blocks native and generated units, direct and dependency starts", flush=True)
        selector("legacy")
        allowed(legacy)
        denied(new)
        print("PASS legacy-only selector", flush=True)
        selector(None)
        denied(legacy)
        denied(new)
        selector("new")
        denied(legacy)
        allowed(new)
        print("PASS new-only selector and actual isolated Quadlet startup", flush=True)
        ctl("daemon-reload")
        denied(legacy)
        allowed(new)
        print("PASS persistent guard survives daemon-reload", flush=True)
        selector(None)
        denied(new)
        denied(legacy)
        print("PASS fail-closed selector removal", flush=True)
    finally:
        cleanup()
    print("PASS synthetic unit and container cleanup; no production unit was modified")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        print("Fence smoke failed: " + str(e), file=sys.stderr)
        sys.exit(1)
