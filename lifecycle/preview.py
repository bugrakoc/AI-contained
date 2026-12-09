# SPDX-License-Identifier: GPL-3.0-only
"""Shared immutable image identity and recipe digest helpers."""
import hashlib
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
COMPONENTS = ("inference", "webui", "execution")
ID = re.compile(r"(?:sha256:)?([0-9a-f]{64})")
class RenderError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalize_id(value):
    match = ID.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise RenderError("Expected full immutable image ID")
    return match.group(1)
