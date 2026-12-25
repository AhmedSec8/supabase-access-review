"""An app without companies, in which every person has rows of their own and a few are admins of everything."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from supabase_access_review.draft import draft
from supabase_access_review.policy import Policy, load, read
from supabase_access_review.project import Project, local_keys
from supabase_access_review.record import Severity
from supabase_access_review.report import render
from supabase_access_review.review import Review

from .helpers import changed, named

pytestmark = pytest.mark.bookings
APP = Path(__file__).parent.parent / "examples" / "bookings"
EVERYTHING = "select (select count(*) from auth.users), " + ", ".join(
    f"(select count(*) from {table})" for table in ("public.profiles", "public.user_roles", "public.services", "public.bookings", "storage.objects")
)


@pytest.fixture(scope="module")
def app() -> Iterator[Project]:
    project = Project(local_keys(APP))
    yield project
    project.close()


@pytest.fixture(scope="module")
def policy() -> Policy:
    return load(APP / "access.yaml")[0]


def test_as_it_is(app: Project, policy: Policy) -> None:
    counted = app.db.execute(EVERYTHING).fetchone()
    result = Review(app, policy, "0" * 64).run()
    assert result.findings == []
    assert result.unclear == []
    assert result.rules
    assert all(rule.noticed for rule in result.rules)
    assert result.left_behind == []
    assert app.db.execute(EVERYTHING).fetchone() == counted
    english = render(result, ("en",))
    assert "Own only" in english
    assert "With an account" not in english
    assert "company" not in english.partition("</style>")[2].replace("company_", "")


def test_a_customer_who_can_become_an_admin(app: Project, policy: Policy) -> None:
    """The mistake that opens everything: whoever has an account may give themselves a role."""
    wide = 'create policy "take a role" on public.user_roles for insert to authenticated with check (user_id = (select auth.uid()))'
    counted = app.db.execute(EVERYTHING).fetchone()
    with changed(app, (wide, 'drop policy "take a role" on public.user_roles')):
        result = Review(app, policy, "0" * 64, strength=False).run()
    one = named(result, "public.user_roles")
    assert one.cause is not None
    assert one.cause.policies == ["take a role"]
    assert {act.action for act in one.acts} == {"add"}
    assert {act.who for act in one.acts} == {"role", "colleague", "newcomer", "former"}
    assert one.gives_rights
    assert one.severity is Severity.CRITICAL
    assert app.db.execute(EVERYTHING).fetchone() == counted


def test_a_customer_who_sees_the_bookings_of_others(app: Project, policy: Policy) -> None:
    rule = '"own bookings" on public.bookings'
    with changed(app, (f"alter policy {rule} using (true)", f"alter policy {rule} using (user_id = (select auth.uid()))")):
        result = Review(app, policy, "0" * 64, strength=False).run()
    one = named(result, "public.bookings")
    assert {act.who for act in one.acts} == {"colleague", "newcomer", "former"}


def test_a_draft(app: Project) -> None:
    made = read(draft(app, "Bookings"))
    assert set(made.roles) == {"admin", "customer"}
    assert made.setup.company is None
    assert made.tables["public.services"].read == ["anyone"]
    assert made.tables["public.bookings"].read == ["admin", "self"]
    assert made.tables["public.bookings"].change == {"note": ["admin", "self"]}
    assert made.tables["public.profiles"].change == ["self"]
    assert made.tables["public.user_roles"].add == ["admin"]
    result = Review(app, made, "0" * 64, strength=False).run()
    assert result.findings == []
    assert result.unclear == []
