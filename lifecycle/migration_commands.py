# SPDX-License-Identifier: GPL-3.0-only
"""Scoped local mutation runners for preparation and recovery."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
from lifecycle import migration_config as cfg, migration_transaction as tx
from lifecycle import migration_volume_backup as vol, migration_quiescence as quiet

Error = cfg.Error
LIMIT = 65536


def invoke(args, root, timeout, spawn=subprocess.Popen):
    # Never a shell. Isolate the client process group for timeout/interrupt.
    # Killing a systemctl client does not cancel a manager job; journal and
    # subsequent observation are authoritative, never auto-retry.
    with tempfile.TemporaryFile() as err:
        with spawn(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=err, start_new_session=True) as proc:
            try:
                output, _ = proc.communicate(timeout=timeout)
            except BaseException:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                raise
            if proc.returncode:
                if root.exists():
                    cfg.safe_dir(root, private=True)
                    err.seek(max(0, err.seek(0, os.SEEK_END) - LIMIT))
                    fd, name = tempfile.mkstemp(prefix="command-failure-", suffix=".log", dir=root)
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(err.read(LIMIT))
                        stream.flush()
                        os.fsync(stream.fileno())
                    cfg.sync_dir(root)
                    raise Error("Scoped command failed (exit " + str(proc.returncode) +
                                "); private diagnostic: " + Path(name).name)
                raise Error("Scoped command failed")
    return output.decode("utf-8").strip()


class Commands:
    def __init__(self, root, query_podman, run=invoke):
        self.root = Path(root)
        self.query_podman = query_podman
        self.run = run

    def systemd(self, *args):
        if args not in (("daemon-reload",), ("stop", *tx.OLD),
                        ("start", "ai-contained-m2.target"),
                        ("reset-failed", "ai-contained-m2-execution.service")):
            raise Error("Unreviewed systemd mutation")
        return self.run(("systemctl", "--user", *args), self.root, 600)

    def podman(self, *args):
        if args[:2] == ("volume", "create"):
            if (len(args) != 5 or args[2] != "--label" or
                    not args[3].startswith(vol.LABEL + "=")):
                raise Error("Unreviewed disposable volume creation")
            token = args[3].split("=", 1)[1]
            if not tx.preview.ID.fullmatch(token) or args[4] not in {
                    "ai-contained-m3-restore-" + token[:24] + "-" + key for key in vol.KEYS}:
                raise Error("Unreviewed disposable volume name")
            return self.run(("podman", "--remote=false", *args), self.root, 120)
        if args[:4] == ("unshare", "python3", "-B", "-c") and len(args) >= 5 and args[4] == vol.WORKER:
            if (len(args) != 10 or args[5] != str(vol.ROOT) or
                    args[6] not in ("create", "restore", "verify", "inventory") or
                    Path(args[8]).parent != self.root / "archives" or
                    Path(args[8]).name not in {key + ".tar" for key in vol.KEYS}):
                raise Error("Unreviewed archive worker invocation")
            return self.run(("podman", "--remote=false", *args), self.root, 1800)
        # Only exact observation families used by the reviewed adapters.
        if (args[:2] in (("container", "inspect"), ("volume", "inspect"),
                         ("volume", "ls"), ("network", "inspect")) or
                args[:1] in (("ps",), ("info",)) or
                args[:2] == ("unshare", "cat") or
                args[:2] == ("unshare", "/usr/bin/du") or
                (args[:4] == ("unshare", "python3", "-B", "-c") and
                 len(args) == 6 and args[4] in (vol.storage.PATH_PROBE,
                   quiet.RESOLVE))):
            return self.query_podman(*args)
        raise Error("Unreviewed Podman operation")
