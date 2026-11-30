# SPDX-License-Identifier: GPL-3.0-only
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from inference_proxy import Handler


class FakeOllama(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append(("GET", self.path))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"version":"fake"}')

    def do_POST(self):
        self.server.calls.append(("POST", self.path))
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        self.wfile.write(b'{"done":false}\n{"done":true}\n')


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.backend = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        self.backend.calls = []
        handler = type("TestHandler", (Handler,), {"upstream": self.backend.server_address})
        self.proxy = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        for server in (self.backend, self.proxy):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def tearDown(self):
        for server in (self.proxy, self.backend):
            server.shutdown()
            server.server_close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(*self.proxy.server_address, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_list_and_stream(self):
        self.assertEqual(self.request("GET", "/api/version"), (200, b'{"version":"fake"}'))
        self.assertEqual(self.request("POST", "/api/chat", b"{}"),
                         (200, b'{"done":false}\n{"done":true}\n'))

    def test_generation_blocked_when_gpu_probe_fails(self):
        with patch("inference_proxy.require_cuda", side_effect=RuntimeError("GPU unavailable")):
            for path in ("/api/chat", "/api/generate", "/api/embed", "/api/embeddings"):
                status, body = self.request("POST", path, b"{}")
                self.assertEqual(status, 503)
                self.assertIn(b"required inference device unavailable", body)
            self.assertEqual(self.backend.calls, [])

    def test_management_denied(self):
        for method, path in (("POST", "/api/pull"), ("DELETE", "/api/delete"),
                             ("POST", "/api/create"), ("POST", "/api/push"),
                             ("POST", "/api/copy"), ("POST", "/api/blobs/sha256:x"),
                             ("GET", "/api/tags?x=1"), ("GET", "//api/version"),
                             ("GET", "http://example.com/api/version")):
            self.assertEqual(self.request(method, path)[0], 403, (method, path))
        self.assertEqual(self.backend.calls, [])

    def test_noncanonical_targets_denied(self):
        for method, path in (("GET", "///api/version"), ("POST", "//api/chat"),
                             ("GET", "/api/%76ersion"), ("GET", "/api/./version"),
                             ("GET", "/api/version/"), ("GET", "/api/version?"),
                             ("POST", "//api/pull")):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.request(method, path)[0], 403)
        self.assertEqual(self.backend.calls, [])

    def test_oversized_and_transfer_encoding_denied(self):
        self.assertEqual(self.request("POST", "/api/chat", headers={"Content-Length": str(65*1024*1024)})[0], 413)
        self.assertEqual(self.request("POST", "/api/chat", headers={"Transfer-Encoding": "chunked"})[0], 400)
        self.assertEqual(self.backend.calls, [])


if __name__ == "__main__":
    unittest.main()
