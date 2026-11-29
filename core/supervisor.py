# SPDX-License-Identifier: GPL-3.0-only
"""Start Core services, fail as a unit, and shut down child process groups."""
import os
import signal
import subprocess
import sys
import time
import urllib.request

STOP = False
CHILDREN = []


def stop(_signum, _frame):
    global STOP
    STOP = True


def start(argv, env=None):
    child = subprocess.Popen(argv, start_new_session=True, env=env)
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
    if not os.environ.get("WEBUI_SECRET_KEY"):
        print("Missing required WebUI secret", file=sys.stderr)
        return 1
    if not os.environ.get("WEBUI_ADMIN_EMAIL") or not os.environ.get("WEBUI_ADMIN_PASSWORD"):
        print("Missing operator bootstrap credentials", file=sys.stderr)
        return 1
    # Do not give Ollama or the proxy WebUI credentials.
    worker_env = {k: v for k, v in os.environ.items()
                  if k not in ("WEBUI_SECRET_KEY", "WEBUI_ADMIN_EMAIL", "WEBUI_ADMIN_PASSWORD")}
    try:
        start(["ollama", "serve"], worker_env)
        wait_ready("http://127.0.0.1:11434/api/version", 90)
        start([sys.executable, "/opt/ai-contained/inference_proxy.py"], worker_env)
        wait_ready("http://127.0.0.1:11435/api/version", 20)
        start([sys.executable, "-m", "uvicorn", "open_webui.main:app",
               "--host", "0.0.0.0", "--port", "8080", "--workers", "1",
               "--no-proxy-headers"])
        wait_ready("http://127.0.0.1:8080/health", 300)
        print("Core services ready", flush=True)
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
