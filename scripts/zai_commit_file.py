#!/usr/bin/env python3
"""Commit one or more working-tree files to the default branch through the
GitHub Contents API (no git state, safe next to the live-clock auto-commits).

usage: zai_commit_file.py "<message>" <path> [<path> ...]
env:  GITHUB_TOKEN (Actions) — or falls back to the local token file.
Each file is its own commit (Contents API is per-file); a 409/422 sha conflict
(master moved meanwhile) is retried with a fresh sha.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

OWNER, REPO, BRANCH = "Gamadril34rus", "astra_bot", "master"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"


def _token() -> str:
    tok = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if tok:
        return tok
    try:
        return Path("/home/z/my-project/upload/токен.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


TOKEN = _token()


def _call(method: str, url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "astra-zai-commit")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
        except Exception:
            body = {"message": "unreadable error body"}
        return e.code, body


def commit_file(path: str, message: str) -> bool:
    local = Path(path)
    if not local.exists():
        print(f"skip {path}: not found")
        return True
    content = base64.b64encode(local.read_bytes()).decode()
    for attempt in range(1, 5):
        status, cur = _call("GET", f"{API}/contents/{path}?ref={BRANCH}")
        sha = cur.get("sha") if status == 200 else None
        payload = {"message": message, "content": content, "branch": BRANCH}
        if sha:
            payload["sha"] = sha
        status, res = _call("PUT", f"{API}/contents/{path}", payload)
        if status in (200, 201):
            print(f"committed {path} -> {res.get('commit', {}).get('sha', '')[:8]}")
            return True
        if status in (409, 422) and attempt < 4:
            print(f"conflict on {path} ({status}: {res.get('message')}) — retry {attempt}")
            time.sleep(3)
            continue
        print(f"FAILED {path}: HTTP {status} {res.get('message')}")
        return False
    return False


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    if not TOKEN:
        print("no token: set GITHUB_TOKEN")
        return 2
    message, paths = sys.argv[1], sys.argv[2:]
    ok = all([commit_file(p, message) for p in paths])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
