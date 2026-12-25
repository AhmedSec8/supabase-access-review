"""What the review must not do to a database with other people's data, and what it must not take for a mistake."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from supabase_access_review.policy import Policy, load
from supabase_access_review.project import Project, ProjectError, local_keys
from supabase_access_review.record import Cause, Result
from supabase_access_review.report import Speaker
from supabase_access_review.review import Review
from supabase_access_review.stage import Stage

from .helpers import changed, named

pytestmark = pytest.mark.supabase
DEMO = Path(__file__).parent.parent / "demo"
OPEN = "grant all on {0} to authenticated"
MINE = "company_id in (select private.my_companies('{manager,staff}'))"
MANAGER = "company_id in (select private.my_companies('{manager}'))"
CALL = "language plpgsql security definer set search_path = '' as"


@pytest.fixture(scope="module")
def desk() -> Iterator[Project]:
    project = Project(local_keys(DEMO))
    yield project
    project.close()


@pytest.fixture(scope="module")
def policy() -> Policy:
    """Without assistants, which makes it faster. Tokens go on until they expire, because the tables here do not ask for sessions."""
    whole = load(DEMO / "access.yaml")[0].model_dump(by_alias=True, exclude_none=True)
    del whole["assistant"]
    whole["sessions"] = {"signed_out": "expires"}
    whole["tables"] = {name: whole["tables"][name] for name in ("public.companies", "public.members")}
    whole["functions"] = {}
    whole["files"] = {}
    whole["leave_out"] = {name: {"en": "Not here"} for name in ("public.invoices", "public.refunds", "public.activity", "public.decide_refund", "documents")}
    return Policy.model_validate(whole)


def plus(policy: Policy, part: str, **things: Any) -> Policy:
    whole = policy.model_dump(by_alias=True, exclude_none=True)
    whole[part] = {**whole[part], **things}
    return Policy.model_validate(whole)


def reviewed(desk: Project, policy: Policy) -> Result:
    result = Review(desk, policy, "0" * 64, strength=False).run()
    assert result.left_behind == []
    return result


def table(name: str, columns: str, *more: str) -> list[tuple[str, str]]:
    first = (f"create table public.{name} ({columns})", f"drop table public.{name} cascade")
    return [first, (OPEN.format(f"public.{name}"), "select 1"), *((one, "select 1") for one in (f"alter table public.{name} enable row level security", *more))]


def count(desk: Project, *tables: str) -> list[Any]:
    return [desk.db.execute(f"select count(*), md5(string_agg(t::text, '|' order by t::text)) from {name} t").fetchone() for name in tables]


# Other people's data -------------------------------------------------------------------------------------------------------------


def test_half_a_key_names_nothing(desk: Project, policy: Policy) -> None:
    listed = plus(
        policy,
        "tables",
        **{
            "public.orders": {"company": "company_id", "example": {"company_id": "{company}", "year": 2026, "number": "{mark}"}},
            "public.lines": {"example": {"order_year": "{public.orders}", "text": "x"}},
        },
    )
    with changed(
        desk,
        *table("orders", "year int, number text, company_id uuid, primary key (year, number)"),
        *table(
            "lines",
            "id bigint generated always as identity primary key, order_year int, text text",
            "insert into public.lines (order_year, text) values (2026, 'real'), (2026, 'too')",
        ),
    ):
        before = count(desk, "public.lines")
        with pytest.raises(ProjectError, match=r"public\.orders\.number"):
            reviewed(desk, listed)
        assert count(desk, "public.lines") == before
        # Also with a column that others have the same value in, a row that was there before is not touched.
        named_by_year = plus(listed, "tables", **{"public.lines": {"example": {"order_year": "{public.orders.year}", "text": "{mark}"}}})
        assert reviewed(desk, named_by_year).findings == []
        assert count(desk, "public.lines") == before


def test_a_function_that_hands_out_work_of_others(desk: Project, policy: Policy) -> None:
    body = "begin update public.jobs set worker = auth.uid() where id = (select min(id) from public.jobs where worker is null); end"
    listed = plus(plus(policy, "tables", **{"public.jobs": {"example": {"title": "{mark}", "worker": "{person}"}}}), "functions", **{"public.next_job": {"call": ["signed_in"]}})
    with changed(
        desk,
        *table(
            "jobs",
            "id bigint generated always as identity primary key, title text not null, worker uuid references auth.users on delete set null",
            "insert into public.jobs (title) values ('real'), ('real too')",
        ),
        (f"create function public.next_job() returns void {CALL} $$ {body} $$", "drop function public.next_job"),
        ("grant execute on function public.next_job to authenticated", "select 1"),
    ):
        before = count(desk, "public.jobs")
        result = reviewed(desk, listed)
        assert count(desk, "public.jobs") == before
        assert result.findings == []
        assert {cell.thing for cell in result.unclear} == {"public.next_job"}
        assert "blocked" in {cell.why for cell in result.unclear}


def test_an_account_that_only_looks_like_one_of_a_review(desk: Project, policy: Policy) -> None:
    anna = desk.add_person("review-20261225-anna@example.com", "local-demo-only", {}, {})
    try:
        reviewed(desk, policy)
        assert desk.db.execute("select count(*) from auth.users where id = %s", [anna]).fetchone() == (1,)
    finally:
        desk.remove_person(anna)


def test_stopped_in_the_middle_of_a_transaction(desk: Project, policy: Policy, monkeypatch: pytest.MonkeyPatch) -> None:
    before = count(desk, "auth.users", "public.companies", "public.members")

    held = []

    def stop(review: Review, *_: object) -> None:
        held.append(review.project.db.transaction(force_rollback=True))
        held[0].__enter__()
        review.project.db.execute("lock table public.members")
        raise KeyboardInterrupt

    monkeypatch.setattr(Review, "findings", stop)
    review = Review(desk, policy, "0" * 64)
    with pytest.raises(KeyboardInterrupt):
        review.run()
    assert review.stage.left_behind == []
    assert count(desk, "auth.users", "public.companies", "public.members") == before


def test_a_killed_review_of_an_app_whose_companies_are_not_in_the_file(desk: Project, policy: Policy) -> None:
    whole = policy.model_dump(by_alias=True, exclude_none=True)
    del whole["tables"]["public.companies"]
    whole["leave_out"]["public.companies"] = {"en": "Not here"}
    whole["setup"]["clean"] = "delete from public.companies where id = {company}"
    without = Policy.model_validate(whole)
    before = count(desk, "auth.users", "public.companies", "public.members")
    killed = Stage(desk, without, may_touch_rules=True)
    killed.prepare()
    assert killed.keeper is not None
    killed.keeper.close()
    assert reviewed(desk, without).findings == []
    assert count(desk, "auth.users", "public.companies", "public.members") == before


def test_what_hangs_on_a_row_of_the_review(desk: Project, policy: Policy) -> None:
    """Written by triggers into tables that are not in the file: by a key, by a key of a key, by one that may not be empty, and by none."""
    writes = """
    declare first bigint; second bigint; begin
        insert into public.folders (company_id) values (new.id) returning id into first;
        insert into public.folders (company_id, above) values (null, first) returning id into second;
        insert into public.folders (company_id, above) values (null, second);
        insert into public.labels (company_id) values (new.id);
        return new;
    end"""
    left_out = {name: {"en": "Not here"} for name in ("public.folders", "public.labels", "public.notes")}
    listed = plus(policy, "leave_out", **left_out)
    key = "id bigint generated always as identity primary key"
    folders = f"{key}, company_id uuid references public.companies on delete set null, above bigint references public.folders on delete cascade"
    with changed(
        desk,
        *table("folders", folders),
        *table("labels", "id bigint generated always as identity primary key, company_id uuid not null references public.companies on delete set null"),
        *table("notes", "id bigint generated always as identity primary key, text text"),
        (f"create function private.furnish() returns trigger {CALL} $$ {writes} $$", "drop function private.furnish cascade"),
        ("create trigger furnish after insert on public.companies for each row execute function private.furnish()", "select 1"),
    ):
        assert reviewed(desk, listed).findings == []
        assert desk.db.execute("select (select count(*) from public.folders), (select count(*) from public.labels)").fetchone() == (0, 0)
        desk.db.execute(
            f"create or replace function private.furnish() returns trigger {CALL} $$ begin insert into public.notes (text) values ('new: ' || new.name); return new; end $$"
        )
        result = Review(desk, listed, "0" * 64, strength=False).run()
        assert result.left_behind == ["2 rows in public.notes that the app itself has written"]


# What is no mistake ----------------------------------------------------------------------------------------------------------------


def test_removing_a_company_takes_its_people_along(desk: Project, policy: Policy) -> None:
    """The table with the people is not in the file. If they were not put back, everything after it would look closed."""
    whole = policy.model_dump(by_alias=True, exclude_none=True)
    del whole["tables"]["public.members"]
    whole["leave_out"]["public.members"] = {"en": "Not here"}
    whole["tables"]["public.companies"]["remove"] = ["manager"]
    whole["tables"]["public.lists"] = {"company": "company_id", "example": {"company_id": "{company}", "text": "{mark}"}, "read": ["manager", "staff"]}
    rule = "id in (select private.my_companies('{manager}'))"
    with changed(
        desk,
        (f'create policy "close" on public.companies for delete to authenticated using ({rule})', 'drop policy "close" on public.companies'),
        ("grant delete on public.companies to authenticated", "revoke delete on public.companies from authenticated"),
        *table("lists", "id uuid primary key default gen_random_uuid(), company_id uuid not null references public.companies on delete cascade, text text"),
        (f"create policy see on public.lists for select to authenticated using ({MINE})", "select 1"),
        ("create policy staff_remove on public.lists for delete to authenticated using (true)", "select 1"),
    ):
        result = reviewed(desk, Policy.model_validate(whole))
    one = named(result, "public.lists")
    assert {act.action for act in one.acts} == {"remove"}
    assert {act.who for act in one.acts} == {"role"}


def test_functions_that_are_right(desk: Project, policy: Policy) -> None:
    """One stops outsiders at a column that may not be empty, and one works in the company of whoever calls it."""
    first = "select company_id from public.members where person_id = auth.uid() and role = 'manager' order by company_id limit 1"
    listed = plus(
        plus(policy, "tables", **{"public.lists": {"company": "company_id", "example": {"company_id": "{company}", "text": "{mark}"}}}),
        "functions",
        **{"public.add_list": {"with": {"what": "{mark}"}, "call": ["manager"]}},
    )
    with changed(
        desk,
        *table("lists", "id uuid primary key default gen_random_uuid(), company_id uuid not null references public.companies on delete cascade, text text"),
        (
            f"create function public.add_list(what text) returns void {CALL} $$ begin insert into public.lists (company_id, text) values (({first}), what); end $$",
            "drop function public.add_list",
        ),
        ("grant execute on function public.add_list to authenticated", "select 1"),
    ):
        result = reviewed(desk, listed)
    assert result.findings == []
    assert result.unclear == []


def test_a_row_of_ones_own_without_saying_so(desk: Project, policy: Policy) -> None:
    """The database fills in whose row it is, so everybody adds one of their own."""
    own = "person_id = (select auth.uid())"
    diary = {"belongs_to": "staff", "example": {"person_id": "{person}", "text": "{mark}"}, "add_with": {"text": "{mark}"}, "read": ["self"], "add": ["self"]}
    with changed(
        desk,
        *table("diary", "id uuid primary key default gen_random_uuid(), person_id uuid not null default auth.uid() references auth.users on delete cascade, text text"),
        (f"create policy own on public.diary for select to authenticated using ({own})", "select 1"),
        (f"create policy write on public.diary for insert to authenticated with check ({own})", "select 1"),
    ):
        assert reviewed(desk, plus(policy, "tables", **{"public.diary": diary})).findings == []
        desk.db.execute("alter policy write on public.diary with check (true)")
        in_the_name_of_others = {**diary, "add_with": {"person_id": "{person}", "text": "{mark}"}}
        one = named(reviewed(desk, plus(policy, "tables", **{"public.diary": in_the_name_of_others})), "public.diary")
    assert {act.who for act in one.acts} == {"role", "colleague", "other", "newcomer", "former"}


# Tables that are a little different --------------------------------------------------------------------------------------------------


def test_numbers_and_times(desk: Project, policy: Policy) -> None:
    """A number that only the database gives, beside the key, and a time as a part of the key."""
    everything = {"read": ["manager"], "remove": ["manager"]}
    listed = plus(
        policy,
        "tables",
        **{
            "public.tickets": {"company": "company_id", "example": {"company_id": "{company}", "text": "{mark}"}, **everything},
            "public.events": {"company": "company_id", "example": {"company_id": "{company}", "at": "2026-12-25 10:11:12.123456+03", "text": "{mark}"}, **everything},
        },
    )
    with changed(
        desk,
        *table(
            "tickets",
            "id uuid primary key default gen_random_uuid(), number bigint generated always as identity, company_id uuid references public.companies on delete cascade, text text",
        ),
        *table("events", "company_id uuid references public.companies on delete cascade, at timestamptz, text text, primary key (company_id, at)"),
        *((f"create policy manage on public.{name} for all to authenticated using ({MANAGER})", "select 1") for name in ("tickets", "events")),
    ):
        result = reviewed(desk, listed)
    assert {(act.action, act.who) for finding in result.findings for act in finding.acts} == {("add", "role"), ("change", "role")}  # not in the file, and open


def test_every_rule_that_lets_somebody_in(desk: Project, policy: Policy) -> None:
    listed = plus(policy, "tables", **{"public.lists": {"company": "company_id", "example": {"company_id": "{company}", "text": "{mark}"}, "read": ["manager", "staff"]}})
    staff = MINE.replace("manager,staff", "staff")
    with changed(
        desk,
        *table("lists", "id uuid primary key default gen_random_uuid(), company_id uuid references public.companies on delete cascade, text text"),
        (f"create policy see on public.lists for select to authenticated using ({MINE})", "select 1"),
        (f"create policy managers_remove on public.lists for delete to authenticated using ({MANAGER})", "select 1"),
        (f"create policy staff_remove on public.lists for delete to authenticated using ({staff})", "select 1"),
    ):
        one = named(reviewed(desk, listed), "public.lists")
    assert one.cause == Cause(kind="policy", policies=["managers_remove", "staff_remove"])


def test_taking_something_to_another_company(desk: Project, policy: Policy) -> None:
    """The rule for changing asks where a row is, and not where it goes. Only somebody who works for both can use that."""
    lists = {"company": "company_id", "example": {"company_id": "{company}", "text": "{mark}"}, "read": ["manager", "staff"], "add": ["manager"], "change": {"text": ["manager"]}}
    with changed(
        desk,
        *table("lists", "id uuid primary key default gen_random_uuid(), company_id uuid references public.companies on delete cascade, text text"),
        ("revoke delete on public.lists from authenticated", "select 1"),
        (f"create policy see on public.lists for select to authenticated using ({MINE})", "select 1"),
        (f"create policy put on public.lists for insert to authenticated with check ({MANAGER})", "select 1"),
        (f"create policy edit on public.lists for update to authenticated using ({MANAGER}) with check (true)", "select 1"),
    ):
        one = named(reviewed(desk, plus(policy, "tables", **{"public.lists": lists})), "public.lists")
        assert "both" in {act.who for act in one.acts}
        assert {act.action for act in one.acts} == {"move"}
        assert one.before_launch
        assert one.cause == Cause(kind="policy", policies=["edit"])
        desk.db.execute(f"alter policy edit on public.lists with check ({MANAGER})")
        assert reviewed(desk, plus(policy, "tables", **{"public.lists": lists})).findings == []


def test_a_bucket_for_pictures(desk: Project, policy: Policy) -> None:
    pictures = {"path": "{company}/{mark}.png", "read": ["anyone"]}
    bucket = "insert into storage.buckets (id, name, public, allowed_mime_types) values ('pictures', 'pictures', true, '{image/*}')"
    allow = "select set_config('storage.allow_delete_query', '{}', false)"
    remove = f"{allow.format('true')}; delete from storage.buckets where id = 'pictures'; {allow.format('false')}"
    with changed(desk, (bucket, remove)):
        result = reviewed(desk, plus(policy, "files", pictures=pictures))
    assert result.findings == []
    assert result.unclear == []


def test_words_about_unusual_names(policy: Policy) -> None:
    english = Speaker("en", policy)
    finding = Result.model_validate_json((DEMO.parent / "docs/sample/before/results.json").read_text("utf-8")).findings[0]
    odd = finding.model_copy(update={"thing": "public.TaskComments", "cause": Cause(kind="no_rls")})
    assert english.sql(odd) == 'alter table public."TaskComments" enable row level security;'


def test_roles_that_are_given_by_changing_a_profile(desk: Project, policy: Policy) -> None:
    whole = policy.model_dump(by_alias=True, exclude_none=True)
    whole["setup"]["join"] = "update public.members set role = {role} where company_id = {company} and person_id = {person}"
    assert Stage(desk, Policy.model_validate(whole), may_touch_rules=True).gives_rights == {"public.members"}
