"""Looks for a secret key of Supabase in the files that everybody gets who opens the app."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from .record import Finding, Severity

NEW = re.compile(rb"sb_secret_[A-Za-z0-9_-]{16,}")
TOKEN = re.compile(rb"eyJ[A-Za-z0-9_-]{8,}\.(eyJ[A-Za-z0-9_-]{8,})\.[A-Za-z0-9_-]{16,}")
LARGEST = 50_000_000


def secret_in(content: bytes) -> bool:
    """The new keys say what they are in their name. The old ones are tokens and say it in their middle part."""
    if NEW.search(content):
        return True
    for match in TOKEN.finditer(content):
        body = match[1]
        try:
            claims = json.loads(base64.urlsafe_b64decode(body + b"=" * (-len(body) % 4)))
        except ValueError:
            continue
        if isinstance(claims, dict) and claims.get("role") == "service_role":
            return True
    return False


def search(folder: Path) -> dict[str, Any]:
    if not folder.is_dir():
        raise FileNotFoundError(f"{folder} is not a folder. Name the one with the finished pages of the app, such as dist")
    files = [file for file in sorted(folder.rglob("*")) if file.is_file() and "node_modules" not in file.parts]
    found = [file.relative_to(folder).as_posix() for file in files if file.stat().st_size <= LARGEST and secret_in(file.read_bytes())]
    left_out = [file.relative_to(folder).as_posix() for file in files if file.stat().st_size > LARGEST]
    return {"files": len(files) - len(left_out), "found": found, "left_out": left_out}


def finding_of(told: dict[str, Any]) -> Finding | None:
    """Where the key is, and never the key."""
    if not told["found"]:
        return None
    return Finding(id="secret.site", direction="secret", severity=Severity.CRITICAL, kind="site", thing="site", evidence=told["found"][:8])
