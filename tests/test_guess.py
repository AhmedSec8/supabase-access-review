"""How the first table of permissions gets its names and its SQL, and what is said about a project that cannot be reached."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from supabase_access_review import project as projects
from supabase_access_review.draft import label_of, with_names
from supabase_access_review.guess import Field, Team, another, as_sql, link_companies, named, role_as_sql
from supabase_access_review.policy import PolicyError, read
from supabase_access_review.project import Keys, Project, ProjectError, local_keys, why_not_connected
from supabase_access_review.rows import USER_LIKE, adapted


@pytest.mark.parametrize(
    ("role", "label"), [("manager", "manager"), ("OWNER", "OWNER"), ("Super Admin", "Super_Admin"), ("co-owner", "co-owner"), ("1st", "role_1st"), ("مدير", "مدير")]
)
def test_names_of_roles(role: str, label: str) -> None:
    assert label_of(role) == label
    policy = read(json.dumps({"format": 1, "title": {"en": "x"}, "roles": {label: {"en": "x"}}, "tables": {"public.t": {"row": {"a": f"{{{label}}}"}, "read": [label]}}}))
    assert [*policy.roles] == [label]


@pytest.mark.parametrize("role", ["self", "anyone", "signed_in", "two words", "", "a.b", "{a}"])
def test_what_cannot_be_the_name_of_a_role(role: str) -> None:
    with pytest.raises(PolicyError, match="cannot be the name of a role"):
        read(json.dumps({"format": 1, "title": {"en": "x"}, "roles": {role: {"en": "x"}}, "tables": {"public.t": {"row": {"a": "{mark}"}}}}))


def test_a_role_that_the_database_calls_otherwise() -> None:
    assert with_names("values ({role})", {"admin": "admin"}) == "values ({role})"
    assert with_names("values ({role})", {"Bob's": "Bob_s", "a": "a"}) == "values ((case {role} when 'Bob_s' then 'Bob''s' else {role} end))"


def test_values_as_sql() -> None:
    values: list[Any] = ["{company}", "a'b", 1, True, {}, [], "{mark}@example.com"]
    assert [as_sql(value) for value in values] == [
        "{company}",
        "'a''b'",
        "1",
        "true",
        "'{}'",
        "'{}'",
        "'' || {mark} || '@example.com'",
    ]
    assert as_sql("-{number}") == "('-' || {number}::text || '')::numeric"
    assert named("public.Order Items") == 'public."Order Items"'
    assert role_as_sql(Field("is_admin", "is_admin", "boolean", False, choices=["admin", "user"])) == "({role} = 'admin')"


def test_a_second_row_beside_the_first() -> None:
    assert another(Field("slug", "slug", "text", True, fits=["{mark}"]), "{mark}") == "{mark}-2"
    assert another(Field("mail", "mail", "text", True, fits=["{mark}@example.com"]), "{mark}@example.com") == "{mark}-2@example.com"
    assert another(Field("day", "day", "date", True, fits=["2026-01-02", "2035-01-02"]), "2026-01-02") == "2035-01-02"
    assert another(Field("state", "state", "text", True, choices=["open", "closed"]), "open") == "closed"


def test_lists_and_json() -> None:
    assert adapted(["a", 'b"c', None], "text[]") == '{"a","b\\"c",null}'
    assert adapted([], "uuid[]") == "{}"
    assert adapted([["a"], ["b"]], "text[]") == '{{"a"},{"b"}}'
    assert type(adapted(["a"], "jsonb")).__name__ == "Jsonb"
    assert adapted("a", "text") == "a"


def test_columns_without_a_key() -> None:
    assert all(USER_LIKE.search(name) for name in ("user_id", "userId", "created_by", "createdById", "owner_id", "owner", "author"))
    assert not any(USER_LIKE.search(name) for name in ("id", "company_id", "user_name", "created_at", "bidder", "users"))
    key = Field("id", "id", "uuid", False, key=True)
    link, text = Field("tenant_id", "tenant_id", "uuid", True), Field("tenant_id", "tenant_id", "text", True)
    tables = {"public.companies": [key], "public.a": [link], "public.b": [text]}
    link_companies(tables, Team("", "public.companies", key, key, None))
    assert (link.points_to, text.points_to) == ("public.companies", None)


def test_the_wrong_address_of_a_hosted_project() -> None:
    with pytest.raises(ProjectError, match=r"6543.*Session pooler"):
        Project(Keys("https://abc.supabase.co", "a", "b", "postgresql://postgres.abc:x@aws-0-eu-central-1.pooler.supabase.com:6543/postgres"))
    told = why_not_connected("postgresql://postgres:secret@db.abcdefgh.supabase.co:5432/postgres", psycopg.OperationalError("Network is unreachable"))
    assert "IPv6" in told
    assert "Session pooler" in told


def test_a_project_that_limits_how_often_people_sign_in(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    waited: list[float] = []
    monkeypatch.setattr("time.sleep", waited.append)
    busy = [429] * 4

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(busy.pop()) if busy else httpx.Response(200, json={"access_token": "token"})

    project = Project.__new__(Project)
    project.keys = Keys("http://127.0.0.1:1", "a", "b", "")
    project.http = httpx.Client(base_url=project.keys.url, transport=httpx.MockTransport(answer))
    assert project.sign_in("a@example.com", "x") == "token"
    assert waited == [2, 5, 15, 30]
    assert "five minutes" in capsys.readouterr().err


def test_a_configuration_from_before_version_3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The third version of the Supabase CLI does not read it. Then the second one is asked."""
    (tmp_path / "supabase").mkdir()
    (tmp_path / "supabase" / "config.toml").write_text("[inbucket]\nenabled = true\n", "utf-8")
    asked: list[str] = []
    keys = {"API_URL": "http://127.0.0.1:54321", "ANON_KEY": "a", "SERVICE_ROLE_KEY": "b", "DB_URL": "postgresql://x"}
    error = '{"_tag": "Error", "error": {"message": "inbucket in config.toml is no longer supported. Use local_smtp instead."}}'

    def cli(_: Path, *arguments: str, timeout: float = 0, version: str = "3") -> subprocess.CompletedProcess[str]:
        asked.append(version)
        return subprocess.CompletedProcess(arguments, 0, json.dumps(keys) if version == works else "", error if version != works else "")

    monkeypatch.setattr(projects, "supabase", cli)
    monkeypatch.setattr("shutil.which", lambda *_, **__: "npx")
    works = "2"
    assert local_keys(tmp_path).publishable == "a"
    assert asked == ["3", "2"]
    works = "none"
    with pytest.raises(ProjectError, match=r"No Supabase is running(.|\n)*inbucket"):
        local_keys(tmp_path)
