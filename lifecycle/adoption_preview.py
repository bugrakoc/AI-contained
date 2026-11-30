# SPDX-License-Identifier: GPL-3.0-only
"""Read-only transition proposal for the validated M2 footprint."""
import json
from lifecycle import preview, core_build

# Historical operator regression evidence, not a portable provenance lock.
REVIEWED = {
    "inference": ("4bc38fa3344375e047879e5c7d8c38b67762cc54c2c2b41db061c7722b1b6265",
                  "f3e5602b5265f231c9fe9cd51b3dadffe34ad27383859404e2b37d4507b99198"),
    "webui": ("7351d0b1e9a03c9a7efea5ea5670acb0a05eb1c1fe2fa7514f379409ac28cc0a",
              "a20b27d099f3e60fd789f934453d0783d23d818b2992db91fa38186e0baf4e31"),
    "execution": ("aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397",
                  "8029a8e358b6672ca914a3b3e08cd9024bf605743897b00d92d436c6ec42cae0"),
}
VOLUMES = {
    "models": "ai-contained-m1-models",
    "ollama-state": "ai-contained-m1-ollama-state",
    "ui": "ai-contained-m2-ui",
    "cache": "ai-contained-m2-cache",
    "workspace": "ai-contained-m2-workspace",
}
SECRETS = {
    "webui-key": "ai-contained-m2-webui-key",
    "admin-email": "ai-contained-m1-admin-email",
    "admin-password": "ai-contained-m1-admin-password",
    "execution-key": "ai-contained-m2-execution-key",
}
MOUNTS = {
    "inference": {"models": ("/models", False), "ollama-state": ("/root/.ollama", True)},
    "webui": {"ui": ("/app/backend/data", True), "cache": ("/cache", True)},
    "execution": {"workspace": ("/home/user/workspace", True)},
}
NAMES = {"inference": "ai-contained-m1-inference", "webui": "ai-contained-m2-webui",
         "execution": "ai-contained-m2-execution"}


def mount_check(component, rows):
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise core_build.BuildError("Malformed mount inventory")
    expected = {VOLUMES[key]: value for key, value in MOUNTS[component].items()}
    actual = {}
    for row in rows:
        if row.get("Type") != "volume":
            continue
        name = row.get("Name")
        if not isinstance(name, str) or name in actual or type(row.get("RW")) is not bool:
            raise core_build.BuildError("Invalid or duplicate named mount")
        actual[name] = (row.get("Destination"), row["RW"])
    return actual == expected


def mapped_files(images, mode, config):
    files = preview.render(images, mode, config)
    # Retain existing named bridge + Quadlet. No new bridge with an overlapping
    # subnet and no network deletion. New units explicitly depend on old
    # .network; review its lifecycle before any transition.
    del files["containers/systemd/ai-contained.network"]
    for path, record in files.items():
        if not path.endswith(".container"):
            continue
        content = record["content"]
        for key, old in VOLUMES.items():
            content = content.replace("Volume=ai-contained-" + key + ":", "Volume=" + old + ":")
        for key, old in SECRETS.items():
            content = content.replace("Secret=ai-contained-" + key + ",", "Secret=" + old + ",")
        content = content.replace("Network=ai-contained.network\n", "Network=ai-contained-m1.network\n")
        record["content"] = content
        record["sha256"] = preview.digest(content.encode())
    return files


def proposal(config, mode, legacy, inventory, services, podman, read_owned):
    blockers = list(legacy["blockers"])
    images = {}
    for component, (image, plan) in REVIEWED.items():
        fields = podman("image", "inspect", "--format",
                        '{{.Id}} {{.Os}} {{.Architecture}} {{index .Labels "io.ai-contained.build-plan"}}',
                        image).split()
        if len(fields) != 4 or (preview.normalize_id(fields[0]), *fields[1:]) != (
                image, "linux", "amd64", plan):
            raise core_build.BuildError("Reviewed candidate identity or label mismatch: " + component)
        images[component] = {"id": image, "platform": "linux/amd64", "build_plan": plan}
    mounts = {}
    consumers = {}
    for component, name in NAMES.items():
        state = services[component]
        if state != {"unit_state": "active", "container_health": "running healthy"}:
            blockers.append("Legacy component is not active and healthy: " + component)
        if not inventory["containers"].get(name):
            mounts[component] = False
        else:
            mounts[component] = mount_check(component, json.loads(podman(
                "container", "inspect", "--format", "{{json .Mounts}}", name)))
        if not mounts[component]:
            blockers.append("Named mount mismatch: " + component)
        for key in MOUNTS[component]:
            volume = VOLUMES[key]
            rows = podman("ps", "--filter", "volume=" + volume, "--format", "{{.Names}}").splitlines()
            consumers[key] = {"expected_only": rows == [name], "count": len(rows)}
            if not consumers[key]["expected_only"]:
                blockers.append("Unexpected or missing active volume consumer: " + key)
    network = {"name": "ai-contained-m1-net", "strategy": "reuse-existing-bridge-and-quadlet",
               "present": inventory["network_present"]}
    if not network["present"]:
        blockers.append("Legacy bridge missing")
    else:
        data = json.loads(podman("network", "inspect", "--format",
                                 "{{json .Subnets}}", network["name"]))
        network["subnet_matches"] = (isinstance(data, list) and len(data) == 1
            and isinstance(data[0], dict) and data[0].get("subnet") == "10.203.71.0/29"
            and data[0].get("gateway") == "10.203.71.1")
        network["internal"] = podman("network", "inspect", "--format", "{{.Internal}}", network["name"]) == "true"
        network["dns_disabled"] = podman("network", "inspect", "--format", "{{.DNSEnabled}}", network["name"]) == "false"
        if not all(network[k] for k in ("subnet_matches", "internal", "dns_disabled")):
            blockers.append("Legacy bridge policy mismatch")
    extra = {}
    for rel in inventory["legacy_extra_units"]:
        extra[rel] = preview.digest(read_owned(config / rel))
    files = mapped_files(images, mode, config)
    report = {"schema": 1, "operation": "adoption-preview", "mode": mode,
              "apply_allowed": False, "provenance_verified": False,
              "historical_candidate_evidence_only": True,
              "legacy": legacy["records"], "legacy_extra_unit_hashes": extra,
              "images": images, "volumes": VOLUMES, "secrets_by_name_only": SECRETS,
              "preserve_inactive_volumes": ["ai-contained-m1-ui", "ai-contained-m1-cache"],
              "preserve_inactive_secrets": ["ai-contained-m1-webui-key"],
              "mount_matches": mounts, "active_volume_consumers": consumers,
              "network": network, "files": files,
              "required_before_apply": [
                  "Verify effective unit policy, drop-ins, network consumers and stopped-state ownership",
                  "Verify model layout without modifying the live store",
                  "Plan consistent backup of writable state and rollback; assess disk capacity",
                  "Test legacy network Quadlet dependency and native units in isolated generation",
                  "Confirm NVIDIA host policy and CUDA access or explicitly validate CPU workload",
                  "Resolve portable provenance and approval binding before executable adoption",
                  "Explicit approval of final migration and downtime; never run both stacks against writable volumes"],
              "blockers": blockers}
    report["plan_sha256"] = core_build.canonical(report)
    return report
