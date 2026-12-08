# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from execution_guard import blocked, ExecutionRouteGuard


def scope(path, method="GET", kind="http"):
    return {"type": kind, "method": method, "path": path, "query_string": b"", "headers": []}


class ExecutionProfileTests(unittest.IsolatedAsyncioTestCase):
    def test_core_denies_machine_access_and_config_mutation(self):
        for path, method, kind in (
            ("/api/v1/machines/ai-contained-execution/files/cwd", "GET", "http"),
            ("/api/v1/machines/ai-contained-execution/execute", "POST", "http"),
            ("/api/v1/machines/ai-contained-execution/openapi.json", "GET", "http"),
            ("/api/v1/machines/other", "GET", "http"),
            ("/api/v1/machines/ai-contained-execution", "GET", "websocket"),
            ("/api/v1/machines", "POST", "http"),
            ("/api/v1/configs/connections", "GET", "http"),
            ("/api/v1/configs", "POST", "http"),
            ("/api/v1/tether", "GET", "http"),
        ):
            with self.subTest(path=path, method=method, kind=kind):
                self.assertTrue(blocked(scope(path, method, kind), execution_enabled=False))

    def test_full_profile_keeps_reviewed_route(self):
        self.assertFalse(blocked(scope("/api/v1/machines/ai-contained-execution/files/cwd")))
        self.assertTrue(blocked(scope("/api/v1/machines/other/files/cwd")))
        self.assertFalse(blocked(scope("/api/chat/completions", "POST"), execution_enabled=False))

    async def test_core_machine_request_never_reaches_upstream(self):
        app, send = AsyncMock(), AsyncMock()
        guard = ExecutionRouteGuard(app, execution_enabled=False)
        await guard(scope("/api/v1/machines/ai-contained-execution/execute", "POST"), AsyncMock(), send)
        app.assert_not_awaited()
        self.assertEqual(send.await_args_list[0].args[0]["status"], 403)
