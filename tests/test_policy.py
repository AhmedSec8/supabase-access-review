from __future__ import annotations

from pathlib import Path

import pytest

from supabase_access_review.policy import PolicyError, load, read

ROOT = Path(__file__).parent.parent

GOOD = """
format: 1
title: {en: Notes}
roles: {member: {en: Member}}
setup:
  company: insert into teams (name) values ({mark}) returning id
  join: insert into people values ({company}, {person})
tables:
  public.teams: {row: {id: "{company}"}, read: [member]}
  public.notes: {example: {team: "{company}", text: "{mark}"}, read: [member], add: [member], change: {text: [member]}}
"""


def test_the_policies_in_this_repository() -> None:
    for file in ("demo/access.yaml", "examples/basejump/access.yaml"):
        policy, sha256 = load(ROOT / file)
        assert policy.title.en
        assert policy.title.ar
        assert len(sha256) == 64


def test_a_function_belongs_to_nobody() -> None:
    with pytest.raises(PolicyError, match="a function belongs to nobody"):
        read(GOOD + "functions: {public.f: {call: [self]}}")


def test_words_that_yaml_takes_for_yes_and_no() -> None:
    """In YAML 1.1 "no" and "on" are truth values. Here they stay what somebody wrote."""
    assert read(GOOD.replace("{en: Notes}", "{en: no}")).title.en == "no"


@pytest.mark.parametrize(
    ("old", "new", "told"),
    [
        ("read: [member], add", "read: [owner], add", 'there is no role "owner"'),
        ("public.notes", "notes", "write the schema too, such as public.notes"),
        ("read: [member], add", "reads: [member], add", "tables.public.notes.reads"),
        ('example: {team: "{company}", text: "{mark}"}, ', "", 'write either "example"'),
        ('  public.teams: {row: {id: "{company}"}, read: [member]}\n', "", 'needs "clean"'),
        ("  join: insert into people values ({company}, {person})\n", "", 'needs "join"'),
        ("roles: {member: {en: Member}}", "roles: {self: {en: Me}}", '"self" cannot be the name of a role'),
        ("change: {text: [member]}", "change: {text: [self]}", 'needs "belongs_to"'),
        ('row: {id: "{company}"}', "row: {name: Free}", '"row" needs a place'),
        ("title: {en: Notes}", "title: {}", 'needs "en", "ar" or both'),
        ("title: {en: Notes}", "title: {en: Notes", "is not valid YAML"),
        ("format: 1", "format: 2", "format"),
    ],
)
def test_mistakes_are_told_in_words(old: str, new: str, told: str) -> None:
    assert old in GOOD
    with pytest.raises(PolicyError) as problem:
        read(GOOD.replace(old, new), "my.yaml")
    assert told in str(problem.value)
    assert "my.yaml" in str(problem.value)
    assert "Traceback" not in str(problem.value)


@pytest.mark.parametrize("text", ["", "- 1", "hello", "format: 1", "42"])
def test_something_else_than_a_policy(text: str) -> None:
    with pytest.raises(PolicyError):
        read(text)


def test_yaml_cannot_make_objects() -> None:
    with pytest.raises(PolicyError):
        read("!!python/object/apply:os.getcwd []")


def test_files_that_cannot_be_read(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="Cannot read"):
        load(tmp_path / "none.yaml")
    (tmp_path / "bad.yaml").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(PolicyError, match="not a UTF-8"):
        load(tmp_path / "bad.yaml")


def test_a_function_is_left_out_by_its_name_alone() -> None:
    """The database shows what a function takes behind its name. With that, the line would have stood there without any effect."""
    assert read(GOOD + "leave_out: {public.f: {en: Harmless}, 'bucket (old)': {en: Empty}}").leave_out
    with pytest.raises(PolicyError, match=r"write the name alone, public\.f, without what the function takes"):
        read(GOOD + "leave_out: {'public.f(a uuid, b text[])': {en: Harmless}}")
