"""The review of the invoice desk as it is, and with rules that were changed on purpose, on the throwaway database of this computer."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from supabase_access_review.cli import main
from supabase_access_review.draft import draft
from supabase_access_review.policy import Function, Policy, Sessions, Table, Words, load, read
from supabase_access_review.project import Project, ProjectError, local_keys
from supabase_access_review.record import Result, Severity
from supabase_access_review.report import render
from supabase_access_review.review import Review
from supabase_access_review.stage import Stage

from .helpers import changed, named

pytestmark = pytest.mark.supabase
DEMO = Path(__file__).parent.parent / "demo"
COUNTED = """select (select count(*) from auth.users), (select count(*) from public.companies), (select count(*) from public.invoices),
    (select count(*) from storage.objects), (select count(*) from public.activity), (select count(*) from auth.oauth_clients where deleted_at is null)"""


@pytest.fixture(scope="module")
def desk() -> Iterator[Project]:
    project = Project(local_keys(DEMO))
    yield project
    project.close()


@pytest.fixture(scope="module")
def policy() -> Policy:
    return load(DEMO / "access.yaml")[0]


def rules_of(desk: Project) -> str:
    return str(desk.db.execute("select * from pg_policies order by 1, 2, 3").fetchall()) + str(
        desk.db.execute("select oid::regclass::text, relrowsecurity, relacl::text from pg_class where relnamespace = 'public'::regnamespace order by 1").fetchall()
    )


def test_the_invoice_desk_as_it_is(desk: Project, policy: Policy) -> None:
    before, counted = rules_of(desk), desk.db.execute(COUNTED).fetchone()
    result = Review(desk, policy, "0" * 64).run()
    assert result.findings == []
    assert result.unclear == []
    assert result.verdict == "ready"
    assert len(result.cells) > 500
    assert result.rules
    assert [rule for rule in result.rules if not rule.noticed] == []
    assert [one.still_open for one in result.sessions] == [[], []]
    assert result.left_behind == []
    assert result.open == []
    assert desk.db.execute(COUNTED).fetchone() == counted
    assert rules_of(desk) == before


def test_what_was_changed_on_purpose_is_found_with_its_cause(desk: Project, policy: Policy) -> None:
    mine = "company_id in (select private.my_companies('{manager,staff}'))"
    manager = "company_id in (select private.my_companies('{manager}')) and (select private.assistant()) is null"
    invoices = """"see the invoices of one's company" on public.invoices"""
    activity = '"managers see what was done" on public.activity'
    documents = '"managers remove documents" on storage.objects'
    folder = "(storage.foldername(name))[1] in (select c::text from private.my_companies('{%s}') c)"
    with changed(
        desk,
        (f"alter policy {invoices} using (true)", f"alter policy {invoices} using ({mine})"),
        ("alter table public.refunds disable row level security", "alter table public.refunds enable row level security"),
        (f"alter policy {activity} using ({manager.partition(' and ')[0]})", f"alter policy {activity} using ({manager})"),
        (
            f"alter policy {documents} using (bucket_id = 'documents' and (select private.assistant()) is null and {folder % 'manager,staff'})",
            f"alter policy {documents} using (bucket_id = 'documents' and (select private.assistant()) is null and {folder % 'manager'})",
        ),
        ("revoke delete on public.members from authenticated", "grant delete on public.members to authenticated"),
        ("create view public.totals as select company_id, sum(amount_cents) from public.invoices group by 1", "drop view public.totals"),
        ("grant select on public.totals to anon, authenticated", "select 1"),
    ):
        result = Review(desk, policy, "0" * 64, strength=False).run()
    assert result.verdict == "hold"

    one = named(result, "public.invoices")
    assert one.cause is not None
    assert (one.direction, one.cause.kind, one.cause.policies) == ("too_much", "policy", ["see the invoices of one's company"])
    assert {act.who for act in one.acts} >= {"newcomer", "other", "former"}
    assert "stranger" not in {act.who for act in one.acts}

    one = named(result, "public.refunds")
    assert one.cause is not None
    assert one.cause.kind == "no_rls"
    assert one.severity in (Severity.CRITICAL, Severity.HIGH)

    one = named(result, "public.activity")
    assert [act.who for act in one.acts] == ["assistant"]

    one = named(result, "documents")
    assert [(act.action, act.who, act.roles) for act in one.acts] == [("remove", "role", ["staff"])]
    assert one.cause is not None
    assert one.cause.policies == ["managers remove documents"]

    one = named(result, "public.members")
    assert one.direction == "too_little"
    assert [(act.action, act.roles) for act in one.acts] == [("remove", ["manager"])]

    one = named(result, "public.totals")
    assert one.direction == "unlisted"
    assert {act.who for act in one.acts} == {"stranger", "newcomer"}
    assert result.left_behind == []


def test_a_public_bucket_goes_around_all_rules(desk: Project, policy: Policy) -> None:
    public = "update storage.buckets set public = %s where id = 'documents'"
    with changed(desk, (public % "true", public % "false")):
        result = Review(desk, policy, "0" * 64, strength=False).run()
    [one] = result.findings
    assert one.cause is not None
    assert (one.thing, one.cause.kind, one.severity) == ("documents", "public_bucket", Severity.CRITICAL)
    assert "stranger" in {act.who for act in one.acts}


def test_a_table_that_shows_one_column_and_not_its_key(desk: Project, policy: Policy) -> None:
    with changed(
        desk,
        ('create policy "names for all" on public.companies for select to anon using (true)', 'drop policy "names for all" on public.companies'),
        ("grant select (name) on public.companies to anon", "revoke select (name) on public.companies from anon"),
    ):
        result = Review(desk, policy, "0" * 64, strength=False).run()
    [one] = result.findings
    assert [(act.action, act.who) for act in one.acts] == [("read", "stranger")]
    assert one.layers == ["api", "database"]
    assert one.cause is not None
    assert one.cause.policies == ["names for all"]


def reviewed(desk: Project, policy: Policy) -> Result:
    return Review(desk, policy, "0" * 64, strength=False).run()


def with_table(policy: Policy, name: str, **changes: object) -> Policy:
    return policy.model_copy(update={"tables": {**policy.tables, name: policy.tables[name].model_copy(update=changes)}})


def test_somebody_who_can_let_themselves_in(desk: Project, policy: Policy) -> None:
    """A rule that only looks whether it is one's own row. In the name of somebody else it refuses, and in one's own it opens the company."""
    rule = 'create policy "join" on public.members for insert to authenticated with check (person_id = (select auth.uid()))'
    grant = "insert (company_id, person_id, name, role) on public.members"
    with changed(desk, (rule, 'drop policy "join" on public.members'), (f"grant {grant} to authenticated", f"revoke {grant} from authenticated")):
        result = reviewed(desk, policy)
        one = named(result, "public.members")
        assert {act.who for act in one.acts} >= {"newcomer", "other", "former", "role"}
        assert one.cause is not None
        assert one.cause.policies == ["join"]
        assert one.severity is Severity.CRITICAL
        assert one.gives_rights
        blind = reviewed(desk, with_table(policy, "public.members", add_with=None))
        assert blind.verdict == "unclear"
        assert {(cell.thing, cell.action, cell.why) for cell in blind.unclear} == {("public.members", "add", "not_given")}


def test_tables_that_nobody_has_written_down(desk: Project, policy: Policy) -> None:
    with changed(
        desk,
        ("create table public.empty (id bigint generated always as identity primary key, secret text)", "drop table public.empty"),
        ("grant all on public.empty to anon, authenticated", "select 1"),
        ("create table public.letters (id bigint generated always as identity primary key, text text)", "drop table public.letters"),
        ("alter table public.letters enable row level security", "select 1"),
        ("grant insert on public.letters to anon", "select 1"),
    ):
        result = reviewed(desk, policy)
    one = named(result, "public.empty")
    assert one.cause is not None
    assert (one.direction, one.cause.kind, one.severity) == ("unlisted", "no_rls", Severity.CRITICAL)
    assert [one.thing for one in result.not_judged] == ["public.letters"]


def test_views(desk: Project, policy: Policy) -> None:
    view = "create view public.totals as select company_id, sum(amount_cents) as total from public.invoices group by 1"
    totals = Table.model_validate({"row": {"company_id": "{company}"}, "read": ["manager", "staff"]})
    listed = policy.model_copy(update={"tables": {**policy.tables, "public.totals": totals}})
    with changed(desk, (view, "drop view public.totals"), ("grant select on public.totals to authenticated", "select 1")):
        one = named(reviewed(desk, listed), "public.totals")
        assert one.cause is not None
        assert one.cause.kind == "view"
        assert {act.who for act in one.acts} >= {"newcomer", "other"}
        left_out = reviewed(desk, policy.model_copy(update={"leave_out": {"public.totals": Words(en="Only sums")}}))
        assert left_out.verdict == "ready"
        assert [one.seen_by for one in left_out.open] == [["newcomer"]]
        assert "Today it can be read by" in render(left_out, ("en",))
        desk.db.execute("alter view public.totals set (security_invoker = on)")
        # It shows invoices, so an assistant may see it as well. That is for the file to say.
        good = listed.model_copy(update={"tables": {**listed.tables, "public.totals": totals.model_copy(update={"assistant": ["read"]})}})
        assert reviewed(desk, good).findings == []


def function(name: str, body: str) -> tuple[tuple[str, str], tuple[str, str]]:
    signature = name.partition("(")[0]
    return (f"create function public.{name} language plpgsql security definer set search_path = '' as $$ begin {body} end $$", f"drop function public.{signature}"), (
        f"grant execute on function public.{signature} to authenticated",
        "select 1",
    )


def test_functions(desk: Project, policy: Policy) -> None:
    """One that refuses and repeats what was asked, one that answers with yes, and one that makes a company with something that hangs on it."""
    more = {
        "public.rename": Function.model_validate({"with": {"new_name": "{mark}"}, "call": []}),
        "public.is_open": Function.model_validate({"call": ["signed_in"], "shows": True, "assistant": True}),
        "public.new_company": Function.model_validate({"with": {"company_name": "{mark}"}, "call": ["signed_in"], "assistant": True}),
    }
    # These functions do not ask whether the session is still open, and here that is not what it is about.
    until_they_expire = Sessions(signed_out="expires", disconnected="expires")
    more_policy = policy.model_copy(update={"functions": {**policy.functions, **more}, "sessions": until_they_expire})
    counted = desk.db.execute(COUNTED).fetchone()
    with changed(
        desk,
        *function("rename(new_name text) returns void", "raise exception 'you may not call it %', new_name using errcode = '42501';"),
        *function("is_open() returns boolean", "return true;"),
        ("create table public.drawers (id bigint generated always as identity primary key, company_id uuid not null references public.companies)", "drop table public.drawers"),
        *function(
            "new_company(company_name text) returns void",
            "with made as (insert into public.companies (name) values (company_name) returning id) insert into public.drawers (company_id) select id from made;",
        ),
    ):
        result = reviewed(desk, more_policy.model_copy(update={"leave_out": {"public.drawers": Words(en="Not open")}}))
        assert result.findings == []
        assert {(cell.thing, cell.why) for cell in result.unclear} == {("public.rename", "never_works")}
        assert desk.db.execute("select count(*) from public.drawers").fetchone() == (0,)
    assert desk.db.execute(COUNTED).fetchone() == counted


def test_a_key_that_can_be_changed(desk: Project, policy: Policy) -> None:
    with changed(desk, ("grant update (person_id) on public.members to authenticated", "revoke update (person_id) on public.members from authenticated")):
        one = named(reviewed(desk, policy), "public.members")
    assert [(act.action, act.columns, act.roles) for act in one.acts] == [("change", ["person_id"], ["manager"])]


@pytest.mark.parametrize(
    ("part", "name", "content", "told"),
    [
        ("tables", "public.invoices", {"change": {"nmae": ["manager"]}}, 'there is no column "nmae"'),
        ("functions", "public.decide", {"call": ["manager"]}, "functions.public.decide: there is no such function"),
        ("functions", "public.decide_refund", {"with": {"refnd": "x"}}, "It takes: refund, approve"),
        ("files", "docs", {"path": "{company}/x"}, "there is no such bucket. There is: documents"),
        ("tables", "public.invoice", {"row": {"id": "{company}"}}, "there is no such table"),
    ],
)
def test_names_that_are_not_there(desk: Project, policy: Policy, part: str, name: str, content: dict[str, object], told: str) -> None:
    whole = policy.model_dump(by_alias=True, exclude_none=True)
    whole[part][name] = {**(whole[part].get(name, {}) if part == "tables" else {}), **content}
    with pytest.raises(ProjectError) as problem:
        reviewed(desk, Policy.model_validate(whole))
    assert told in str(problem.value)


def test_what_a_killed_review_has_left_is_removed_by_the_next_one(desk: Project, policy: Policy) -> None:
    counted = desk.db.execute(COUNTED).fetchone()
    killed = Stage(desk, policy, may_touch_rules=True)
    killed.prepare()
    assert killed.keeper is not None
    killed.keeper.close()  # as the end of the program would have done
    assert desk.db.execute(COUNTED).fetchone() != counted
    assert reviewed(desk, policy).verdict == "ready"
    assert desk.db.execute(COUNTED).fetchone() == counted


@pytest.mark.parametrize("moment", ["_join", "_example", "_connect_assistants"])
def test_stopped_while_getting_ready(desk: Project, policy: Policy, monkeypatch: pytest.MonkeyPatch, moment: str) -> None:
    counted = desk.db.execute(COUNTED).fetchone()

    def stop(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(Stage, moment, stop)
    with pytest.raises(KeyboardInterrupt):
        reviewed(desk, policy)
    if moment != "_connect_assistants":  # a draft connects none
        with pytest.raises(KeyboardInterrupt):
            draft(desk, "Desk")
    assert desk.db.execute(COUNTED).fetchone() == counted


def test_only_one_review_at_a_time(desk: Project, policy: Policy) -> None:
    second = Project(desk.keys)
    try:
        second.db.execute("select pg_try_advisory_lock(hashtext('supabase-access-review'))")
        with pytest.raises(ProjectError, match="Another review"):
            reviewed(desk, policy)
    finally:
        second.close()


def test_without_touching_the_rules(desk: Project, policy: Policy) -> None:
    """As on a project elsewhere, where nobody has agreed to lock tables."""
    rule = '"managers see what was done" on public.activity'
    manager = "company_id in (select private.my_companies('{manager}'))"
    review = Review(desk, policy, "0" * 64, strength=False)
    review.stage.may_touch_rules = False
    with changed(desk, (f"alter policy {rule} using ({manager})", f"alter policy {rule} using ({manager} and (select private.assistant()) is null)")):
        one = named(review.run(), "public.activity")
    assert one.cause is not None
    assert (one.cause.kind, one.cause.policies) == ("candidates", ["managers see what was done"])


def test_a_token_that_goes_on_after_signing_out(desk: Project, policy: Policy) -> None:
    """Without the rule about sessions this is what Supabase does by itself."""
    open_now, always = "(select private.session_open())", "true"
    rule = '"only while the session is open" on public.invoices'
    with changed(desk, (f"alter policy {rule} using ({always})", f"alter policy {rule} using ({open_now})")):
        result = Review(desk, policy, "0" * 64, strength=False).run()
        assert {act.who for finding in result.findings for act in finding.acts} == {"signed_out", "disconnected"}
        assert result.verdict == "hold"
        relaxed = policy.model_copy(update={"sessions": policy.sessions.model_copy(update={"signed_out": "expires", "disconnected": "expires"})})
        result = Review(desk, relaxed, "0" * 64, strength=False).run()
    assert result.findings == []
    told = {one.what: one for one in result.sessions}
    assert told["signed_out"].still_open == ["public.invoices"]
    assert told["signed_out"].minutes == 60


def test_a_draft_says_what_works_today(desk: Project, tmp_path: Path) -> None:
    text = draft(desk, "Desk")
    made = read(text)
    assert set(made.roles) == {"manager", "staff"}
    assert set(made.tables) == {f"public.{name}" for name in ("companies", "members", "invoices", "refunds", "activity")}
    assert made.tables["public.activity"].read == ["manager"]
    assert made.tables["public.invoices"].change == {"note": ["manager", "staff"]}
    assert made.sessions.signed_out == "ends"
    result = Review(desk, made, "0" * 64, strength=False).run()
    assert result.findings == []
    assert result.unclear == []


@pytest.mark.parametrize(
    ("change", "told"),
    [
        ({"door": "/functions/v1/nowhere"}, r"nothing answers at /functions/v1/nowhere"),
        ({"tools": {"make_coffee": {"call": ["manager"]}}}, r"make_coffee: there is no such tool\. There is: "),
    ],
)
def test_a_wrong_door_does_not_look_like_a_refusal(desk: Project, policy: Policy, change: dict[str, object], told: str) -> None:
    whole = policy.model_dump(by_alias=True, exclude_none=True)
    whole["assistant"] |= change
    with pytest.raises(ProjectError, match=told):
        Review(desk, Policy.model_validate(whole), "0" * 64, strength=False).run()


def test_nothing_is_left_after_a_problem(desk: Project, policy: Policy) -> None:
    counted = desk.db.execute(COUNTED).fetchone()
    broken = policy.tables["public.invoices"].model_copy(update={"example": {"company_id": "{company}", "number": -5, "customer": "x", "amount_cents": 1}})
    with pytest.raises(ProjectError, match=r"public\.invoices"):
        Review(desk, policy.model_copy(update={"tables": {**policy.tables, "public.invoices": broken}}), "0" * 64).run()
    assert desk.db.execute(COUNTED).fetchone() == counted


def test_the_command(tmp_path: Path, desk: Project, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "report"
    common = ["review", "--project", str(DEMO), "--policy", str(DEMO / "access.yaml"), "--output", str(out), "--no-strength"]
    assert main(common) == 0
    assert "Nothing in the way" in capsys.readouterr().out
    text = (out / "results.json").read_text("utf-8")
    assert "eyJ" not in text
    assert desk.keys.secret not in text
    first = Result.model_validate(json.loads(text))
    assert first.local
    (out / "results.json").rename(tmp_path / "first.json")

    page = tmp_path / "dist"
    page.mkdir()
    (page / "app.js").write_text(f"const key = '{desk.keys.secret}'")
    assert main([*common, "--site", str(page), "--language", "ar", "--before", str(tmp_path / "first.json")]) == 1
    report = (out / "report.html").read_text("utf-8")
    assert desk.keys.secret not in report
    assert "app.js" in report
    assert '<main lang="en"' not in report
