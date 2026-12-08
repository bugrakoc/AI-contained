# SPDX-License-Identifier: GPL-3.0-only
"""Pin operator-managed connection defaults in the pinned WebUI config API.

Install after importing the upstream app and before its lifespan. This is
defense in depth, not a sandbox against arbitrary Python execution in WebUI.
"""
import copy
import hmac
import os
from fastapi import HTTPException

PREFIXES = ("machines.", "tool_server.", "ollama.", "openai.")


def protected(key):
    return key in {p[:-1] for p in PREFIXES} or key.startswith(PREFIXES)


def denied():
    return HTTPException(status_code=403, detail="AI-contained: operator-managed connection configuration")


def install_config_policy(*, execution_enabled=True):
    from open_webui.models.config import Config
    if getattr(Config, "_ai_contained_connection_policy", False):
        return
    if Config.PERSISTENT_ENABLED or Config.OAUTH_PERSISTENT_ENABLED:
        raise RuntimeError("AI-contained requires nonpersistent upstream configuration")
    locked = copy.deepcopy({k: v for k, v in Config.DEFAULTS.items() if protected(k)})
    connections = locked.get("machines.connections")
    key = os.environ.get("OPEN_TERMINAL_API_KEY", "")
    if not execution_enabled:
        if connections != [] or key:
            raise RuntimeError("Core-only requires empty machine configuration")
    else:
        if not isinstance(connections, list) or len(connections) != 1:
            raise RuntimeError("Expected exactly one operator-managed machine")
        machine = connections[0]
        if not key or not isinstance(machine.get("key"), str) or not hmac.compare_digest(
            machine["key"].encode("utf-8"), key.encode("utf-8")
        ):
            raise RuntimeError("Machine credential does not match operator-managed key")
        if (machine.get("id") != "ai-contained-execution"
                or machine.get("url") != "http://127.0.0.1:18081"
                or machine.get("path") != "/openapi.json"
                or machine.get("auth_type") != "bearer"
                or machine.get("forward_cookies") is not False
                or machine.get("enabled") is not True
                or machine.get("server_type") != "terminal"
                or machine.get("service", "open_terminal") != "open_terminal"
                or (machine.get("config") or {}).get("chat_uploads") != "filesystem"):
            raise RuntimeError("Unexpected machine configuration")
    if locked.get("tool_server.connections") != [] or locked.get("openai.enable") is not False:
        raise RuntimeError("Unexpected external connection configuration")

    original_default = Config.default_value
    original_persistent = Config.persistent_enabled_for
    original_get = Config.get
    original_get_many = Config.get_many
    original_namespace = Config.get_namespace
    original_all = Config.get_all
    original_upsert = Config.upsert
    original_delete = Config.delete

    def default_value(cls, key, default=None):
        if protected(key):
            return copy.deepcopy(locked.get(key, default))
        return original_default(key, default)

    def persistent_enabled_for(cls, key):
        return False if protected(key) else original_persistent(key)

    async def get(key, default=None, *, db=None):
        if protected(key):
            return copy.deepcopy(locked.get(key, default))
        return await original_get(key, default, db=db)

    async def get_many(*keys, db=None):
        values = await original_get_many(*(k for k in keys if not protected(k)), db=db)
        values.update({k: copy.deepcopy(locked[k]) for k in keys if k in locked})
        return values

    async def get_namespace(namespace):
        values = await original_namespace(namespace)
        values = {k: v for k, v in values.items() if not protected(k)}
        values.update({k: copy.deepcopy(v) for k, v in locked.items() if k.startswith(namespace + ".")})
        return values

    async def get_all():
        values = await original_all()
        values = {k: v for k, v in values.items() if not protected(k)}
        values.update(copy.deepcopy(locked))
        return values

    async def upsert(updates, *, db=None):
        # Reject mixed updates atomically before the upstream function runs.
        if any(protected(k) for k in updates):
            raise denied()
        return await original_upsert(updates, db=db)

    async def delete(key):
        if protected(key):
            raise denied()
        return await original_delete(key)

    def configure(cls, **kwargs):
        raise RuntimeError("AI-contained: configuration already initialized")

    Config.default_value = classmethod(default_value)
    Config.persistent_enabled_for = classmethod(persistent_enabled_for)
    Config.get = staticmethod(get)
    Config.get_many = staticmethod(get_many)
    Config.get_namespace = staticmethod(get_namespace)
    Config.get_all = staticmethod(get_all)
    Config.upsert = staticmethod(upsert)
    Config.delete = staticmethod(delete)
    Config.configure = classmethod(configure)
    Config._ai_contained_connection_policy = True
