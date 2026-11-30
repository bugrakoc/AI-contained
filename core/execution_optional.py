# SPDX-License-Identifier: GPL-3.0-only
"""Compatibility for optional skill discovery on the restricted machine.

No skill endpoints are exposed. Only an authorized, exact, read-only optional
listing receives a synthetic empty result; all other calls retain native
behavior and the restricted machine HTTP policy.
"""
import inspect
import sys

MACHINE_ID = "ai-contained-execution"
MACHINE_URL = "http://127.0.0.1:18081"


def wrap_machine_json(original, resolve):
    async def get_machine_json(request, user, metadata, path, extra_params=None,
                               *, file=None, method="GET", body=None):
        if (path == "/skills" and method == "GET" and file is None and body is None
                and (metadata or {}).get("machine_id") == MACHINE_ID):
            resolved = await resolve(request, user, metadata)
            if not resolved:
                return None
            connection, _, _ = resolved
            if (connection.get("id") == MACHINE_ID
                    and connection.get("url") == MACHINE_URL
                    and connection.get("service", "open_terminal") == "open_terminal"):
                return []
            # Fail closed rather than synthesize for an unexpected destination.
            raise RuntimeError("Unexpected optional machine discovery destination")
        return await original(request, user, metadata, path, extra_params,
                              file=file, method=method, body=body)
    return get_machine_json


def install_optional_machine_policy():
    from open_webui.utils import machines
    original = machines.get_machine_json
    expected = ("request", "user", "metadata", "path", "extra_params", "file", "method", "body")
    if tuple(inspect.signature(original).parameters) != expected:
        raise RuntimeError("Unexpected WebUI optional machine discovery signature")
    replacement = wrap_machine_json(original, machines.resolve_machine_connection)
    for name, module in tuple(sys.modules.items()):
        if name.startswith("open_webui.") and module is not None:
            if getattr(module, "get_machine_json", None) is original:
                module.get_machine_json = replacement
    if machines.get_machine_json is not replacement:
        raise RuntimeError("Failed to install optional machine discovery policy")
