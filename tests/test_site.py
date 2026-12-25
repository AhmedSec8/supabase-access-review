from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from supabase_access_review.site import finding_of, search, secret_in


def token(role: str) -> str:
    head, body = (base64.urlsafe_b64encode(json.dumps(part).encode()).rstrip(b"=").decode() for part in ({"alg": "HS256", "typ": "JWT"}, {"iss": "supabase", "role": role}))
    return f"{head}.{body}.{'x' * 43}"


def test_which_keys_are_secret() -> None:
    assert secret_in(f'const k="{token("service_role")}"'.encode())
    assert secret_in(b"key: sb_" + b"secret_" + b"N7UND0UgjKTVK_Uodkm0Hg_xSvEMPvz")
    assert not secret_in(f'const k="{token("anon")}"'.encode())
    assert not secret_in(b"sb_publishable_ACJWlzQHlZjBrEguHvfOxg_3BJgxAaH")
    assert not secret_in(b"the name begins with sb_secret_ and then the key")
    assert not secret_in(b"eyJhbGciOiJI.eyJ" + b"\x80" * 20 + b".xxxxxxxxxxxxxxxxxxxx")


def test_the_finding_names_the_file_and_never_the_key(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-1.js").write_text(f'x("{token("anon")}","{token("service_role")}")')
    (tmp_path / "index.html").write_text("<p>hello")
    told = search(tmp_path)
    assert told == {"files": 2, "found": ["assets/index-1.js"], "left_out": []}
    finding = finding_of(told)
    assert finding is not None
    assert finding.before_launch
    assert "eyJ" not in finding.model_dump_json()


def test_nothing_found(tmp_path: Path) -> None:
    assert finding_of(search(tmp_path)) is None
    with pytest.raises(FileNotFoundError, match="is not a folder"):
        search(tmp_path / "dist")
