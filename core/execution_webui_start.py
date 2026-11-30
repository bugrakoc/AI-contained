# SPDX-License-Identifier: GPL-3.0-only
"""Packaged M2 WebUI entrypoint. No runtime installs or dynamic machine discovery."""
import asyncio
import json
import os
import stat
import sys
from importlib.util import find_spec
from pathlib import Path

import execution_relay
from execution_guard import ExecutionRouteGuard
from execution_http_policy import install_machine_policy, restricted_machine_client
from execution_config_policy import install_config_policy
from execution_optional import install_optional_machine_policy
from execution_schema_policy import SCHEMA_URL, install_schema_policy, verify_live_schema


def prepare_environment():
    for name in ("WEBUI_SECRET_KEY", "WEBUI_ADMIN_EMAIL", "WEBUI_ADMIN_PASSWORD", "OPEN_TERMINAL_API_KEY"):
        if not os.environ.get(name):
            raise SystemExit("Missing required bootstrap configuration")
    key = os.environ["OPEN_TERMINAL_API_KEY"]
    if len(key) < 32 or not key.isascii() or any(c.isspace() for c in key):
        raise SystemExit("Invalid dedicated Execution key")
    if not os.statvfs("/ipc").f_flag & os.ST_RDONLY:
        raise SystemExit("Execution IPC mount must be read-only in WebUI")
    if not stat.S_ISSOCK(os.lstat(execution_relay.SOCKET).st_mode):
        raise SystemExit("Expected Execution Unix socket")
    os.environ.update(
        USE_OLLAMA_DOCKER="false",
        OLLAMA_BASE_URL="http://10.203.71.2:11435",
        OLLAMA_BASE_URLS="http://10.203.71.2:11435",
        ENABLE_PLUGINS="true", ENABLE_TOOL_SERVERS="true",
        ENABLE_TOOLS="false", ENABLE_FUNCTIONS="false",
        ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS="false",
        ENABLE_PERSISTENT_CONFIG="false", ENABLE_OAUTH_PERSISTENT_CONFIG="false",
        SAFE_MODE="true", OFFLINE_MODE="true", HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1", ENABLE_VERSION_UPDATE_CHECK="false",
        DO_NOT_TRACK="true", SCARF_NO_ANALYTICS="true", ANONYMIZED_TELEMETRY="false",
        ENABLE_OPENAI_API="false", ENABLE_DIRECT_CONNECTIONS="false",
        ENABLE_CODE_EXECUTION="false", ENABLE_CODE_INTERPRETER="false",
        ENABLE_WEB_SEARCH="false", ENABLE_COMMUNITY_SHARING="false",
        ENABLE_SIGNUP="false", WEBUI_AUTH="true",
        ENABLE_TITLE_GENERATION="false", ENABLE_TAGS_GENERATION="false",
        ENABLE_FOLLOW_UP_GENERATION="false", ENABLE_AUTOCOMPLETE_GENERATION="false",
        AIOHTTP_CLIENT_ALLOW_REDIRECTS="false", TOOL_SERVER_CONNECTIONS="[]",
        STATIC_DIR="/tmp/ai-contained-static",
        # Outer machine response filter deliberately removes untrusted headers.
        # Keep browser-facing bodies identity encoded to avoid corrupting JSON/downloads.
        ENABLE_COMPRESSION_MIDDLEWARE="false",
        MACHINE_CONNECTIONS=json.dumps([{
            "id": "ai-contained-execution", "name": "AI-contained Execution",
            "url": "http://127.0.0.1:18081", "path": "/openapi.json",
            "enabled": True, "server_type": "terminal", "auth_type": "bearer",
            "key": key, "forward_cookies": False,
            "config": {"access_grants": [], "working_directory_context": True,
                       "chat_uploads": "filesystem"},
        }]),
    )


def check_backend_import():
    # Direct script execution puts /opt/ai-contained on sys.path rather
    # than the WORKDIR. Preserve the local policy module directory first.
    backend = Path("/app/backend")
    sys.path.insert(1, str(backend))
    spec = find_spec("open_webui")
    locations = [] if spec is None else (spec.submodule_search_locations or [])
    if not any(Path(location).resolve() == (backend / "open_webui").resolve()
               for location in locations):
        raise RuntimeError("Expected bundled Open WebUI backend on Python import path")


async def main():
    check_backend_import()
    prepare_environment()
    relay = await asyncio.start_server(execution_relay.relay, execution_relay.HOST,
                                       execution_relay.PORT, backlog=32)
    async with relay:
        # Refuse to serve WebUI until the pinned live contract and authentication
        # have been checked. Do not retry forever or follow redirects.
        import aiohttp
        async with restricted_machine_client(
            SCHEMA_URL, timeout=aiohttp.ClientTimeout(total=15)
        ) as client:
            async with client.get(SCHEMA_URL, allow_redirects=False) as response:
                if response.status != 200:
                    raise RuntimeError("Execution schema check failed")
                verify_live_schema(await response.json())
            async with client.get("http://127.0.0.1:18081/files/cwd",
                                  allow_redirects=False) as response:
                if response.status != 200:
                    raise RuntimeError("Execution authentication check failed")
        from open_webui.main import app
        from open_webui.env import ENABLE_TOOL_SERVERS, ENABLE_TOOLS, ENABLE_FUNCTIONS, ENABLE_COMPRESSION_MIDDLEWARE
        if ENABLE_COMPRESSION_MIDDLEWARE:
            raise RuntimeError("AI-contained requires uncompressed browser responses")
        if not ENABLE_TOOL_SERVERS or ENABLE_TOOLS or ENABLE_FUNCTIONS:
            raise RuntimeError("Unexpected effective WebUI plugin policy")
        install_machine_policy()
        install_config_policy()
        install_schema_policy()
        install_optional_machine_policy()
        print("AI-contained M2: live schema checked; fixed machine policies installed", flush=True)
        import uvicorn
        server = uvicorn.Server(uvicorn.Config(
            ExecutionRouteGuard(app), host="0.0.0.0", port=8080,
            workers=1, lifespan="on", proxy_headers=False, access_log=False,
        ))
        await server.serve()
        if not server.started:
            raise RuntimeError("WebUI failed startup")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-imports"]:
        check_backend_import()
        print("PASS packaged backend import resolution")
    else:
        asyncio.run(main())
