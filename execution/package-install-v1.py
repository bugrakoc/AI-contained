# SPDX-License-Identifier: GPL-3.0-only
"""Run only inside the offline derivative image build, never on the host."""
import importlib.metadata
import json
from pathlib import Path
import re
import subprocess
import sys

TARGET = Path("/opt/ai-contained/packages-v1")
LOCK = Path("/bundle/requirements.lock")
LINE = re.compile(r"([a-z0-9]+(?:-[a-z0-9]+)*)==([0-9][A-Za-z0-9.!+_-]*) --hash=sha256:[0-9a-f]{64}")


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def inventory():
    result = {}
    for dist in importlib.metadata.distributions():
        name = canonical(dist.metadata["Name"])
        if name in result:
            raise RuntimeError("Duplicate installed Python distribution")
        result[name] = dist.version
    return result


def invoke(*args):
    return subprocess.check_output(args, stdin=subprocess.DEVNULL, text=True, timeout=900)


def main():
    expected = {}
    for line in LOCK.read_text(encoding="ascii").splitlines():
        match = LINE.fullmatch(line)
        if match is None or match[1] in expected:
            raise RuntimeError("Invalid installation lock")
        expected[match[1]] = match[2]
    if not expected or len(expected) > 256 or TARGET.exists() or TARGET.is_symlink():
        raise RuntimeError("Invalid derivative installation state")
    before = inventory()
    if before.keys() & expected.keys():
        raise RuntimeError("Package lock attempts to replace an existing distribution")
    # No bootstrapping or upgrading pip. Inherit the reviewed base libraries
    # for dependency resolution, but install additions into an independent
    # prefix that is not on Open Terminal's normal interpreter search path.
    invoke(sys.executable, "-I", "-m", "venv", "--without-pip",
           "--system-site-packages", str(TARGET))
    python = str(TARGET / "bin/python")
    prefix = invoke(python, "-I", "-c", "import sys; print(sys.prefix)").strip()
    if prefix != str(TARGET):
        raise RuntimeError("Derivative Python prefix mismatch")
    invoke(python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
           "--no-cache-dir", "install", "--no-index", "--find-links=/bundle/wheels",
           "--require-hashes", "--only-binary=:all:", "--no-deps", "--no-input",
           "--no-user", "-r", str(LOCK))
    invoke(python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "check")
    # Run this exact reviewed script in inventory-only mode with the
    # derivative interpreter, not a script provided by the package request.
    actual = json.loads(invoke(python, "-I", __file__, "--inventory"))
    if actual != {**before, **expected} or inventory() != before:
        raise RuntimeError("Installed Python distribution inventory differs from approved additions")
    (TARGET / "requirements.lock").write_bytes(LOCK.read_bytes())
    print("PASS isolated Python derivative inventory and dependency check")


if __name__ == "__main__":
    if sys.argv[1:] == ["--inventory"]:
        print(json.dumps(inventory(), sort_keys=True))
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit("Invalid installation invocation")
