# SPDX-License-Identifier: GPL-3.0-only
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from execution_optional import MACHINE_ID, MACHINE_URL, wrap_machine_json
from execution_paths import allowed_http


class OptionalSkillsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.metadata = {"machine_id": MACHINE_ID, "chat_id": "synthetic"}
        self.original = AsyncMock(return_value="native")
        self.resolve = AsyncMock(return_value=(
            {"id": MACHINE_ID, "url": MACHINE_URL}, {}, {}
        ))
        self.call = wrap_machine_json(self.original, self.resolve)

    async def test_authorized_listing_empty_without_http(self):
        self.assertEqual(await self.call(None, "user", self.metadata, "/skills", {}), [])
        self.resolve.assert_awaited_once_with(None, "user", self.metadata)
        self.original.assert_not_awaited()

    async def test_unauthorized_listing(self):
        self.resolve.return_value = None
        self.assertIsNone(await self.call(None, "user", self.metadata, "/skills"))
        self.original.assert_not_awaited()

    async def test_unexpected_connection_fails_closed(self):
        self.resolve.return_value = ({"id": MACHINE_ID, "url": "http://other"}, {}, {})
        with self.assertRaises(RuntimeError):
            await self.call(None, "user", self.metadata, "/skills")
        self.original.assert_not_awaited()

    async def test_every_other_call_delegates(self):
        cases = [
            (self.metadata, "/skills/read", {}),
            (self.metadata, "/skills", {"method": "POST"}),
            (self.metadata, "/skills", {"file": {}}),
            (self.metadata, "/skills", {"body": {}}),
            ({"machine_id": "other"}, "/skills", {}),
            (self.metadata, "/files/list", {}),
        ]
        for metadata, path, kwargs in cases:
            with self.subTest(path=path, kwargs=kwargs):
                self.original.reset_mock()
                self.assertEqual(await self.call(None, "user", metadata, path, {}, **kwargs), "native")
                self.original.assert_awaited_once()
        self.resolve.assert_not_awaited()


class RouteTest(unittest.TestCase):
    def test_no_skill_routes_opened(self):
        for path in ("/skills", "/skills/read"):
            self.assertFalse(allowed_http("GET", path, internal=True))

    def test_literal_process_templates_denied(self):
        for method, suffix in (("DELETE", ""), ("POST", "/input"), ("GET", "/status")):
            self.assertFalse(allowed_http(method, "/execute/{process_id}" + suffix, internal=True))
            self.assertTrue(allowed_http(method, "/execute/20261130-120000-abcdef" + suffix, internal=True))


if __name__ == "__main__":
    unittest.main()
