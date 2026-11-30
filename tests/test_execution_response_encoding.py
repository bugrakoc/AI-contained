# SPDX-License-Identifier: GPL-3.0-only
"""Pure ASGI regression for the machine response header/encoding boundary."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from execution_response_policy import filter_machine_response


class ResponseEncodingTest(unittest.TestCase):
    def send_response(self, path, headers, chunks):
        async def run():
            messages = []
            async def send(message):
                messages.append(message)
            scope = {"query_string": b"path=%2Fhome%2Fuser%2Fworkspace%2Ftest.bin"}
            filtered = filter_machine_response(scope, path, send)
            await filtered({"type": "http.response.start", "status": 200,
                            "headers": headers})
            for index, chunk in enumerate(chunks):
                await filtered({"type": "http.response.body", "body": chunk,
                                "more_body": index < len(chunks) - 1})
            return messages
        return asyncio.run(run())

    def test_unencoded_listing(self):
        body = json.dumps({"entries": [{"name": str(i), "type": "file"} for i in range(30)]}).encode()
        result = self.send_response("/files/list", [(b"content-type", b"application/json"),
                                                      (b"set-cookie", b"unsafe=1")], [body])
        self.assertEqual(result[0]["status"], 200)
        self.assertEqual(result[1]["body"], body)
        self.assertNotIn(b"set-cookie", dict(result[0]["headers"]))
        self.assertEqual(json.loads(result[1]["body"]), json.loads(body))

    def test_unencoded_binary_attachment(self):
        body = bytes(range(256)) * 4
        result = self.send_response("/files/view", [(b"content-type", b"text/html")],
                                    [body[:512], body[512:]])
        self.assertEqual(result[0]["status"], 200)
        headers = dict(result[0]["headers"])
        self.assertEqual(headers[b"content-type"], b"application/octet-stream")
        self.assertTrue(headers[b"content-disposition"].startswith(b"attachment;"))
        self.assertEqual(b"".join(m["body"] for m in result[1:]), body)

    def test_encoded_responses_rejected_not_mislabeled(self):
        for path in ("/files/list", "/files/view"):
            for encodings in ([b"zstd"], [b"gzip"], [b"br"], [b"identity", b"identity"], [b""]):
                with self.subTest(path=path, encodings=encodings):
                    result = self.send_response(path, [(b"content-type", b"application/json")] +
                                                [(b"content-encoding", e) for e in encodings],
                                                [b"compressed", b"remaining"])
                    self.assertEqual(result[0]["status"], 502)
                    self.assertEqual(len(result), 2)
                    self.assertIn("unsafe machine response", json.loads(result[1]["body"])["detail"])

    def test_identity_encoding(self):
        result = self.send_response("/files/list", [(b"content-type", b"application/json"),
                                                      (b"content-encoding", b"identity")], [b"{}"])
        self.assertEqual(result[0]["status"], 200)
        self.assertEqual(result[1]["body"], b"{}")


if __name__ == "__main__":
    unittest.main()
