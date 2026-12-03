#!/usr/bin/env python3
"""Tiny Home Assistant REST helper (stdlib only). Reads the token from ../.ha-token.

Usage: ha-api.py METHOD PATH [JSON_BODY]
  e.g. ha-api.py GET /api/config
       ha-api.py POST /api/config/config_entries/flow '{"handler": "wyoming"}'
Env: HA_URL (default http://127.0.0.1:8123)
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

TOKEN_FILE = Path(__file__).resolve().parent.parent / ".ha-token"


def call(method, path, body=None):
    url = os.environ.get("HA_URL", "http://127.0.0.1:8123") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + TOKEN_FILE.read_text().strip())
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as err:
        raw = err.read()
        print(f"HTTP {err.code}", file=sys.stderr)
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode(errors="replace")


if __name__ == "__main__":
    method, path = sys.argv[1].upper(), sys.argv[2]
    body = json.loads(sys.argv[3]) if len(sys.argv) > 3 else None
    print(json.dumps(call(method, path, body), indent=2, ensure_ascii=False))
