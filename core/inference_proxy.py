# SPDX-License-Identifier: GPL-3.0-only
"""Local Ollama API allowlist. Not a sandbox for trusted Core processes."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
from gpu_policy import require_cuda

GET = frozenset(("/", "/api/version", "/api/tags", "/api/ps"))
POST = frozenset(("/api/show", "/api/chat", "/api/generate", "/api/embed", "/api/embeddings"))
MAX_BODY = 64 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.0 close-delimited responses preserve streaming without forwarding
    # the upstream chunk framing. Never forward user-controlled host/auth headers.
    protocol_version = "HTTP/1.0"
    upstream = ("127.0.0.1", 11434)

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, fmt, *args):
        # No request URLs or payloads in logs.
        pass

    def do_GET(self):
        self.forward()

    def do_POST(self):
        self.forward()

    def do_DELETE(self):
        self.send_error(403)

    def do_PUT(self):
        self.send_error(403)

    def do_PATCH(self):
        self.send_error(403)

    def forward(self):
        client = os.environ.get("INFERENCE_CLIENT")
        if client and self.client_address[0] not in (client, "127.0.0.1"):
            self.send_error(403)
            return
        allowed = GET if self.command == "GET" else POST
        # BaseHTTPRequestHandler normalizes leading // before dispatch.
        # Compare the original request target too, never authorize an alias.
        parts = self.requestline.split()
        if len(parts) != 3 or parts[1] != self.path or self.path not in allowed:
            self.send_error(403)
            return
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
            self.send_error(400)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if size < 0 or size > MAX_BODY or (self.command == "GET" and size):
            self.send_error(413)
            return
        conn = None
        response_started = False
        try:
            body = self.rfile.read(size) if size else None
            if size and len(body) != size:
                self.send_error(400)
                return
            # No model-loading request is forwarded if CUDA access is lost.
            if self.path in {"/api/chat", "/api/generate", "/api/embed", "/api/embeddings"}:
                try:
                    require_cuda()
                except RuntimeError:
                    message = b'{"error":"AI-contained: required inference device unavailable; check GPU permissions"}'
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(message)))
                    self.end_headers()
                    self.wfile.write(message)
                    return
            conn = http.client.HTTPConnection(*self.upstream, timeout=600)
            conn.request(self.command, self.path, body=body,
                         headers={"Content-Type": "application/json", "Accept": "application/json"})
            upstream = conn.getresponse()
            self.send_response(upstream.status)
            self.send_header("Content-Type", upstream.getheader("Content-Type", "application/json"))
            self.send_header("Connection", "close")
            self.end_headers()
            response_started = True
            while chunk := upstream.read1(65536):
                self.wfile.write(chunk)
                self.wfile.flush()
        except (OSError, http.client.HTTPException):
            if not response_started:
                try:
                    self.send_error(502)
                except OSError:
                    pass
        finally:
            if conn is not None:
                conn.close()
            self.close_connection = True


if __name__ == "__main__":
    # A local health listener and a single private interface listener.
    bind = os.environ.get("INFERENCE_BIND", "127.0.0.1")
    with ThreadingHTTPServer(("127.0.0.1", 11435), Handler) as local:
        if bind == "127.0.0.1":
            local.serve_forever()
        else:
            with ThreadingHTTPServer((bind, 11435), Handler) as remote:
                threading.Thread(target=local.serve_forever, daemon=True).start()
                remote.serve_forever()
