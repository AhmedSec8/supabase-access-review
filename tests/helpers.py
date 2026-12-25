from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from supabase_access_review.project import Project
from supabase_access_review.record import Finding, Result


@contextmanager
def changed(desk: Project, *changes: tuple[str, str]) -> Iterator[None]:
    """Each change with the statement that takes it back."""
    done: list[str] = []
    try:
        for change, back in changes:
            desk.db.execute(change)
            done.insert(0, back)
        desk.db.execute("notify pgrst, 'reload schema'")
        yield
    finally:
        for back in done:
            desk.db.execute(back)
        desk.db.execute("notify pgrst, 'reload schema'")


def named(result: Result, thing: str) -> Finding:
    found = [finding for finding in result.findings if finding.thing == thing]
    assert len(found) == 1, [finding.id for finding in result.findings]
    return found[0]
