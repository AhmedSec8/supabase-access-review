"""The comment on a pull request, from recorded reviews. No project is needed for that."""

from __future__ import annotations

from pathlib import Path

from supabase_access_review.cli import main
from supabase_access_review.comment import MARK, MOST, plain, written
from supabase_access_review.record import Cause, Result

SAMPLE = Path(__file__).parent.parent / "docs" / "sample"
BROKEN = Result.model_validate_json((SAMPLE / "before" / "results.json").read_text("utf-8"))
REPAIRED = Result.model_validate_json((SAMPLE / "after" / "results.json").read_text("utf-8"))


def part(text: str, heading: str) -> str:
    return text.split(f"#### {heading}")[1].split("####")[0]


def test_a_change_that_opens_something_names_it_and_its_rule() -> None:
    text = written(BROKEN, REPAIRED, ("en",))
    assert text.startswith(MARK + "\n### Who can reach what: Do not launch yet")
    opened = part(text, "Opened by this change (4)")
    assert "**Invoices: open to anybody who opens an account and others**" in opened
    assert "people of another company: see" in opened
    assert 'rule: "see the invoices of one\'s company"' in opened
    assert "row level security is off" in opened
    assert 'Staff of the same company: remove · rule: "managers remove documents"' in opened
    assert part(text, "Closed by this change (0)").strip() == "Nothing"


def test_the_repair_closes_it() -> None:
    text = written(REPAIRED, BROKEN, ("en",))
    assert "### Who can reach what: Nothing in the way" in text
    assert part(text, "Opened by this change (0)").strip() == "Nothing"
    assert "managers remove documents" in part(text, "Closed by this change (4)")


def test_a_change_that_touches_no_permission_shows_no_change() -> None:
    text = written(REPAIRED, REPAIRED, ("en",))
    assert part(text, "Opened by this change (0)").strip() == "Nothing"
    assert part(text, "Closed by this change (0)").strip() == "Nothing"
    assert part(text, "Not decided (0)").strip().startswith("Nothing\n")


def test_without_a_review_of_the_base_branch_it_says_so() -> None:
    text = written(BROKEN, None, ("en",))
    assert "No review of the base branch was found" in text
    assert "Open now (4)" in text
    assert "Closed by this change" not in text


def test_both_languages_the_second_folded_away() -> None:
    text = written(BROKEN, REPAIRED, ("en", "ar"))
    assert text.index("Opened by this change") < text.index("<details><summary>العربية</summary>") < text.index("ما فتحه هذا التعديل (4)")
    assert "القاعدة:" in text
    assert written(BROKEN, REPAIRED, ("ar",)).startswith(MARK + "\n### من يصل إلى ماذا")


def test_no_key_token_or_address_gets_into_it() -> None:
    token = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.c2lnbmF0dXJl"
    changed = BROKEN.model_copy(deep=True)
    assert changed.findings[0].cause is not None
    changed.findings[0].cause = Cause(kind="policy", policies=[f"see all {token}", "postgresql://postgres:secret@db.example.supabase.co:5432/postgres", "sb_secret_abc123"])
    text = written(changed, REPAIRED, ("en", "ar"))
    for secret in (token, "postgresql://", "secret@", "sb_secret_abc123", "supabase.co"):
        assert secret not in text
    assert "[removed]" in text


def test_nothing_is_taken_for_markdown_or_a_mention() -> None:
    assert plain("a|b `c` @team <b>x</b> &amp;") == "a\\|b 'c' @\u200bteam x &"


def test_a_long_list_is_cut() -> None:
    many = BROKEN.model_copy(deep=True)
    many.findings = [one.model_copy(update={"thing": f"public.t{number}", "id": str(number)}) for number in range(MOST + 5) for one in BROKEN.findings[:1]]
    text = written(many, REPAIRED, ("en",))
    assert f"Opened by this change ({MOST + 5})" in text
    assert "- … 5" in text


def test_the_command(tmp_path: Path) -> None:
    output = tmp_path / "comment.md"
    code = main(["comment", str(SAMPLE / "before" / "results.json"), "--before", str(SAMPLE / "after" / "results.json"), "--output", str(output), "--language", "en"])
    assert code == 0
    assert "Opened by this change (4)" in output.read_text("utf-8")
