# SPDX-License-Identifier: GPL-3.0-only
"""Launch WebUI without upstream runtime installers."""
import os

for key in ("WEBUI_SECRET_KEY", "WEBUI_ADMIN_EMAIL", "WEBUI_ADMIN_PASSWORD"):
    if not os.environ.get(key):
        raise SystemExit("Missing required WebUI bootstrap configuration")
os.execvp("python", ["python", "-m", "uvicorn", "open_webui.main:app",
                    "--host", "0.0.0.0", "--port", "8080", "--workers", "1",
                    "--no-proxy-headers"])
