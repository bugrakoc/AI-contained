# SPDX-License-Identifier: GPL-3.0-only
"""Non-mutating fresh-install host checks. Never grants installation authority."""
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from lifecycle import preview

SUBNET = ipaddress.ip_network("10.203.71.0/29")
PORT = 18080
GENERATOR = "/usr/lib/systemd/system-generators/podman-system-generator"
SERVICE_NAMES = tuple("ai-contained-" + c + ".service" for c in preview.COMPONENTS) + (
    "ai-contained-network.service", "ai-contained-ipc.service", "ai-contained.target")
# These identify the historical operator-tested artifacts only. Do not treat
# a local tag, image label or self-generated inventory as independent provenance.
LEGACY_IDS = {
    "inference": "9ce2de892423355d8c7882a42a4965688d8de5ea7ce82740a77a86049b6c076e",
    "webui": "f33f745a10b345b30a3b95cd8ea7c79e01fccae4c6395c18a79640c93cdbbb3f",
    "execution": "77505c6ad83a25c1d47a2397d81279890c7a49fb5d3f29c4abed0b11932684de",
}


class CheckError(ValueError):
    pass


def network(value):
    if not isinstance(value, str) or not value:
        raise CheckError("Malformed network inventory")
    try:
        return ipaddress.ip_network(value, strict=False)
    except ValueError:
        raise CheckError("Malformed network prefix") from None


def route_conflicts(raw):
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise CheckError("Malformed route inventory")
    conflicts = 0
    for row in rows:
        if not isinstance(row, dict):
            raise CheckError("Malformed route entry")
        dst = row.get("dst")
        if dst == "default":
            continue
        if dst is None:
            raise CheckError("Missing route destination")
        prefix = network(dst)
        if prefix.version == 4 and prefix.prefixlen and prefix.overlaps(SUBNET):
            conflicts += 1
    return conflicts


def podman_conflicts(raw):
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise CheckError("Malformed Podman subnet inventory")
    overlaps = 0
    for row in rows:
        if not isinstance(row, dict):
            raise CheckError("Malformed Podman subnet entry")
        prefix = network(row.get("subnet", row.get("Subnet")))
        if prefix.version == 4 and prefix.overlaps(SUBNET):
            overlaps += 1
    return overlaps


def image_evidence(images):
    matched = {c: images[c]["id"] == LEGACY_IDS[c] for c in preview.COMPONENTS}
    return {"legacy_r2_identity_matches": matched, "all_match": all(matched.values()),
            "provenance_verified": False,
            "note": "Historical M2 evidence is not portable build provenance."}


def hardware(query, mode):
    if mode == "cpu":
        return {"mode": "cpu", "host_checks_passed": True, "cuda_probe": "not-applicable"}, []
    if mode != "nvidia":
        raise CheckError("Invalid hardware profile")
    cdi = query("nvidia-ctk", "cdi", "list")
    visible = query("nvidia-smi", "-L")
    xserver = query("getsebool", "container_use_xserver_devices")
    broad = query("getsebool", "container_use_devices")
    result = {"mode": mode,
              "cdi_all": "nvidia.com/gpu=all" in cdi.splitlines(),
              "host_gpu_detected": bool(re.search(r"(?m)^GPU [0-9]+:", visible)),
              "temporary_xserver_permission_on": xserver == "container_use_xserver_devices --> on",
              "broad_devices_permission_off": broad == "container_use_devices --> off",
              "cuda_probe": "not-run; requires separate disposable container test"}
    result["host_checks_passed"] = all(result[k] for k in (
        "cdi_all", "host_gpu_detected", "temporary_xserver_permission_on", "broad_devices_permission_off"))
    return result, [] if result["host_checks_passed"] else ["NVIDIA host prerequisites not satisfied"]


def generator_check(files, expected=None):
    # Documented isolated Quadlet dry-run: temporary source files only.
    # Never call daemon-reload, install units or execute generated commands.
    if not Path(GENERATOR).is_file():
        raise CheckError("Quadlet generator not found")
    if expected is None:
        expected = {"ai-contained-" + c + ".service" for c in preview.COMPONENTS}
        expected.add("ai-contained-network.service")
    with tempfile.TemporaryDirectory(prefix="ai-contained-quadlet-check-") as directory:
        root = Path(directory)
        for rel, record in files.items():
            if rel.startswith("containers/systemd/"):
                (root / Path(rel).name).write_text(record["content"], encoding="utf-8")
        env = dict(os.environ, QUADLET_UNIT_DIRS=str(root))
        try:
            result = subprocess.run([GENERATOR, "--user", "--dryrun"], env=env,
                                    capture_output=True, text=True, timeout=30, check=False,
                                    stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            raise CheckError("Quadlet dry-run unavailable or timed out") from None
        # Quadlet can skip an invalid input rather than fail the entire generator.
        # Require a generated unit header for every expected service.
        generated = set(re.findall(r"(?m)^---[^\n]*?([a-zA-Z0-9_-]+\.service)\s*---\s*$", result.stdout))
        missing = sorted(expected - generated)
        return {"exit_code": result.returncode, "generated_expected_services": sorted(expected & generated),
                "missing_services": missing,
                "passed": result.returncode == 0 and not missing,
                "scope": "Quadlet generator only; native units and effective runtime not validated"}


def checks(query, podman, mode, inv, config, files, generate=generator_check):
    report, blockers = {}, []
    # No raw process names, host routes, arbitrary network names or GPU UUIDs
    # are returned to the caller.
    def attempt(key, callback):
        try:
            report[key] = callback()
        except (ValueError, OSError, RuntimeError) as exc:
            report[key] = {"passed": False, "error": type(exc).__name__}
            blockers.append("Unable to complete " + key + " check")

    def port():
        occupied = bool(query("ss", "-H", "-ltn", "sport = :" + str(PORT)).strip())
        if occupied:
            blockers.append("TCP port 18080 already occupied")
        return {"port": PORT, "occupied": occupied}

    def routes():
        count = route_conflicts(query("ip", "-j", "-4", "route", "show", "table", "all"))
        if count:
            blockers.append("Host route overlaps inference subnet")
        return {"overlapping_routes": count}

    def networks():
        count = 0
        names = podman("network", "ls", "--format", "{{.Name}}").splitlines()
        for name in names:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name):
                raise CheckError("Unexpected network name")
            count += podman_conflicts(podman("network", "inspect", "--format", "{{json .Subnets}}", name))
        if count:
            blockers.append("Existing Podman network overlaps inference subnet")
        return {"overlapping_subnets": count}

    def units():
        collisions = []
        for unit in SERVICE_NAMES:
            state = query("systemctl", "--user", "show", unit, "-p", "LoadState", "--value")
            if state != "not-found":
                collisions.append(unit)
        helper = config / "ai-contained/m3/ipc-lifecycle.sh"
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        if not runtime or not Path(runtime).is_absolute():
            raise CheckError("XDG_RUNTIME_DIR missing or invalid")
        occupied = any(p.exists() or p.is_symlink() for p in
                       (helper, Path(runtime) / "ai-contained-ipc"))
        if collisions or occupied:
            blockers.append("Existing M3 unit, helper or IPC path")
        return {"loaded_or_masked_units": collisions, "helper_or_ipc_exists": occupied}

    def gpu():
        data, errors = hardware(query, mode)
        blockers.extend(errors)
        return data

    def quadlets():
        data = generate(files)
        if not data["passed"]:
            blockers.append("Quadlet generation failed or incomplete")
        return data

    for key, callback in (("port", port), ("routes", routes), ("podman_networks", networks),
                          ("systemd", units), ("hardware", gpu), ("quadlet", quadlets)):
        attempt(key, callback)
    return report, blockers
