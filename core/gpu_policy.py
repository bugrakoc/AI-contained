# SPDX-License-Identifier: GPL-3.0-only
"""Explicit NVIDIA startup gate and bounded CUDA driver probe.

A successful probe establishes driver/device accessibility, not that a
particular inference request will be fully or partially GPU-offloaded.
"""
import ctypes
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

MODE_VAR = "AI_CONTAINED_INFERENCE_MODE"
ERROR = ("AI-contained: NVIDIA mode requires accessible CUDA devices. "
         "Check NVIDIA CDI and SELinux GPU permissions; CPU fallback blocked.")


def mode():
    value = os.environ.get(MODE_VAR, "cpu")
    if value not in {"cpu", "nvidia"}:
        raise RuntimeError("AI-contained: invalid inference mode")
    return value


def cuda_device_count():
    lib = ctypes.CDLL("libcuda.so.1")
    lib.cuInit.argtypes = [ctypes.c_uint]
    lib.cuInit.restype = ctypes.c_int
    lib.cuDeviceGetCount.argtypes = [ctypes.POINTER(ctypes.c_int)]
    lib.cuDeviceGetCount.restype = ctypes.c_int
    count = ctypes.c_int()
    if lib.cuInit(0) != 0 or lib.cuDeviceGetCount(ctypes.byref(count)) != 0:
        return 0
    return max(0, count.value)


def require_cuda():
    if mode() == "cpu":
        return
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--probe"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(ERROR) from error
    if result.returncode != 0:
        raise RuntimeError(ERROR)


class Discovery:
    """Observe the pinned Ollama 0.40.18 structured startup log.

    Only the initial discovery summary is authoritative. Missing or
    unrecognized log format fails closed instead of allowing CPU fallback.
    """
    def __init__(self):
        self.finished = threading.Event()
        self.cuda = False
        self.accepted = False

    def observe(self, line):
        if self.finished.is_set():
            return
        if ('msg="inference compute"' in line
                and re.search(r'(?:^|\s)library=CUDA(?:\s|$)', line)):
            self.cuda = True
        if 'msg="vram-based default context"' in line:
            match = re.search(r'(?:^|\s)total_vram="([0-9]+(?:\.[0-9]+)?) (?:B|KiB|MiB|GiB|TiB)"', line)
            self.accepted = self.cuda and match is not None and float(match[1]) > 0
            self.finished.set()

    def pump(self, stream):
        for line in stream:
            print(line, end="", flush=True)
            self.observe(line)


if __name__ == "__main__":
    if sys.argv[1:] != ["--probe"]:
        raise SystemExit(2)
    try:
        raise SystemExit(0 if cuda_device_count() > 0 else 1)
    except (OSError, AttributeError):
        raise SystemExit(1)
