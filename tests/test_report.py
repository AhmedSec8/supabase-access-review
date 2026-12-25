from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from supabase_access_review.cli import main
from supabase_access_review.record import Cause, Finding, Result, Severity
from supabase_access_review.report import LANGUAGES, render

ROOT = Path(__file__).parent.parent
SAMPLE = ROOT / "docs" / "sample"
TEXTS = ROOT / "src" / "supabase_access_review" / "texts"


def sample(name: str) -> Result:
    return Result.model_validate_json((SAMPLE / name / "results.json").read_text("utf-8"))


def leaves(data: Any, at: str = "") -> dict[str, str]:
    if isinstance(data, dict):
        return {key: value for name, one in data.items() for key, value in leaves(one, f"{at}.{name}").items()}
    if isinstance(data, list):
        return {f"{at}.{index}": str(one) for index, one in enumerate(data)}
    return {at: str(data)}


def test_both_languages_say_the_same_things() -> None:
    en, ar = (leaves(yaml.safe_load((TEXTS / f"{language}.yaml").read_text("utf-8"))) for language in ("en", "ar"))
    assert en.keys() == ar.keys()
    for key, text in en.items():
        assert set(re.findall(r"\{\w+\}", text)) == set(re.findall(r"\{\w+\}", ar[key])), key


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_kind_of_finding_can_be_told(language: Any) -> None:
    result = sample("before")
    kinds = ("policy", "no_rls", "function", "api_only", "public_bucket", "unknown")
    base = result.findings[0]
    result.findings = [base.model_copy(update={"id": kind, "cause": Cause.model_validate({"kind": kind, "policies": ["one", "two"]})}) for kind in kinds]
    result.findings += [
        base.model_copy(update={"id": "little", "direction": "too_little", "cause": None}),
        base.model_copy(update={"id": "unlisted", "direction": "unlisted", "cause": None}),
        base.model_copy(update={"id": "low", "severity": Severity.LOW, "layers": ["database"]}),
        Finding(id="secret.site", direction="secret", severity=Severity.CRITICAL, kind="site", thing="site", evidence=["app.js"]),
    ]
    result.site = {"files": 3, "found": ["app.js"], "left_out": ["film.mp4"]}
    result.left_behind = ["the account x"]
    result.rules = None
    text = render(result, (language,))
    assert "{" not in re.sub(r"<style>.*?</style>|<script>.*?</script>|<pre.*?</pre>", "", text, flags=re.DOTALL)
    assert "film.mp4" in text


def test_names_from_the_project_cannot_become_markup() -> None:
    data = json.loads((SAMPLE / "before" / "results.json").read_text("utf-8"))
    for finding in data["findings"]:
        finding["evidence"] = ["<script>alert(1)</script>"]
        if "cause" in finding:
            finding["cause"]["policies"] = ['"><img src=x onerror=alert(1)>']
    data["target"] = "https://x/<b>"
    data["policy"]["title"] = {"en": "<i>App</i>"}
    text = render(Result.model_validate(data))
    assert "<script>alert" not in text
    assert "<img" not in text
    assert "<i>App" not in text
    assert text.count("<script") == 1


def test_the_report_asks_nobody_on_the_internet() -> None:
    text = (SAMPLE / "after" / "report.html").read_text("utf-8")
    assert "default-src 'none'" in text
    assert not re.search(r"""(?:src|href)=["']?https?:""", text)


def test_what_changed_since_the_last_review(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "again.html"
    assert main(["report", str(SAMPLE / "after" / "results.json"), "--before", str(SAMPLE / "before" / "results.json"), "--language", "en", "--output", str(out)]) == 0
    text = out.read_text("utf-8")
    assert "Repaired" in text
    assert "Still open" not in text
    assert str(out) in capsys.readouterr().out


@pytest.mark.parametrize(
    ("arguments", "told"),
    [
        (["review", "--policy", "none.yaml"], "Cannot read none.yaml"),
        (["review", "--policy", str(ROOT / "demo" / "access.yaml"), "--project", "."], "has no supabase/ directory"),
        (["report", str(ROOT / "demo" / "access.yaml")], "is not the results.json"),
        (["review", "--policy", str(ROOT / "demo" / "access.yaml"), "--site", "nowhere"], "is not a folder"),
    ],
)
def test_problems_are_told_in_a_sentence(arguments: list[str], told: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(arguments) == 2
    assert told in capsys.readouterr().err


def test_keys_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    arguments = ["review", "--policy", str(ROOT / "demo" / "access.yaml")]
    monkeypatch.setenv("SUPABASE_URL", "http://abc.supabase.co")
    assert main(arguments) == 2
    assert "The environment has no SUPABASE_PUBLISHABLE_KEY, SUPABASE_SECRET_KEY, SUPABASE_DB_URL" in capsys.readouterr().err
    for name in ("SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SECRET_KEY", "SUPABASE_DB_URL"):
        monkeypatch.setenv(name, "hidden-value")
    assert main(arguments) == 2
    told = capsys.readouterr().err
    assert "https://" in told
    assert "hidden-value" not in told
