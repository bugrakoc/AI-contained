# SPDX-License-Identifier: GPL-3.0-only
"""Desired configuration and deterministic Quadlets for the simplified lifecycle.

Pure functions only: no host mutation, acquisition, legacy state or authority.
"""
from pathlib import Path
import re

TEMPLATES = Path(__file__).resolve().parent / "templates"
PROFILES = {"local": ("inference", "webui", "execution"),
            "core": ("inference", "webui")}
MOUNTS = {"inference": ("models", "ollama-state"),
          "webui": ("ui", "cache"), "execution": ("workspace",)}
SECRETS = ("webui-key", "admin-email", "admin-password")
IMAGE = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"ai-contained-[a-zA-Z0-9][a-zA-Z0-9_.-]{0,109}")
SAFE_PATH = re.compile(r"/[a-zA-Z0-9_./-]+")
PREFIX = "ai-contained-"
TARGET = "systemd/user/ai-contained.target"
IPC = "systemd/user/ai-contained-ipc.service"
HELPER = "ai-contained/s1/ipc-lifecycle.sh"
NETWORK = "containers/systemd/ai-contained.network"
PERMIT = "ai-contained/s1/start.permit"


class ConfigError(ValueError):
    pass


def volume_keys(profile):
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ConfigError("Unsupported installation profile")
    return tuple(key for component in PROFILES[profile] for key in MOUNTS[component])


def validate(value):
    if not isinstance(value, dict) or set(value) != {"schema", "identity", "profile", "mode", "images", "volumes"}:
        raise ConfigError("Unexpected configuration fields")
    if type(value["schema"]) is not int or value["schema"] != 1:
        raise ConfigError("Unsupported configuration schema")
    if not isinstance(value["identity"], str) or not re.fullmatch(r"[0-9a-f]{32}", value["identity"]):
        raise ConfigError("Invalid installation identity")
    profile, mode = value["profile"], value["mode"]
    if not isinstance(profile, str) or profile not in PROFILES or mode not in ("cpu", "nvidia"):
        raise ConfigError("Invalid installation profile")
    images, volumes = value["images"], value["volumes"]
    if (not isinstance(images, dict) or set(images) != set(PROFILES[profile])
            or any(not isinstance(i, str) or not IMAGE.fullmatch(i) for i in images.values())
            or len(set(images.values())) != len(images)):
        raise ConfigError("Expected distinct immutable image IDs for selected components")
    if (not isinstance(volumes, dict) or set(volumes) != set(volume_keys(profile))
            or any(not isinstance(n, str) or not NAME.fullmatch(n) for n in volumes.values())
            or len(set(volumes.values())) != len(volumes)):
        raise ConfigError("Invalid or aliased project volume mapping")
    return value


def fresh(profile, mode, images, identity):
    return validate({"schema": 1, "identity": identity, "profile": profile, "mode": mode,
                     "images": dict(images),
                     "volumes": {key: PREFIX + key for key in volume_keys(profile)}})


def secret_names(value):
    validate(value)
    keys = SECRETS + (("execution-key",) if value["profile"] == "local" else ())
    return tuple(PREFIX + key for key in keys)


def container_path(component):
    if component not in MOUNTS:
        raise ConfigError("Unknown component")
    return "containers/systemd/" + PREFIX + component + ".container"


def service_names(value):
    validate(value)
    names = tuple(PREFIX + c + ".service" for c in PROFILES[value["profile"]])
    return names + (("ai-contained-ipc.service",) if value["profile"] == "local" else ())


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ConfigError("Unexpected reviewed template layout")
    return text.replace(old, new, 1)


def render(value, root):
    validate(value)
    root = Path(root)
    if not SAFE_PATH.fullmatch(str(root)) or ".." in root.parts:
        raise ConfigError("Unsupported absolute configuration path")
    local = value["profile"] == "local"
    components = PROFILES[value["profile"]]
    mode = value["mode"]
    permit = str(root / PERMIT)
    values = {c.upper(): value["images"][c] for c in components}
    values.update(MODE=mode, RAM="24" if mode == "nvidia" else "20",
                  TOTAL="28" if mode == "nvidia" else "20",
                  GPU="AddDevice=nvidia.com/gpu=all" if mode == "nvidia" else "",
                  HELPER=str(root / HELPER))
    paths = [NETWORK, TARGET, *(container_path(c) for c in components)]
    if local:
        paths.extend((IPC, HELPER))
    files = {}
    for rel in paths:
        name = Path(rel).name
        text = (TEMPLATES / name).read_text(encoding="utf-8")
        text = re.sub(r"@([A-Z]+)@", lambda match: values[match[1]], text)
        if rel not in (NETWORK, HELPER):
            text = replace_once(text, "[Unit]\n", "[Unit]\nAssertPathExists=" + permit + "\n")
        for component in components:
            if rel == container_path(component):
                for key in MOUNTS[component]:
                    text = replace_once(text, "Volume=" + PREFIX + key + ":",
                                        "Volume=" + value["volumes"][key] + ":")
        if rel == container_path("execution"):
            text = replace_once(text, "TimeoutStartSec=180\n",
                                "SuccessExitStatus=143\nRestartForceExitStatus=143\nTimeoutStartSec=180\n")
        if not local and rel == container_path("webui"):
            for old, new in (
                ("Requires=ai-contained-ipc.service\n", ""),
                ("Wants=ai-contained-inference.service ai-contained-execution.service\n",
                 "Wants=ai-contained-inference.service\n"),
                ("After=ai-contained-inference.service ai-contained-execution.service ai-contained-ipc.service\n",
                 "After=ai-contained-inference.service\n"),
                ("Volume=%t/ai-contained-ipc:/ipc:ro,z\n", ""),
                ("Secret=ai-contained-execution-key,type=env,target=OPEN_TERMINAL_API_KEY\n",
                 "Environment=AI_CONTAINED_EXECUTION=disabled\n"),
            ):
                text = replace_once(text, old, new)
        if not local and rel == TARGET:
            for directive in ("Wants=", "After="):
                text = replace_once(text, directive + "ai-contained-ipc.service ai-contained-execution.service ",
                                    directive)
        if re.search(r"@[A-Z]+@", text):
            raise ConfigError("Unresolved template token")
        files[rel] = text
    return files
