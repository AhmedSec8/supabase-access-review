"""
Apps are made in many ways. A first table of permissions has to come out of each of them without help, and a review with it has to
get through to the end: nothing left out, nothing undecided, every rule noticed when it is taken away, and nothing left behind.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from supabase_access_review.draft import beginning, draft
from supabase_access_review.policy import Policy, Words, read
from supabase_access_review.project import Caller, Keys, Project, ProjectError, local_keys
from supabase_access_review.record import Severity
from supabase_access_review.report import render
from supabase_access_review.review import Review
from supabase_access_review.stage import Stage

pytestmark = pytest.mark.habits
HABITS = Path(__file__).parent / "habits"

EMPTY = """
drop schema if exists private cascade;
drop schema api cascade;
create schema api;
drop schema public cascade;
create schema public;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant all on functions to anon, authenticated, service_role;
alter default privileges in schema public grant all on sequences to anon, authenticated, service_role;
create or replace function hooks.token(event jsonb) returns jsonb language sql stable as $$ select event $$;
select set_config('storage.allow_delete_query', 'true', false);
delete from storage.buckets;
delete from auth.users;
"""

APPS: dict[str, dict[str, Any]] = {
    "lovable": {  # no keys to the accounts, a profile that a trigger makes out of the name, a table of roles
        "roles": ["admin", "moderator", "user"],
        "public.orders": {"read": ["admin", "self"], "add": ["self"], "change": ["admin"], "remove": []},
        "public.order_items": {"read": ["self"], "add": ["self"]},
        "public.contact_messages": {"read": ["admin"], "add": ["anyone"]},
    },
    "camel": {  # names in mixed case, roles in capitals, text ids, a time without a default
        "roles": ["OWNER", "ADMIN", "MEMBER"],
        "public.Project": {"read": ["OWNER", "ADMIN", "MEMBER"], "remove": ["OWNER", "ADMIN"]},
    },
    "tenant": {  # the company and the role stand in the profile
        "roles": ["boss", "employee"],
        "public.shifts": {"read": ["boss", "self"], "add": ["boss"]},
        "public.holidays": {"read": ["boss", "employee"], "change": ["boss"]},
    },
    "signup": {  # everybody who signs up gets a company of their own
        "roles": ["owner", "member"],
        "public.workspaces": {"read": ["owner", "member"], "change": ["owner"], "remove": []},
        "public.boards": {"change": ["owner", "member"]},
    },
    "token": {  # the role is written into the token by hand
        "roles": ["admin", "editor", "user"],
        "public.articles": {"read": ["admin", "editor"], "add": ["admin", "editor"], "remove": ["admin"]},
        "public.comments": {"read": ["signed_in"], "add": ["signed_in"], "remove": ["admin", "self"]},  # also on an article that nobody may see yet
    },
    "flag": {  # is_admin with yes or no, columns of all kinds, names with spaces and in Arabic, partitions, a table without a key
        "roles": ["admin", "user"],
        "public.countries": {"read": ["anyone"], "add": []},
        "public.bookings": {"read": ["self"], "remove": ["self"]},
        "public.order-items": {"read": ["admin", "self"]},
        "public.events": {"read": ["admin"], "add": ["self"]},
        "public.profiles": {"read": ["admin", "self"], "change": ["self"]},  # also is_admin, which is what a person has to see and correct
    },
    "chat": {  # no roles at all, and a trigger that refuses
        "roles": ["user"],
        "public.messages": {"read": ["self"], "add": ["self"], "remove": []},
    },
    "hook": {  # a hook writes the role into the token, out of a table that is closed
        "roles": ["admin", "moderator", "user"],
        "public.channels": {"read": ["signed_in"], "remove": ["admin"]},
        "public.messages": {"add": ["self"], "remove": ["admin", "moderator", "self"]},
    },
    "secret": {  # roles in a schema that the API does not offer, one with a space, and named nowhere but in the rules
        "roles": ["Super_Admin", "Writer", "Reader"],
        "public.pages": {"read": ["anyone"], "add": ["Super_Admin"]},
        "public.revisions": {"read": ["Super_Admin", "Writer"], "remove": []},
    },
    "shop": {  # only staff has a role, there is a table with another kind of kind, and guests order as well
        "roles": ["admin", "support", "user"],
        "public.orders": {"read": ["admin", "support", "self"], "add": ["self"], "change": ["admin", "support"], "remove": []},
        "public.products": {"read": ["anyone"], "add": ["admin"]},
    },
    "market": {  # no roles, keys to another column of the profile, a trigger that silently keeps a value, something between two people
        "roles": ["user"],
        "public.profiles": {"read": ["anyone"], "change": {"display_name": ["self"], "bio": ["self"]}},
        "public.listings": {"read": ["anyone"], "add": ["self"], "remove": []},
        "public.offers": {"remove": ["self"]},
    },
    "courses": {  # a trigger keeps everybody from changing roles, and another one counts the seats that are taken
        "roles": ["admin", "teacher", "student"],
        "public.courses": {"add": ["admin", "teacher"], "remove": ["admin"]},
        "public.enrolments": {"read": ["admin", "teacher", "self"], "add": ["signed_in"]},  # also in a course that is not published
        "public.time_slots": {"read": ["anyone"], "add": ["admin"]},
    },
    "clinic": {  # companies below companies, people with a role in each, a key of two columns, rights for single columns
        "roles": ["manager", "doctor", "reception"],
        "public.patients": {"add": ["manager", "reception"], "change": {"full_name": ["manager", "doctor"], "notes": ["manager", "doctor"]}, "remove": []},
        "public.branch_staff": {"add": ["manager"]},
        "public.clinics": {"read": ["manager", "doctor", "reception"], "add": []},
    },
    "crm": {  # triggers fill in who and which company, and refuse whoever is not signed in
        "roles": ["owner", "admin", "member"],
        "public.contacts": {"read": ["owner", "admin", "member"], "remove": ["owner", "admin"]},
        "public.organizations": {"change": ["owner", "admin"]},
    },
    "ledger": {  # another schema than public, writing only through functions, and removing only marks a row
        "roles": ["head", "child"],
        "api.accounts": {"read": ["head", "child"], "remove": ["head"]},
        "api.entries": {"read": ["head", "child"], "add": []},
    },
    "coupons": {  # a trigger writes everything in capitals
        "roles": ["admin", "user"],
        "public.coupons": {"read": ["admin"], "add": ["admin"]},
    },
    "diary": {  # the first role can read nothing that belongs to it alone
        "roles": ["admin", "user"],
        "public.diary": {"read": ["self"]},
    },
    "ids": {  # small numbers as keys, and one of them stands in another column as well
        "roles": ["owner", "member"],
        "public.reminders": {"read": ["owner", "member"], "add": ["owner", "member"]},
    },
    "leads": {  # whoever signs up gets what belongs to nobody
        "roles": ["user"],
        "public.profiles": {"read": ["self"]},
    },
    "seats": {  # whoever signs up gets the next invitation, and it would go with the account
        "roles": ["user"],
        "public.notes": {"read": ["self"]},
    },
    "names": {  # brackets, spaces and digits
        "roles": ["user"],
        "public.Products (old)": {"read": []},
        "public.Order Items": {"read": ["self"]},
        "public.2fa_codes": {"read": ["self"]},
    },
    "numbers": {  # a number that nobody else may have, and either a person or a guest
        "roles": ["owner", "member"],
        "public.invoices": {"add": ["owner", "member"]},
        "public.carts": {"read": ["self"]},
    },
    "rbac": {  # the roles stand in a table of their own
        "roles": ["owner", "editor", "viewer"],
        "public.projects": {"read": ["owner", "editor", "viewer"], "add": ["owner", "editor"]},
    },
    "rolekey": {  # the role is part of the key, and everybody can change their own: a person has to see that in the draft
        "roles": ["admin", "user"],
        "public.user_roles": {"change": {"role": ["self"]}},
    },
    "circle": {  # teams point to people and people to teams, and a name from the sign-up is needed
        "roles": ["coach", "captain", "player"],
        "public.teams": {"read": ["coach", "captain", "player"], "change": []},
        "public.matches": {"read": ["coach", "captain", "player"], "add": ["coach"], "remove": ["coach"]},
        "public.goals": {"add": ["coach", "captain"], "remove": []},
    },
    "billing": {  # payments from outside, usage that a trigger counts for each day, conversations with vectors
        "roles": ["user"],
        "public.products": {"read": ["anyone"], "add": []},
        "public.subscriptions": {"read": ["self"], "add": [], "change": []},
        "public.chats": {"read": ["self"], "add": ["self"]},
        "public.messages": {"read": ["self"], "add": ["self"], "remove": []},
        "public.usage": {"read": ["self"], "add": []},
    },
    "desk": {  # a trigger notes when something was changed, comments can be internal, tasks are given to colleagues
        "roles": ["admin", "agent", "customer"],
        "public.tickets": {"read": ["admin", "agent", "self"], "remove": ["admin"]},
        "public.ticket_comments": {"read": ["admin", "agent", "self"], "add": ["self"]},
    },
    "social": {  # following and blocking, and a private profile
        "roles": ["user"],
        "public.posts": {"read": ["anyone"], "add": ["self"], "remove": ["self"]},
        "public.follows": {"read": ["signed_in"], "add": ["self"], "change": []},
    },
    "comments": {  # what a person writes hangs on something of a company
        "roles": ["admin", "member"],
        "public.comments": {"read": ["admin", "member"]},
    },
    "orgroles": {  # every organization has roles of its own
        "roles": ["admin", "viewer"],
        "public.projects": {"read": ["admin", "viewer"], "add": ["admin"]},
    },
    "nokey": {  # tables without a primary key, one of them hands out invitations
        "roles": ["user"],
        "public.notes": {"read": ["self"]},
    },
    "twice": {  # two rows that are the same, and codes that are only unique
        "roles": ["user"],
        "public.profiles": {"read": ["self"]},
        "public.notes": {"read": ["self"]},
    },
    "log": {  # a table without any key, written at every sign-up
        "roles": ["user"],
        "public.notes": {"read": ["self"], "remove": ["self"]},
    },
    "invites": {  # hardly any keys to the accounts, and one of these columns is called "whom"
        "roles": ["owner", "admin", "member"],
        "public.team_invitations": {"read": ["owner", "admin"], "add": ["owner", "admin"], "remove": ["owner", "admin"]},
        "public.team_members": {"add": ["owner", "admin"], "change": ["owner"], "remove": ["owner", "self"]},
        "public.reminders": {"read": ["self"], "add": ["self"]},
    },
    "house": {  # whoever signs up takes over what belonged to somebody else
        "roles": ["user"],
        "public.profiles": {"read": ["self"]},
    },
    "stats": {  # a trigger counts the accounts
        "roles": ["user"],
        "public.notes": {"read": ["self"]},
    },
    "twokinds": {  # teams beside organizations, both with members
        "roles": ["owner", "member"],
        "public.organizations": {"read": ["owner", "member"]},
        "public.teams": {"read": ["self"]},
        "public.boards": {"read": ["self"], "add": ["self"]},
    },
    "claims": {  # only the token says to which company somebody belongs
        "roles": ["member"],
        "public.documents": {"read": ["member"], "remove": ["member"]},
    },
    "owner": {  # one account for each owner, which the app makes at sign-up
        "roles": ["owner", "agent"],
        "public.accounts": {"read": ["owner", "agent"], "change": {"name": ["owner"]}},
        "public.contacts": {"read": ["owner", "agent"], "add": ["owner", "agent"], "remove": ["owner"]},
    },
    "chain": {  # a table that people cannot add to, and two that hang on it, one after the other
        "roles": ["user"],
        "public.wishes": {"read": ["self"], "add": ["self"], "remove": ["self"]},
    },
}
LEFT_OUT = {
    "hook": {"public.role_permissions"},
    "stats": {"public.site_stats"},
    "nokey": {"public.invite_codes", "public.site_stats"},
    "twice": {"public.invite_codes", "public.site_stats"},
    "log": {"public.sign_up_log"},
    "chain": {"public.orders", "public.order_lines", "public.line_notes"},
}
"""Nothing but choices stands in there, there is only one row or no key. So a row of the review could not be told from others."""
OPEN = {
    "secret": {"unlisted.view.public.latest"},  # a view that works with the rights of its owner, and shows strangers what the rules keep from them
    "ids": {"too_much.table.public.reminders.api.database.policy.forgets which"},  # the rule for adding does not ask which company
    "crm": {"too_much.table.public.contacts.api.database.policy.i"},  # somebody who works for both companies can take a contact along
    "invites": {"too_much.table.public.tasks.api.database.policy.Members can update tasks"},  # somebody in two teams can take a task along
    "comments": {"too_much.table.public.comments.api.database.policy.forgets whose ticket"},  # everybody can comment on the tickets of others
    "desk": {"too_much.table.public.ticket_comments.database.policy.change own comments"},  # low: the rules let a comment be moved, and the API refuses it
    "market": {"too_much.table.public.listings.database.policy.change own listing"},  # low: the rules let a listing be marked as removed, and the API refuses it
}
"""True findings, also right after a draft."""
UNNOTICED = {"shop": {"shop window"}, "market": {"not the deleted ones"}, "social": {"read posts", "read comments"}}
"""Rules about what stands in a row. The example has only one state, so opening them shows nothing."""


@pytest.fixture(scope="module")
def project() -> Iterator[Project]:
    project = Project(local_keys(HABITS))
    yield project
    project.close()


@pytest.fixture
def app(project: Project, request: pytest.FixtureRequest) -> str:
    name = str(request.param)
    project.db.execute(EMPTY.encode())
    project.db.execute((HABITS / f"{name}.sql").read_bytes())
    project.db.execute("notify pgrst, 'reload schema'")
    schema, first = next(one for one in APPS[name] if one != "roles").split(".", 1)
    for _ in range(100):  # until the API knows the new tables
        if project.as_owner("GET", f"/rest/v1/{quote(first)}?limit=0", headers={"Accept-Profile": schema}).status_code not in (404, 406):
            return name
        time.sleep(0.1)
    raise AssertionError(f"the API does not know {first}")


def everything(project: Project) -> dict[str, Any]:
    """All that stands in the tables of the app and of the accounts, to see that it is the same afterwards."""
    tables = project.db.execute(
        "select format('%I.%I', n.nspname, c.relname) from pg_class c join pg_namespace n on n.oid = c.relnamespace where c.relkind = 'r' "
        "and (n.nspname in ('public', 'private', 'api') or (n.nspname, c.relname) in (('auth', 'users'), ('storage', 'objects')))"
    ).fetchall()
    return {table: project.db.execute(f"select count(*), md5(string_agg(t::text, '|' order by t::text)) from {table} t".encode()).fetchone() for (table,) in tables}


@pytest.mark.parametrize("app", APPS, indirect=True)
def test_a_first_table_and_a_review(project: Project, app: str) -> None:
    before = everything(project)
    start = HABITS / f"{app}.start.yaml"
    text = draft(project, app, beginning(start.read_text("utf-8"), start.name) if start.exists() else None)
    policy = read(text)
    assert [*policy.roles] == APPS[app]["roles"]
    for table, wanted in APPS[app].items():
        if table != "roles":
            assert {action: getattr(policy.tables[table], action) for action in wanted} == wanted, table

    result = Review(project, policy, "0" * 64).run()
    assert {finding.id for finding in result.findings} == OPEN.get(app, set())
    assert result.unclear == []
    assert result.rules
    assert {rule.name for rule in result.rules if not rule.noticed} == UNNOTICED.get(app, set())
    assert {one.thing for one in result.open if one.kind == "table"} - {"public.no_key"} == LEFT_OUT.get(app, set())
    assert result.left_behind == []
    assert everything(project) == before


@pytest.mark.parametrize("app", ["desk"], indirect=True)
def test_in_ones_own_name_on_the_ticket_of_somebody_else(project: Project, app: str) -> None:
    """Everybody may add comments of their own. But not to what they may not even see."""
    policy = read(draft(project, app))
    assert policy.tables["public.ticket_comments"].add == ["self"]
    project.db.execute("""alter policy "write comments" on public.ticket_comments with check (author_id = (select auth.uid()))""")
    result = Review(project, policy, "0" * 64, strength=False).run()
    found = next(one for one in result.findings if one.severity is Severity.CRITICAL)
    assert found.thing == "public.ticket_comments"
    assert found.cause is not None
    assert found.cause.policies == ["write comments"]
    assert {act.who for act in found.acts} >= {"newcomer", "other", "former"}


@pytest.mark.parametrize("app", ["comments"], indirect=True)
def test_in_the_name_of_somebody_else(project: Project, app: str) -> None:
    """Where everybody with an account may add something, it still has to be in their own name."""
    policy = read(draft(project, app))
    comments = policy.tables["public.comments"].model_copy(update={"add": ["signed_in"]})
    policy = policy.model_copy(update={"tables": {**policy.tables, "public.comments": comments}})
    project.db.execute("""alter policy "forgets whose ticket" on public.comments with check (author_id = auth.uid())""")
    assert Review(project, policy, "0" * 64, strength=False).run().findings == []
    project.db.execute("""alter policy "forgets whose ticket" on public.comments with check (true)""")
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert {act.action for finding in result.findings for act in finding.acts} == {"add_for"}
    assert "add in the name of somebody else" in render(result)


@pytest.mark.parametrize("app", ["hook"], indirect=True)
def test_a_role_in_the_token_outlives_the_role(project: Project, app: str) -> None:
    """The draft accepts what works today. If the role has to end at once, the review says who still has it."""
    policy = read(draft(project, app))
    assert policy.sessions.left == "expires"
    accepted = Review(project, policy, "0" * 64, strength=False).run()
    left = next(one for one in accepted.sessions if one.what == "left")
    assert (left.expected, left.minutes) == ("expires", 60)
    strict = policy.model_copy(update={"sessions": policy.sessions.model_copy(update={"left": "ends"})})
    result = Review(project, strict, "0" * 64, strength=False).run()
    assert {(finding.thing, act.who) for finding in result.findings for act in finding.acts} == {("public.channels", "former"), ("public.messages", "former")}


@pytest.mark.parametrize("app", ["lovable"], indirect=True)
def test_the_app_does_not_accept_a_new_account(project: Project, app: str) -> None:
    """Such as one that lets in only people who name their company. The file can say what they tell."""
    project.db.execute(
        "create function public.only_with_company() returns trigger language plpgsql as $$ begin "
        "if new.raw_user_meta_data ->> 'company' is null then raise exception 'company_missing'; end if; return new; end $$; "
        "create trigger only_with_company before insert on auth.users for each row execute function public.only_with_company()"
    )
    with pytest.raises(Exception, match=r"company_missing.*setup\.account"):
        draft(project, app)
    start = "roles: {user: {en: User}}\nsetup: {account: {company: '{mark} Ltd'}}"
    policy = read(draft(project, app, beginning(start, "start.yaml")))
    assert policy.setup.account == {"company": "{mark} Ltd"}
    assert policy.tables["public.orders"].read == ["self"]


@pytest.mark.parametrize("app", ["invites"], indirect=True)
def test_somebody_from_outside_invites_themselves(project: Project, app: str) -> None:
    """Nothing in the database says that "invited_by" names an account. A rule that asks for nothing else is still found."""
    policy = read(draft(project, app))
    project.db.execute("""alter policy "Admins can invite" on public.team_invitations with check (invited_by = auth.uid())""")
    result = Review(project, policy, "0" * 64, strength=False).run()
    found = next(one for one in result.findings if one.thing == "public.team_invitations")
    assert found.severity is Severity.CRITICAL
    assert found.cause is not None
    assert found.cause.policies == ["Admins can invite"]
    assert {act.who for act in found.acts} >= {"role", "newcomer", "other"}


def killed(project: Project, policy: Policy) -> str:
    """A review that ends in the middle, as when its program is stopped by force. Says its name."""
    one = Project(project.keys)
    stage = Stage(one, policy, may_touch_rules=True)
    stage.prepare()
    assert stage.keeper is not None
    stage.keeper.close()
    one.close()
    return stage.run


@pytest.mark.parametrize("moment", ["at once", "later"])
@pytest.mark.parametrize("app", ["lovable", "circle", "flag", "leads", "seats", "house", "nokey", "stats", "courses", "twice", "log", "invites"], indirect=True)
def test_what_a_killed_review_has_left(project: Project, app: str, moment: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """
    The next one removes it, also where the app does not tell the database that a column names an account. What the app had given
    to the new accounts belongs to somebody else and stays, even if there was no time to give it back.
    """
    policy = read(draft(project, app))
    before = everything(project)
    stopped = Project(project.keys)
    stage = Stage(stopped, policy, may_touch_rules=True)
    with monkeypatch.context() as patch:
        if moment == "at once":
            patch.setattr(stage, "_give_back", stage.rows.forget_how)
        stage.prepare()
    assert stage.keeper is not None
    stage.keeper.close()  # as the end of the program would have done
    stopped.close()
    assert everything(project) != before
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert {finding.id for finding in result.findings} == OPEN.get(app, set())
    assert (result.unclear, result.left_behind) == ([], [])
    now = everything(project)
    counted = {"public.site_stats"} & set(now)  # nobody knows any more whether a trigger has counted there or somebody has worked
    assert {table for table in now if now[table] != before[table]} == counted
    assert ("in these tables are not as they were before that review" in capsys.readouterr().err) is bool(counted)


@pytest.mark.parametrize("app", ["ids"], indirect=True)
def test_the_tables_were_filled_again_after_a_killed_review(project: Project, app: str) -> None:
    """The numbers begin at the start again then, and a company of the owner has the one that a company of the review had."""
    policy = read(draft(project, app))
    ours = killed(project, policy)
    project.db.execute(
        "truncate public.organizations, public.memberships, public.contacts, public.reminders restart identity cascade; "
        "insert into public.organizations (name) select 'Real ' || n from generate_series(1, 12) n; "
        "insert into public.contacts (organization_id, name) select id, 'Somebody at ' || name from public.organizations; "
        "insert into public.reminders (contact_id, body) select id, 'Call ' || name from public.contacts; delete from auth.users"
    )
    before = everything(project)
    assert before["public.organizations"][0] == 12
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert result.left_behind == []
    assert ours not in str(result)
    assert everything(project) == before


@pytest.mark.parametrize("app", ["log"], indirect=True)
def test_somebody_removes_a_row_after_a_killed_review(project: Project, app: str) -> None:
    """In a table without a key nobody can tell that from a row that the app has given to the review. So it comes back, and that is said."""
    project.db.execute("update public.sign_up_log set note = null")  # so that it looks like the one of a new account
    policy = read(draft(project, app))
    killed(project, policy)
    project.db.execute("delete from public.sign_up_log where user_id::text like '8888%'")
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert [one for one in result.left_behind if "1 rows in public.sign_up_log, which were gone and are back" in one]
    assert everything(project)["public.sign_up_log"][0] == 2


@pytest.mark.parametrize("app", ["house"], indirect=True)
def test_the_notes_are_not_whole(project: Project, app: str) -> None:
    """All that they do not name would look new. So nothing but the accounts goes, and only those that nothing belongs to."""
    policy = read(draft(project, app))
    leads = "select company from public.leads where company not like 'review-%' order by 1"
    before = project.db.execute(leads).fetchall()
    killed(project, policy)
    kinds = project.db.execute("select distinct relpersistence::text from pg_class where relnamespace = 'supabase_access_review'::regnamespace and relkind = 'r'").fetchall()
    assert kinds == [("p",)]  # others would be empty after a crash of the database
    for (table,) in project.db.execute("select tablename from pg_tables where schemaname = 'supabase_access_review' and tablename like 'before%'").fetchall():
        project.db.execute(f"truncate supabase_access_review.{table}".encode())
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert any("are not whole" in one for one in result.left_behind)
    assert any("rows in public.leads that the app itself has written" in one for one in result.left_behind)
    assert project.db.execute(leads).fetchall() == before


@pytest.mark.parametrize("app", ["log"], indirect=True)
def test_a_schema_with_the_name_of_the_notes(project: Project, app: str) -> None:
    """It is not of a review, so it is not touched."""
    policy = read(draft(project, app))
    project.db.execute("create schema supabase_access_review; create table supabase_access_review.mine as select 1 as one")
    try:
        with pytest.raises(ProjectError, match="that no review has made"):
            Review(project, policy, "0" * 64, strength=False).run()
        assert project.db.execute("select one from supabase_access_review.mine").fetchall() == [(1,)]
    finally:
        project.db.execute("drop schema supabase_access_review cascade")


@pytest.mark.parametrize("app", ["leads", "seats", "house", "nokey"], indirect=True)
def test_a_killed_review_of_a_project_elsewhere(project: Project, app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """There nothing of what stood in the rows is kept. But it is known which ones were there, and none of them goes."""
    monkeypatch.setattr(Keys, "local", property(lambda _: False))
    policy = read(draft(project, app, beginning("authorization: {en: A test}", "start.yaml")))
    before = everything(project)
    stopped = Project(project.keys)
    stage = Stage(stopped, policy, may_touch_rules=False)
    with monkeypatch.context() as patch:
        patch.setattr(stage, "_give_back", stage.rows.forget_how)
        stage.prepare()
    assert stage.keeper is not None
    stage.keeper.close()
    stopped.close()
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert (result.findings, result.unclear) == ([], [])
    assert result.left_behind
    now = everything(project)
    # Leads that have to belong to somebody keep the profile and the account that they were given to, and the review says so.
    stays = {"auth.users", "public.profiles"} if app == "house" else set()
    assert {table: now[table][0] - before[table][0] for table in now if now[table][0] != before[table][0]} == dict.fromkeys(stays, 1)
    assert any("5 rows in public.leads" in one and "They have to belong to somebody" in one for one in result.left_behind) is (app == "house")


@pytest.mark.parametrize("app", ["leads", "seats", "courses"], indirect=True)
def test_a_project_that_others_work_with(project: Project, app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """There only what the app has given to the review is given back. What a trigger has counted elsewhere is told and not touched."""
    policy = read(draft(project, app))
    before = everything(project)
    if app == "courses":  # with one of the times that were there already
        bookings = policy.tables["public.bookings"]
        some = bookings.model_copy(update={"example": {**(bookings.example or {}), "slot_id": 1}})
        tables = {name: some if table is bookings else table for name, table in policy.tables.items() if name != "public.time_slots"}
        policy = policy.model_copy(update={"tables": tables, "leave_out": {"public.time_slots": Words(en="Public")}})
    monkeypatch.setattr(Keys, "local", property(lambda _: False))
    policy = policy.model_copy(update={"authorization": Words(en="A test")})
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert (result.findings, result.unclear) == ([], [])
    now = everything(project)
    assert {table for table in now if now[table] != before[table]} == ({"public.time_slots"} if app == "courses" else set())
    assert [one.split(" ")[3] for one in result.left_behind] == (["public.time_slots"] if app == "courses" else [])


@pytest.mark.parametrize("app", ["claims"], indirect=True)
def test_a_token_that_ends_half_way(project: Project, app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """In a long review of a slow project. Its people sign in again, and nothing changes in the result."""
    start = HABITS / "claims.start.yaml"
    policy = read(draft(project, app, beginning(start.read_text("utf-8"), start.name)))
    monkeypatch.setattr(Caller, "is_old", property(lambda self: self.token is not None))
    given: list[str] = []
    sign_in = project.sign_in

    def noted(email: str, password: str) -> str:
        given.append(email)
        return sign_in(email, password)

    monkeypatch.setattr(project, "sign_in", noted)
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert (result.findings, result.unclear, result.left_behind) == ([], [], [])
    assert max(given.count(one) for one in given) > 5
