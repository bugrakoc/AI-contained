# SPDX-License-Identifier: GPL-3.0-only
"""Reviewed static Open Terminal discovery contract; no runtime schema trust."""
import copy
import json
import os
import sys
from pathlib import Path

from execution_http_policy import MachinePolicyError

SCHEMA_URL = "http://127.0.0.1:18081/openapi.json"
DEFERRED = frozenset({"send_user_terminal_input", "read_user_terminal", "display_file"})
EXPECTED = frozenset({
    "run_command", "list_processes", "get_process_status", "kill_process",
    "send_process_input", "list_files", "read_file", "write_file",
    "replace_file_content", "glob_search", "grep_search", "match_files",
    "search_files",
})
REVIEWED = json.loads(Path(__file__).with_name("execution_openapi_reviewed.json").read_text())


def normalized_schema(schema):
    # Only this upstream description is host-dependent. Do not trust it as
    # model-visible instructions; use the reviewed replacement text instead.
    value = copy.deepcopy(schema)
    value["paths"]["/execute"]["post"]["description"] = REVIEWED["paths"]["/execute"]["post"]["description"]
    return value


def verify_live_schema(schema):
    if normalized_schema(schema) != REVIEWED:
        raise MachinePolicyError("AI-contained: unreviewed OpenAPI schema change")


def approved_schema():
    value = copy.deepcopy(REVIEWED)
    seen = set()
    for route, methods in list(value["paths"].items()):
        for method, operation in list(methods.items()):
            name = operation["operationId"]
            if name in seen or name not in EXPECTED | DEFERRED:
                raise RuntimeError("Unexpected reviewed operation")
            seen.add(name)
            if name in DEFERRED:
                del methods[method]
        if not methods:
            del value["paths"][route]
    if seen != EXPECTED | DEFERRED:
        raise RuntimeError("Incomplete reviewed operation set")
    return value


async def reviewed_tool_server_data(url, headers, service="open_terminal", user_id=None):
    # Do not query the runtime server for tool definitions. Return a fresh
    # copy because WebUI modifies the title in the returned document.
    if (os.environ.get("AI_CONTAINED_EXECUTION", "enabled") != "enabled"
            or str(url) != SCHEMA_URL or service != "open_terminal"):
        raise MachinePolicyError("AI-contained: machine destination blocked")
    return approved_schema()


def install_schema_policy():
    from open_webui.utils import tools
    original = tools.get_tool_server_data
    if original is reviewed_tool_server_data:
        return
    for name, module in tuple(sys.modules.items()):
        if name.startswith("open_webui.") and module is not None:
            if getattr(module, "get_tool_server_data", None) is original:
                module.get_tool_server_data = reviewed_tool_server_data
    if tools.get_tool_server_data is not reviewed_tool_server_data:
        raise RuntimeError("Failed to install reviewed schema policy")
