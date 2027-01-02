"""The first page is also the page on PyPI, where a link to a file of the repository leads nowhere."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/AhmedSec8/supabase-access-review"
RAW = "https://raw.githubusercontent.com/AhmedSec8/supabase-access-review/main/"


def links() -> list[str]:
    return re.findall(r"\]\(([^)\s]+)\)", (ROOT / "README.md").read_text(encoding="utf-8"))


def test_every_link_of_the_first_page_works_outside_the_repository() -> None:
    assert [link for link in links() if not link.startswith(("https://", "#"))] == []


def test_the_links_to_the_repository_lead_to_files_that_exist() -> None:
    own = [link for link in links() if link.startswith((f"{REPOSITORY}/blob/main/", f"{REPOSITORY}/tree/main/", RAW))]
    assert len(own) >= 10
    for link in own:
        kind, path = ("blob", link.removeprefix(RAW)) if link.startswith(RAW) else link.removeprefix(f"{REPOSITORY}/").split("/main/")
        target = ROOT / path
        assert target.is_dir() if kind == "tree" else target.is_file(), link
