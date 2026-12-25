"""What counts as an answer, without a Supabase."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from supabase_access_review import demo
from supabase_access_review.attempts import is_constraint, is_in
from supabase_access_review.draft import beginning, draft
from supabase_access_review.policy import PolicyError, load
from supabase_access_review.project import Keys, Project, ProjectError, why_not_connected
from supabase_access_review.record import Act, Cell, Finding, Layer, Open, Result, Severity, Verdict
from supabase_access_review.report import compared
from supabase_access_review.review import finding_of_open, judge

ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize(
    ("expected", "api", "database", "makes_sense", "verdict", "why"),
    [
        (False, "refused", "nothing", True, Verdict.OK, ""),
        (False, "refused", "refused", False, Verdict.UNCLEAR, "never_works"),
        (False, "done", "refused", True, Verdict.TOO_MUCH, ""),
        (False, "nothing", "done", True, Verdict.TOO_MUCH, ""),
        (False, "blocked", "done", True, Verdict.TOO_MUCH, ""),
        (False, "blocked", "refused", True, Verdict.UNCLEAR, "blocked"),  # the API never answered, so nobody knows
        (False, "refused", "blocked", True, Verdict.UNCLEAR, "blocked"),
        (True, "done", "done", True, Verdict.OK, ""),
        (True, "refused", "done", True, Verdict.TOO_LITTLE, ""),
        (True, "refused", "refused", True, Verdict.TOO_LITTLE, ""),
        (True, "refused", "refused", False, Verdict.UNCLEAR, "never_works"),  # not even the owner can do it like this
        (True, "blocked", "done", True, Verdict.UNCLEAR, "blocked"),
    ],
)
def test_two_answers_make_one_verdict(expected: bool, api: str, database: str, makes_sense: bool, verdict: Verdict, why: str) -> None:
    cell = Cell(kind="table", thing="public.t", action="change", caller="staff", caller_kind="role", expected=expected)
    cell.api, cell.database = Layer(result=api, told=""), Layer(result=database, told="")
    judge(cell, makes_sense)
    assert (cell.verdict, cell.why) == (verdict, why)


def test_the_same_value_proves_nothing() -> None:
    cell = Cell(kind="table", thing="public.t", action="change", caller="staff", caller_kind="role", expected=False)
    cell.api, cell.database = Layer(result="done", told="", same=True), Layer(result="done", told="", same=True)
    judge(cell, True)
    assert (cell.verdict, cell.why) == (Verdict.UNCLEAR, "same_value")
    cell.database = Layer(result="done", told="")
    judge(cell, True)
    assert cell.verdict is Verdict.TOO_MUCH


@pytest.mark.parametrize(
    ("body", "through"),
    [
        ({"code": "23514", "message": 'new row for relation "t" violates check constraint "t_status_check"'}, True),
        ({"code": "23505", "message": 'duplicate key value violates unique constraint "t_pkey"'}, True),
        ({"code": "23502", "message": 'null value in column "name" of relation "t" violates not-null constraint'}, True),
        ({"code": "23505", "message": 'duplicate key value violates unique constraint "log_pkey"'}, False),  # a trigger writes elsewhere
        ({"code": "23502", "message": 'null value in column "a" of relation "log" violates not-null constraint'}, False),
        ({"code": "23514", "message": "last_manager"}, False),  # raised by a trigger, which may be the check of permissions itself
        ({"code": "42501", "message": 'new row violates row-level security policy for table "t"'}, False),
        ({"code": "23503", "message": 'update or delete on table "t" violates foreign key constraint "items_t_fkey" on table "items"'}, True),
        ({"code": "23503", "message": 'insert or update on table "log" violates foreign key constraint "log_t_fkey"'}, False),
        ([], False),
    ],
)
def test_a_constraint_means_that_the_rules_had_let_it_through(body: Any, through: bool) -> None:
    assert is_constraint(httpx.Response(400, json=body), "public.t", frozenset({"t_status_check", "t_pkey"})) is through
    assert is_constraint(httpx.Response(400, json=body), "public.t", frozenset({"t_status_check", "t_pkey"}), removing=True) is through


def test_removing_what_others_hang_on() -> None:
    """The row had got as far as that something else would have gone with it, and there it was held."""
    body = {"code": "23503", "message": 'update or delete on table "items" violates foreign key constraint "lines_items_fkey" on table "lines"'}
    assert is_constraint(httpx.Response(409, json=body), "public.t", frozenset(), removing=True)
    assert not is_constraint(httpx.Response(409, json=body), "public.t", frozenset())


def test_a_short_number_is_only_found_as_a_whole() -> None:
    assert is_in("5", '[{"id":5}]')
    assert not is_in("5", '[{"id":1500}]')
    assert is_in("review-0a1b2c3d-one", "Invoices:\\nreview-0a1b2c3d-one-2")


def test_what_nobody_has_written_down() -> None:
    empty = Open(kind="table", thing="public.new", readable=["newcomer"], unprotected=True)
    finding = finding_of_open(empty)
    assert finding is not None
    assert finding.severity is Severity.CRITICAL
    assert finding_of_open(empty.model_copy(update={"reason": {"en": "on purpose"}})) is None
    assert finding_of_open(Open(kind="function", thing="public.f", readable=["newcomer"])) is None

    result = Result.model_validate_json((ROOT / "docs/sample/after/results.json").read_text("utf-8"))

    def verdict() -> str:
        return result.verdict

    assert verdict() == "ready"
    result.open = [Open(kind="function", thing="public.f", readable=["newcomer"])]
    assert verdict() == "unclear"
    assert [one.thing for one in result.not_judged] == ["public.f"]
    result.open[0].reason = {"en": "Everybody may"}
    assert verdict() == "ready"


def test_repaired_only_if_it_was_tried_again() -> None:
    before = Result.model_validate_json((ROOT / "docs/sample/before/results.json").read_text("utf-8"))
    now = Result.model_validate_json((ROOT / "docs/sample/after/results.json").read_text("utf-8"))
    told = compared(now, before)
    assert len(told["fixed"]) == len(before.findings)
    assert told["untried"] == []
    for cell in now.cells:
        if cell.thing == "public.invoices":
            cell.verdict = Verdict.UNCLEAR
    now.cells = [cell for cell in now.cells if cell.thing != "documents"]
    before.findings.append(Finding(id="secret.site", direction="secret", severity=Severity.CRITICAL, kind="site", thing="site", acts=[Act(action="read", who="stranger")]))
    assert {one.thing for one in compared(now, before)["untried"]} == {"public.invoices", "documents", "site"}


@pytest.mark.parametrize(
    "address", ["postgres:se:cret@db.example.com/postgres", "postgresql://postgres:se@cret@db.example.com:5432/postgres", "postgresql://postgres:se%cret@localhost:1/x", "nonsense"]
)
def test_the_password_of_the_database_is_never_repeated(address: str) -> None:
    try:
        psycopg.connect(address, connect_timeout=2).close()
        pytest.fail("this address should not work")
    except psycopg.Error as problem:
        told = why_not_connected(address, problem)
    assert "cret" not in told
    assert "database" in told


def test_a_project_elsewhere_needs_a_permission(tmp_path: Path) -> None:
    class Elsewhere(Project):
        def __init__(self) -> None:
            self.keys = Keys("https://abc.supabase.co", "a", "b", "postgresql://db.abc.supabase.co/postgres")

    with pytest.raises(ProjectError, match="authorization"):
        draft(Elsewhere(), "App")
    given = beginning("authorization: {en: Allowed by the owner}", "start.yaml")
    assert given.authorization is not None
    assert given.policy is None
    with pytest.raises(PolicyError, match="write at least"):
        beginning("title: {en: App}", "start.yaml")
    whole = beginning((ROOT / "demo/access.yaml").read_text("utf-8"), "access.yaml")
    assert whole.policy is not None
    assert whole.policy.setup == load(ROOT / "demo/access.yaml")[0].setup


def test_the_demo_does_not_touch_other_folders(tmp_path: Path) -> None:
    (tmp_path / "access.yaml").write_text("mine")
    with pytest.raises(ProjectError, match="something else"):
        demo.prepare(tmp_path)
    with pytest.raises(ProjectError, match="no invoice desk"):
        demo.run(tmp_path, 3000, stop=True, show=False, say=print)
    assert (tmp_path / "access.yaml").read_text() == "mine"
    new = tmp_path / "desk"
    demo.prepare(new)
    demo.prepare(new)  # a second time it is the invoice desk already
    assert (new / "web" / "index.html").is_file()
