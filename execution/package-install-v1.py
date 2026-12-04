# SPDX-License-Identifier: GPL-3.0-only
"""Offline derivative build; never invoke the interpreter after adding wheels."""
import importlib.metadata
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import zipfile

TARGET = Path("/opt/ai-contained/packages-v1")
LOCK = Path("/bundle/requirements.lock")
WHEELS = Path("/bundle/wheels")
LINE = re.compile(r"([a-z0-9]+(?:-[a-z0-9]+)*)==([0-9][A-Za-z0-9.!+_-]*) --hash=sha256:[0-9a-f]{64}")
MAX_EXPANDED = 4 * 1024**3
MAX_MEMBERS = 100000


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def inventory(distributions=None):
    result = {}
    for dist in importlib.metadata.distributions() if distributions is None else distributions:
        name = canonical(dist.metadata["Name"])
        if name in result:
            raise RuntimeError("Duplicate installed Python distribution")
        result[name] = dist.version
    return result


def inspect_wheels(paths):
    """Conservative v1 format: no startup hooks, .data relocation or special files."""
    total = count = 0
    files, directories = set(), set()
    for path in paths:
        with zipfile.ZipFile(path) as wheel:
            seen = set()
            for item in wheel.infolist():
                count += 1
                total += item.file_size
                name = item.filename
                parts = PurePosixPath(name).parts
                mode = stat.S_IFMT(item.external_attr >> 16)
                if (count > MAX_MEMBERS or total > MAX_EXPANDED or not parts
                        or item.orig_filename != name or name.startswith("/") or "\\" in name or ":" in name
                        or any(p in ("", ".", "..") for p in name.rstrip("/").split("/"))
                        or name in seen or item.flag_bits & 1
                        or mode not in (0, stat.S_IFREG, stat.S_IFDIR)
                        or any(p.lower().endswith((".pth", ".data")) for p in parts)
                        or any(p.lower() in ("sitecustomize.py", "usercustomize.py",
                                             "sitecustomize", "usercustomize") for p in parts)):
                    raise RuntimeError("Unsupported or unsafe wheel layout")
                seen.add(name)
                key = tuple(parts)
                parents = {key[:i] for i in range(1, len(key))}
                if parents & files or key in files or (not item.is_dir() and key in directories):
                    raise RuntimeError("Conflicting wheel installation paths")
                directories.update(parents)
                if item.is_dir():
                    directories.add(key)
                else:
                    files.add(key)
    if not count:
        raise RuntimeError("No wheel members")


def verify_dependencies(distributions, versions):
    # Inspect metadata only, using the trusted base interpreter. Never import
    # newly installed modules, evaluate Python code or invoke their scripts.
    from packaging.requirements import Requirement
    from packaging.version import Version
    for dist in distributions:
        if any(ep.group in ("console_scripts", "gui_scripts") for ep in dist.entry_points):
            raise RuntimeError("Executable entry points are outside v1 wheel scope")
        for raw in dist.requires or ():
            requirement = Requirement(raw)
            if requirement.marker and not requirement.marker.evaluate({"extra": ""}):
                continue
            name = canonical(requirement.name)
            if (requirement.url or requirement.extras or name not in versions
                    or not requirement.specifier.contains(Version(versions[name]), prereleases=True)):
                raise RuntimeError("Unresolved or unsupported Python dependency")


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
    inspect_wheels(sorted(WHEELS.glob("*.whl")))
    invoke(sys.executable, "-I", "-m", "venv", "--without-pip",
           "--system-site-packages", str(TARGET))
    python = str(TARGET / "bin/python")
    # Query the empty venv before installation. New packages must not be on
    # the import path of the trusted base pip process used for installation.
    site = Path(invoke(python, "-I", "-c",
                       "import sysconfig; print(sysconfig.get_path('purelib'))").strip())
    if not site.is_dir() or not site.resolve().is_relative_to(TARGET):
        raise RuntimeError("Derivative Python prefix mismatch")
    invoke(sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
           "--no-cache-dir", "install", "--no-index", "--find-links=" + str(WHEELS),
           "--require-hashes", "--only-binary=:all:", "--no-deps", "--no-input",
           "--ignore-installed", "--target", str(site), "-r", str(LOCK))
    added = list(importlib.metadata.distributions(path=[str(site)]))
    if inventory(added) != expected or inventory() != before:
        raise RuntimeError("Installed Python distribution inventory differs from approved additions")
    verify_dependencies(added, {**before, **expected})
    (TARGET / "requirements.lock").write_bytes(LOCK.read_bytes())
    print("PASS isolated Python derivative inventory and metadata dependency check")


if __name__ == "__main__":
    if sys.argv[1:]:
        raise SystemExit("Invalid installation invocation")
    main()
