# SPDX-License-Identifier: GPL-3.0-only
import json
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for url, key in (
    ("http://127.0.0.1:11434/api/version", "version"),
    ("http://127.0.0.1:11435/api/version", "version"),
    ("http://127.0.0.1:8080/health", "status"),
):
    with opener.open(url, timeout=2) as response:
        if not json.load(response).get(key):
            raise SystemExit(1)
