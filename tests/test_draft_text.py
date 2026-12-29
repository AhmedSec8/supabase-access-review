"""What a first table of permissions says about itself. No project is needed for that."""

from __future__ import annotations

import yaml

from supabase_access_review.draft import bare, wide_open, written
from supabase_access_review.policy import read

OPEN = """
format: 1
title: {en: Notes}
roles: {member: {en: Member}}
tables:
  public.feedback: {example: {text: "{mark}"}, read: [anyone], add: [anyone], change: {text: [signed_in]}}
  public.notes: {example: {text: "{mark}"}, read: [member], add: [member]}
"""


def test_what_is_open_to_everybody_is_marked() -> None:
    text = written(read(OPEN), {}, {}, [], [])
    lines = [line.strip() for line in text.splitlines() if "TODAY:" in line]
    assert lines == [
        "read: [anyone]  # TODAY: the whole internet, without signing in",
        "add: [anyone]  # TODAY: the whole internet, without signing in",
        "change: {text: [signed_in]}  # TODAY: everybody who opens an account",
    ]
    assert read(text).tables == read(OPEN).tables
    assert wide_open(yaml.safe_load(text)["tables"]) == {
        "the whole internet, without signing in": {"public.feedback": ["read", "add"]},
        "everybody who opens an account": {"public.feedback": ["change"]},
    }


def test_the_line_for_what_is_open_on_purpose_can_be_used_as_it_is() -> None:
    text = written(read(OPEN), {}, {}, [], ["public.has_role(w uuid, r workspace_role[])"])
    ready = text.replace("#leave_out:", "leave_out:").replace("#  public.has_role: {", "  public.has_role: {")
    assert list(read(ready).leave_out) == ["public.has_role"]


def test_names_alone() -> None:
    told = ["public.f(a uuid)", "view public.totals", "bucket avatars (public)", "table public.log (it has no primary key, so it can only stand under leave_out)"]
    assert [bare(one) for one in told] == ["public.f", "public.totals", "avatars", "public.log"]
