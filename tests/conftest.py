"""Tests with a Supabase are left out where none is running, except on the build server, where that would hide a problem."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from supabase_access_review.project import ProjectError, local_keys

ROOT = Path(__file__).parent.parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Only one Supabase can run at a time, because they share the port. NEEDS_SUPABASE names the one that has to be there."""
    for marker, folder in (("supabase", ROOT / "demo"), ("bookings", ROOT / "examples" / "bookings"), ("habits", ROOT / "tests" / "habits")):
        wanted = [item for item in items if item.get_closest_marker(marker)]
        if not wanted or os.environ.get("NEEDS_SUPABASE") == marker:
            continue
        try:
            local_keys(folder)
        except ProjectError:
            for item in wanted:
                item.add_marker(pytest.mark.skip(reason=f"{folder.name} is not running"))


@pytest.fixture(scope="session")
def browser_path() -> str | None:
    """A browser that is there already, instead of the one that Playwright downloads."""
    return os.environ.get("BROWSER_PATH")
