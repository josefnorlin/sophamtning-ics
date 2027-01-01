#!/usr/bin/env python3
"""Uppdaterar den publika gisten Gmail prenumererar på."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

GIST_ID = "207c128abafab73d7b963914ac2ca963"
ICS_NAME = "sophamtning.ics"


def main() -> int:
    token = os.environ.get("GIST_TOKEN", "").strip()
    if not token:
        print("GIST_TOKEN saknas", file=sys.stderr)
        return 1
    content = Path(ICS_NAME).read_text(encoding="utf-8")
    body = json.dumps({"files": {ICS_NAME: {"content": content}}}).encode()
    req = urllib.request.Request(
        f"https://api.github.com/gists/{GIST_ID}",
        data=body,
        method="PATCH",
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "User-Agent": "sophamtning-ics",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            print("gist", resp.status)
    except urllib.error.HTTPError as exc:
        print("gist HTTP", exc.code, exc.read()[:300], file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
