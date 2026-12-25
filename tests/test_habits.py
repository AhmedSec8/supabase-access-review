"""
Apps are made in many ways. A first table of permissions has to come out of each of them without help, and a review with it has to
get through to the end: nothing left out, nothing undecided, every rule noticed when it is taken away, and nothing left behind.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from supabase_access_review.draft import beginning, draft
from supabase_access_review.policy import read
from supabase_access_review.project import Caller, Project, local_keys
from supabase_access_review.review import Review
from supabase_access_review.stage import Stage

pytestmark = pytest.mark.habits
HABITS = Path(__file__).parent / "habits"

EMPTY = """
drop schema if exists private cascade;
drop schema public cascade;
create schema public;
grant usage on schema public to anon, authenticated, service_role;
alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public grant all on functions to anon, authenticated, service_role;
alter default privileges in schema public grant all on sequences to anon, authenticated, service_role;
create or replace function hooks.token(event jsonb) returns jsonb language sql stable as $$ select event $$;
select set_config('storage.allow_delete_query', 'true', false);
delete from storage.buckets;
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
        "roles": ["admin", "editor"],
        "public.articles": {"read": ["admin", "editor"], "add": ["admin", "editor"], "remove": ["admin"]},
        "public.comments": {"read": ["signed_in"], "add": ["self"], "remove": ["admin", "self"]},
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
        "roles": ["admin", "moderator"],
        "public.channels": {"read": ["signed_in"], "remove": ["admin"]},
        "public.messages": {"remove": ["admin", "moderator"]},
    },
    "secret": {  # roles in a schema that the API does not offer, one with a space, and named nowhere but in the rules
        "roles": ["Super_Admin", "Writer", "Reader"],
        "public.pages": {"read": ["anyone"], "add": ["Super_Admin"]},
        "public.revisions": {"read": ["Super_Admin", "Writer"], "remove": []},
    },
    "circle": {  # teams point to people and people to teams, and a name from the sign-up is needed
        "roles": ["coach", "captain", "player"],
        "public.teams": {"read": ["coach", "captain", "player"], "change": []},
        "public.matches": {"read": ["coach", "captain", "player"], "add": ["coach"], "remove": ["coach"]},
        "public.goals": {"add": ["coach", "captain"], "remove": []},
    },
    "claims": {  # only the token says to which company somebody belongs
        "roles": ["member"],
        "public.documents": {"read": ["member"], "remove": ["member"]},
    },
}
LEFT_OUT = {"hook": {"public.role_permissions"}}
"""Nothing but choices stands in there, so a row of the review could not be told from others."""
OPEN = {"secret": {"unlisted.view.public.latest"}}
"""A view that works with the rights of its owner, and shows strangers what the rules keep from them."""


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
    first = next(one for one in APPS[name] if one != "roles").split(".", 1)[1]
    for _ in range(100):  # until the API knows the new tables
        if project.as_owner("GET", f"/rest/v1/{first}?limit=0").status_code == 200:
            return name
        time.sleep(0.1)
    raise AssertionError(f"the API does not know {first}")


@pytest.mark.parametrize("app", APPS, indirect=True)
def test_a_first_table_and_a_review(project: Project, app: str) -> None:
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
    assert [rule.name for rule in result.rules if not rule.noticed] == []
    assert {one.thing for one in result.open if one.kind == "table"} - {"public.no_key"} == LEFT_OUT.get(app, set())
    assert result.left_behind == []
    assert project.db.execute("select count(*) from auth.users").fetchone() == (0,)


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


@pytest.mark.parametrize("app", ["lovable", "circle", "flag"], indirect=True)
def test_what_a_killed_review_has_left_is_found_without_keys(project: Project, app: str) -> None:
    """In an app that does not tell the database that a column names an account, removing the account removes nothing else."""
    policy = read(draft(project, app))
    killed = Project(project.keys)
    stage = Stage(killed, policy, may_touch_rules=True)
    stage.prepare()
    assert stage.keeper is not None
    stage.keeper.close()  # as the end of the program would have done
    killed.close()
    counted = "select (select count(*) from auth.users) + " + " + ".join(f'(select count(*) from public."{table.split(".", 1)[1]}")' for table in policy.tables)
    known = 2 if app == "flag" else 0  # its countries
    assert (project.db.execute(counted.encode()).fetchone() or [0])[0] > known + 10
    result = Review(project, policy, "0" * 64, strength=False).run()
    assert (result.findings, result.unclear, result.left_behind) == ([], [], [])
    assert project.db.execute(counted.encode()).fetchone() == (known,)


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
