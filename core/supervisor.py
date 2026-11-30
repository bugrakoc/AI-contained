# SPDX-License-Identifier: GPL-3.0-only
"""Start inference services, fail as a unit, and shut down child process groups."""
import os
import signal
import subprocess
import sys
import time
import threading
import urllib.request
from gpu_policy import Discovery, mode, require_cuda

STOP = False
CHILDREN = []


def stop(_signum, _frame):
    global STOP
    STOP = True


def start(argv, env=None, **kwargs):
    child = subprocess.Popen(argv, start_new_session=True, env=env, **kwargs)
    CHILDREN.append(child)
    return child


def wait_ready(url, timeout):
    deadline = time.monotonic() + timeout
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while not STOP and time.monotonic() < deadline:
        if any(p.poll() is not None for p in CHILDREN):
            raise RuntimeError("Core service exited during startup")
        try:
            with opener.open(url, timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError("Core startup interrupted or timed out: " + url)


def shutdown():
    for child in reversed(CHILDREN):
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and any(p.poll() is None for p in CHILDREN):
        time.sleep(0.1)
    for child in CHILDREN:
        if child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        child.wait()


def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        require_cuda()
        if mode() == "nvidia":
            discovery = Discovery()
            ollama = start(["ollama", "serve"], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace",
                           bufsize=1)
            threading.Thread(target=discovery.pump, args=(ollama.stdout,),
                             daemon=True).start()
            deadline = time.monotonic() + 90
            while not discovery.finished.wait(0.25):
                if STOP or ollama.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("AI-contained: NVIDIA discovery interrupted or timed out")
            if not discovery.accepted:
                raise RuntimeError("AI-contained: Ollama did not discover CUDA; CPU fallback blocked")
            require_cuda()
            print("AI-contained: NVIDIA startup checks passed", flush=True)
        else:
            start(["ollama", "serve"])
        wait_ready("http://127.0.0.1:11434/api/version", 90)
        start([sys.executable, "/opt/ai-contained/inference_proxy.py"])
        wait_ready("http://127.0.0.1:11435/api/version", 20)
        print("Inference services ready", flush=True)
        while not STOP:
            if any(p.poll() is not None for p in CHILDREN):
                raise RuntimeError("Core service exited")
            time.sleep(0.5)
        return 0
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 0 if STOP else 1
    finally:
        shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
