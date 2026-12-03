#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in native M3.5 stopped-container recovery probe, not a unit test.

Creates only a uniquely named throwaway container and a separate private
temporary cache. No pull, network, build, production mount, activation,
host policy change, or automatic deletion. Use the printed recovery CLI
with its own fresh approval to remove the exact stopped container.
"""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lifecycle import adoption_preview, cache_ownership as own, migration_diagnostics
from lifecycle import package_operations as ops


class ProbeStopped(Exception):
    pass


def main():
    if len(sys.argv) != 1 or os.getuid() == 0 or not all(
            stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
        print("Use an ordinary rootless interactive terminal; no arguments.", file=sys.stderr)
        return 1
    print("This creates one stopped, disposable, network-disabled probe container.")
    print("It uses the existing reviewed Execution image, no pull or build.")
    print("The isolated temporary cache and journal will remain for inspection.")
    if input("Type CREATE-CACHE-RECOVERY-PROBE to proceed: ") != "CREATE-CACHE-RECOVERY-PROBE":
        return 1
    cache = Path(tempfile.mkdtemp(prefix="ai-contained-cache-probe-")).resolve()
    env = dict(os.environ, XDG_CACHE_HOME=str(cache))
    root = cache / "ai-contained" / "packages-v1"
    # Reuse the normal CLI host gates, but only against the isolated cache.
    subprocess.run((str(ROOT / "ai-contained"), "cache", "status"), env=env, check=True)
    base = adoption_preview.REVIEWED["execution"][0]
    with migration_diagnostics.lock_runtime():
        subprocess.run(("podman", "--remote=false", "image", "exists", base), check=True)
        ops.private_root(root, create=True)
        # This synthetic operation is only a fixture for the recovery
        # protocol. It is not an acquisition or production build plan.
        operation = own.Operation(root, "python-acquire",
                                  {"plan_sha256": "0" * 64})
        bundle = operation.stage / "bundle"
        bundle.mkdir(mode=0o700)
        prefix = "XDG_CACHE_HOME=" + shlex.quote(str(cache)) + " " + shlex.quote(str(ROOT / "ai-contained"))
        print("Isolated probe commands (run after this script exits):", flush=True)
        print(prefix + " cache status", flush=True)
        print(prefix + " cache recover-plan " + operation.record["id"], flush=True)
        print(prefix + " cache recover " + operation.record["id"], flush=True)
        def leave_stopped(*args):
            # Deliberately omit --rm for this synthetic interruption fixture.
            # A successful synchronous run exits, leaving the test container.
            subprocess.run(("podman", "--remote=false", *args),
                           check=True, timeout=90, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            raise ProbeStopped
        try:
            operation.run(leave_stopped, "run", "--name", operation.record["container"],
                          "--pull=never", "--network=none", "--userns=keep-id:uid=1001,gid=0",
                          "--user=1001:0", "--read-only", "--cap-drop=all",
                          "--security-opt=no-new-privileges", "--http-proxy=false",
                          "--memory=256m", "--memory-swap=256m", "--pids-limit=32",
                          "--volume", str(bundle) + ":/bundle:ro,Z",
                          "--entrypoint", "python", base, "-I", "-c", "pass")
        except ProbeStopped:
            print("Probe container exited; synthetic interrupted journal retained.", flush=True)
            return 0
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        print("Probe did not complete: " + type(error).__name__ +
              "; retain any isolated resources for scoped inspection.", file=sys.stderr)
        raise SystemExit(1) from None
