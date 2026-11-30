# SPDX-License-Identifier: GPL-3.0-only
"""Restricted native machine-client factory for the pinned WebUI integration.

This is scoped to machine/tool-server HTTP clients, not a global firewall.
"""
import sys
import aiohttp
from yarl import URL
from execution_paths import allowed_http, allowed_ws
from execution_limits import response_rejection

HOST = "127.0.0.1"
PORT = 18081


class MachinePolicyError(aiohttp.ClientError):
    pass


def check_destination(value):
    try:
        url = URL(value)
        allowed = (
            url.scheme in {"http", "ws"}
            and url.raw_host == HOST
            and url.port == PORT
            and url.user is None
            and url.password is None
            and not url.fragment
        )
    except (TypeError, ValueError):
        allowed = False
    if not allowed:
        raise MachinePolicyError("AI-contained: machine destination blocked")


async def check_request(session, context, params):
    check_destination(params.url)
    path = params.url.raw_path
    # aiohttp WebSocket handshakes use GET and a ws URL. Permit only
    # the explicitly reviewed event/process streams.
    if params.url.scheme == "ws":
        allowed = params.method == "GET" and allowed_ws(path)
    else:
        allowed = allowed_http(params.method, path, internal=True)
    if not allowed:
        raise MachinePolicyError("AI-contained: machine API path blocked")


async def reject_redirect(session, context, params):
    # Never follow even a same-origin redirect. In particular the default
    # aiohttp redirect behavior during OpenAPI discovery is not trusted.
    raise MachinePolicyError("AI-contained: machine redirect blocked")


async def check_response(session, context, params):
    response = params.response
    # Upgrade is handled by the WebSocket protocol, not HTTP body framing.
    if response.status == 101 and params.url.scheme == "ws":
        return
    reason = response_rejection(response, params.url.raw_path)
    if reason:
        response.close()
        raise MachinePolicyError("AI-contained: " + reason)


def restricted_machine_client(url, user_id=None, service="open_terminal", **kwargs):
    check_destination(url)
    if service != "open_terminal":
        raise MachinePolicyError("AI-contained: machine service blocked")
    # Only options observed at the pinned call sites are accepted. Do not
    # accept caller-supplied connectors, base URLs, proxies or trace handlers.
    if set(kwargs) - {"timeout", "trust_env"}:
        raise MachinePolicyError("AI-contained: unsupported machine client options")
    kwargs.pop("trust_env", None)
    trace = aiohttp.TraceConfig()
    trace.on_request_start.append(check_request)
    trace.on_request_redirect.append(reject_redirect)
    trace.on_request_end.append(check_response)
    return aiohttp.ClientSession(
        trust_env=False, cookie_jar=aiohttp.DummyCookieJar(),
        auto_decompress=False, headers={"Accept-Encoding": "identity"},
        trace_configs=[trace], **kwargs
    )


def install_machine_policy():
    """Replace the pinned factory and already imported aliases before lifespan.

    Imports after installation resolve the replaced factory. Verify the
    expected native integration modules are patched; fail closed otherwise.
    """
    from open_webui.utils import machines, tools
    from open_webui.routers import machines as router
    original = machines.get_machine_client
    if original is restricted_machine_client:
        return
    if tools.get_machine_client is not original or router.get_machine_client is not original:
        raise RuntimeError("Unexpected WebUI machine client layout")
    for name, module in tuple(sys.modules.items()):
        if name.startswith("open_webui.") and module is not None:
            if getattr(module, "get_machine_client", None) is original:
                module.get_machine_client = restricted_machine_client
    if any(m.get_machine_client is not restricted_machine_client for m in (machines, tools, router)):
        raise RuntimeError("Failed to install machine client policy")
