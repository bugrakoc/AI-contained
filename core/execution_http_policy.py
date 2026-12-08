# SPDX-License-Identifier: GPL-3.0-only
"""Restricted native machine-client factory for the pinned WebUI integration.

This is scoped to machine/tool-server HTTP clients, not a global firewall.
"""
import sys
import os
import hmac
from multidict import CIMultiDict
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


# Only metadata needed by the pinned native machine proxy/tool call paths.
# aiohttp adds its own Host, framing and WebSocket protocol headers.
ALLOWED_HEADERS = frozenset({
    "authorization", "x-user-id", "x-session-id", "content-type",
    "accept", "x-workspace-directory",
})
REQUEST_OPTIONS = frozenset({
    "headers", "cookies", "ssl", "allow_redirects", "json", "data", "params",
})
WS_OPTIONS = frozenset({"headers", "ssl", "params"})


class RestrictedSession:
    """Expose only reviewed session operations; validate kwargs before aiohttp."""

    def __init__(self, session, key):
        self._session = session
        self._key = key

    @property
    def trust_env(self):
        return self._session.trust_env

    async def close(self):
        await self._session.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    def _options(self, kwargs, websocket=False):
        kwargs = dict(kwargs)
        if set(kwargs) - (WS_OPTIONS if websocket else REQUEST_OPTIONS):
            raise MachinePolicyError("AI-contained: unreviewed machine request option")
        if kwargs.pop("cookies", None):
            raise MachinePolicyError("AI-contained: machine cookie forwarding blocked")
        headers = CIMultiDict(kwargs.pop("headers", None) or {})
        if any(name.lower() not in ALLOWED_HEADERS for name in headers):
            raise MachinePolicyError("AI-contained: unreviewed machine request header")
        auth = headers.getall("Authorization", [])
        if auth and (len(auth) != 1 or not hmac.compare_digest(
            auth[0].encode("utf-8"), ("Bearer " + self._key).encode("utf-8")
        )):
            raise MachinePolicyError("AI-contained: foreign machine credential blocked")
        headers["Authorization"] = "Bearer " + self._key
        kwargs["headers"] = headers
        return kwargs

    def request(self, method, url, **kwargs):
        check_destination(url)
        return self._session.request(method, url, **self._options(kwargs))

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)

    def delete(self, url, **kwargs):
        return self.request("DELETE", url, **kwargs)

    def put(self, url, **kwargs):
        return self.request("PUT", url, **kwargs)

    def patch(self, url, **kwargs):
        return self.request("PATCH", url, **kwargs)

    def ws_connect(self, url, **kwargs):
        check_destination(url)
        return self._session.ws_connect(url, **self._options(kwargs, websocket=True))


def restricted_machine_client(url, user_id=None, service="open_terminal", **kwargs):
    if os.environ.get("AI_CONTAINED_EXECUTION", "enabled") != "enabled":
        raise MachinePolicyError("AI-contained: machine access disabled")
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
    key = os.environ.get("OPEN_TERMINAL_API_KEY", "")
    if not key or not key.isascii() or any(c.isspace() for c in key):
        raise MachinePolicyError("AI-contained: dedicated machine key missing or invalid")
    session = aiohttp.ClientSession(
        trust_env=False, cookie_jar=aiohttp.DummyCookieJar(),
        auto_decompress=False, headers={"Accept-Encoding": "identity"},
        trace_configs=[trace], **kwargs
    )
    return RestrictedSession(session, key)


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
