#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Exact Python wheel refresh for isolated acquisition and offline build."""
import hashlib
import importlib.metadata as md
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PACKAGES = {
    "authlib": ("1.7.2", "1.9.1", "authlib-1.9.1-py2.py3-none-any.whl"),
    "cryptography": ("48.0.1", "50.0.1", "cryptography-50.0.1-cp311-abi3-manylinux_2_34_x86_64.whl"),
    "joserfc": ("1.7.4", "1.7.5", "joserfc-1.7.5-py3-none-any.whl"),
    "pyjwt": ("2.13.0", "2.14.0", "pyjwt-2.14.0-py3-none-any.whl"),
    "pypdf": ("6.21.2", "6.21.4", "pypdf-6.21.4-py3-none-any.whl"),
    "nh3": (None, "0.3.8", "nh3-0.3.8-cp39-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"),
    "playwright": ("1.60.0", "1.65.3", "playwright-1.65.3-py3-none-manylinux1_x86_64.whl"),
    "sentence-transformers": ("5.5.1", "5.6.0", "sentence_transformers-5.6.0-py3-none-any.whl"),
    "transformers": ("5.5.4", "5.10.1", "transformers-5.10.1-py3-none-any.whl"),
    "unstructured": ("0.22.31", "0.24.1", "unstructured-0.24.1-py3-none-any.whl"),
    "en-core-web-sm": (None, "3.8.0", "en_core_web_sm-3.8.0-py3-none-any.whl"),
    "av": ("14.0.1", "19.0.2", "av-19.0.2-cp312-abi3-manylinux_2_28_x86_64.whl"),
    "opencv-python-headless": ("4.13.0.92", "5.1.0.95", "opencv_python_headless-5.1.0.95-cp37-abi3-manylinux_2_28_x86_64.whl"),
}
LIMIT = 224 * 1024**2
MODEL_WHEEL = PACKAGES["en-core-web-sm"][2]
MODEL_URL = ("https://github.com/explosion/spacy-models/releases/download/"
             "en_core_web_sm-3.8.0/" + MODEL_WHEEL)
MODEL_SHA256 = "1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85"


def plan(raw):
    archives = {}
    for line in raw.decode("ascii").splitlines():
        m = re.fullmatch(r"([a-z0-9-]+)==([0-9.]+) --hash=sha256:([a-f0-9]{64})", line)
        if not m or m[1] not in PACKAGES or m[2] != PACKAGES[m[1]][1]:
            raise ValueError("Unexpected Python requirement")
        name = PACKAGES[m[1]][2]
        if name in archives:
            raise ValueError("Duplicate Python requirement")
        archives[name] = m[3]
    if set(archives) != {v[2] for v in PACKAGES.values()}:
        raise ValueError("Incomplete Python lock")
    if archives[MODEL_WHEEL] != MODEL_SHA256:
        raise ValueError("spaCy model checksum differs from reviewed upstream pin")
    return {"old": {k:v[0] for k,v in PACKAGES.items()},
            "new": {k:v[1] for k,v in PACKAGES.items()},
            "wheels": archives, "archive_limit_bytes": LIMIT,
            "direct_sources": {MODEL_WHEEL: MODEL_URL}}


def verify(bundle, reviewed):
    wheels = bundle / "wheels"
    if wheels.is_symlink() or not wheels.is_dir():
        raise ValueError("Unsafe wheel directory")
    if set(p.name for p in wheels.iterdir()) != set(reviewed["wheels"]):
        raise ValueError("Unexpected wheel inventory")
    total = 0
    for name, digest in reviewed["wheels"].items():
        path = wheels / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unsafe wheel")
        size = path.stat().st_size
        total += size
        if not 0 < size or total > LIMIT:
            raise ValueError("Wheel budget exceeded")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Wheel checksum differs")


def pip(*args, capture=False):
    env = {k:v for k,v in os.environ.items() if not k.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    return subprocess.run([sys.executable, "-I", "-m", "pip", "--isolated",
        "--disable-pip-version-check", "--no-cache-dir", *args], env=env,
        stdin=subprocess.DEVNULL, text=True, capture_output=capture, timeout=300,
        check=not capture)


def inventory():
    result = {}
    for d in md.distributions():
        name = re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower()
        if name in result:
            raise ValueError("Duplicate installed Python distribution: " + name)
        result[name] = d.version
    return result


def check_delta(before, after, reviewed):
    for name, version in reviewed["old"].items():
        if (version is None and name in before) or (version is not None and before.get(name) != version):
            raise ValueError("Unexpected installed Python baseline: " + name)
    wanted = dict(before)
    wanted.update(reviewed["new"])
    if after != wanted:
        raise ValueError("Unexpected Python package inventory delta")


def dependency_check():
    result = pip("check", capture=True)
    if result.returncode not in (0, 1) or result.stderr.strip():
        raise ValueError("Unable to check installed Python dependencies: " + result.stderr)
    lines = set(result.stdout.strip().splitlines())
    if result.returncode == 0:
        if lines != {"No broken requirements found."}:
            raise ValueError("Unexpected pip check success output")
        return set()
    if not lines or "No broken requirements found." in lines:
        raise ValueError("Unexpected pip check failure output")
    return lines


def acquisition_requirements(raw, reviewed):
    if plan(raw) != reviewed:
        raise ValueError("Python acquisition lock differs")
    model_line = "en-core-web-sm==3.8.0 --hash=sha256:" + MODEL_SHA256
    direct_line = "en-core-web-sm @ " + MODEL_URL + " --hash=sha256:" + MODEL_SHA256
    lines = raw.decode("ascii").splitlines()
    if lines.count(model_line) != 1:
        raise ValueError("Unexpected model requirement")
    return "\n".join(direct_line if line == model_line else line for line in lines) + "\n"


def acquire(bundle, reviewed):
    # Only acquisition uses the official model release URL. The installed
    # lock remains a name/version/hash lock for strictly offline pip.
    requirements = acquisition_requirements((bundle/"python-requirements.txt").read_bytes(), reviewed)
    with tempfile.TemporaryDirectory(prefix="webui-wheel-acquire-") as directory:
        path = Path(directory)/"requirements.txt"
        path.write_text(requirements, encoding="ascii")
        pip("download", "--index-url", "https://pypi.org/simple", "--only-binary=:all:",
            "--no-deps", "--require-hashes",
            "--dest", str(bundle/"wheels"), "-r", str(path))
    verify(bundle, reviewed)
    print("PASS exact thirteen hash-locked Python wheels", flush=True)


def install(bundle, reviewed):
    verify(bundle, reviewed)
    before = inventory()
    check_delta(before, dict(before, **reviewed["new"]), reviewed)
    baseline = dependency_check()
    pip("install", "--no-index", "--no-deps", "--only-binary=:all:", "--require-hashes",
        "--no-compile", "--find-links", str(bundle/"wheels"),
        "-r", str(bundle/"python-requirements.txt"))
    after = inventory()
    check_delta(before, after, reviewed)
    remaining = dependency_check()
    print("Baseline dependency conflicts:", sorted(baseline), flush=True)
    print("Remaining dependency conflicts:", sorted(remaining), flush=True)
    if remaining - baseline:
        raise ValueError("New Python dependency conflicts")
    verify(bundle, reviewed)
    evidence = Path("/opt/ai-contained/build")
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence/"webui-python-installed.json").write_text(json.dumps(after, sort_keys=True)+"\n")
    (evidence/"webui-python-check.json").write_text(json.dumps({
        "baseline_conflicts":sorted(baseline), "remaining_conflicts":sorted(remaining),
        "new_conflicts":[]}, sort_keys=True)+"\n")
    (evidence/"webui-python-requirements.txt").write_bytes((bundle/"python-requirements.txt").read_bytes())
    print("PASS exact eleven Python replacements and two required additions, no new dependency conflicts", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] not in (["acquire"], ["install"]):
        raise SystemExit("Select acquire or install")
    bundle = Path("/bundle")
    reviewed = plan((bundle/"python-requirements.txt").read_bytes())
    (acquire if sys.argv[1] == "acquire" else install)(bundle, reviewed)
