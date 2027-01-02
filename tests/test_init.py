"""The workflow that `init` writes, and what it leaves alone. No project is needed for that."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from supabase_access_review import __version__
from supabase_access_review.init import WORKFLOW, find_project, run, workflow
from supabase_access_review.project import ProjectError, local_keys


def app(root: Path, where: str = ".") -> Path:
    folder = root / where / "supabase"
    folder.mkdir(parents=True)
    (folder / "config.toml").write_text('project_id = "app"\n', "utf-8")
    return root


def test_the_workflow_reviews_pull_requests_and_drafts_while_there_is_no_file() -> None:
    text = workflow(Path("web"))
    data = yaml.safe_load(text)
    assert set(data[True]) == {"pull_request", "push", "workflow_dispatch"}  # "on" is read as true
    assert data["permissions"] == {"contents": "read"}
    assert data[True]["workflow_dispatch"]["inputs"]["task"]["default"] == "auto"
    [checkout, review] = data["jobs"]["access"]["steps"]
    assert checkout["with"] == {"persist-credentials": False}
    assert review["uses"] == f"AhmedSec8/supabase-access-review@v{__version__}"
    assert review["with"]["project"] == "web"
    assert review["with"]["task"] == "${{ inputs.task != 'auto' && inputs.task || (hashFiles('access.yaml') == '' && 'draft' || 'review') }}"
    assert yaml.safe_load(workflow(Path()))["jobs"]["access"]["steps"][1]["with"]["project"] == "."


def test_the_project_is_found_here_or_below(tmp_path: Path) -> None:
    assert find_project(app(tmp_path)) == Path()
    other = tmp_path / "other"
    app(other, "apps/web")
    app(other, "node_modules/some-package")
    assert find_project(other) == Path("apps/web")
    assert find_project(tmp_path / "other" / "apps" / "web" / "supabase") is None
    newer = tmp_path / "newer" / "supabase"
    newer.mkdir(parents=True)
    (newer / "config.jsonc").write_text("{}", "utf-8")
    assert find_project(tmp_path / "newer") == Path()


def test_nothing_is_written_over(tmp_path: Path) -> None:
    app(tmp_path)
    (tmp_path / WORKFLOW).parent.mkdir(parents=True)
    (tmp_path / WORKFLOW).write_text("mine", "utf-8")
    (tmp_path / "access.yaml").write_text("mine too", "utf-8")
    told: list[str] = []
    drawn: list[Path] = []
    assert run(tmp_path, told.append, lambda _folder, target: drawn.append(target)) == 0
    assert (tmp_path / WORKFLOW).read_text("utf-8") == "mine"
    assert (tmp_path / "access.yaml").read_text("utf-8") == "mine too"
    assert drawn == []
    assert len(told) == 2


def test_a_first_file_if_supabase_runs(tmp_path: Path) -> None:
    app(tmp_path, "site")

    def draw(folder: Path, target: Path) -> None:
        assert folder == tmp_path / "site"
        target.write_text("format: 1\n", "utf-8")

    assert run(tmp_path, print, draw) == 0
    assert yaml.safe_load((tmp_path / WORKFLOW).read_text("utf-8"))["jobs"]["access"]["steps"][1]["with"]["project"] == "site"
    assert (tmp_path / "access.yaml").read_text("utf-8") == "format: 1\n"


def test_without_supabase_the_workflow_is_written_all_the_same(tmp_path: Path) -> None:
    app(tmp_path)
    told: list[str] = []

    def draw(folder: Path, target: Path) -> None:
        raise ProjectError(f"No Supabase is running for {folder}. Start it with: supabase start")

    assert run(tmp_path, told.append, draw) == 0
    assert (tmp_path / WORKFLOW).is_file()
    assert not (tmp_path / "access.yaml").exists()
    assert told == ["No first access.yaml here (No Supabase is running for " + str(tmp_path) + ". Start it with: supabase start). The workflow writes one on GitHub"]


@pytest.mark.parametrize("where", ["", "deep"])
def test_no_app_no_files(tmp_path: Path, where: str) -> None:
    (tmp_path / where).mkdir(exist_ok=True)
    told: list[str] = []
    assert run(tmp_path, told.append) == 2
    assert not (tmp_path / ".github").exists()


def test_migrations_without_a_configuration(tmp_path: Path) -> None:
    (tmp_path / "supabase" / "migrations").mkdir(parents=True)
    with pytest.raises(ProjectError, match=r"has no config\.toml.*supabase init"):
        local_keys(tmp_path)
