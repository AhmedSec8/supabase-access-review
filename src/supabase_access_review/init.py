"""The workflow that reviews every change on GitHub, written into a repository, and a first table of permissions if Supabase runs here."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from . import __version__

WORKFLOW = Path(".github/workflows/access.yml")
SKIPPED = {".git", "node_modules", ".venv", "dist", "build", ".next"}

TEXT = """\
# Who can reach what in the Supabase app of this repository. Written by `supabase-access-review init`.
#
# As long as there is no {policy}, a run writes a first one and keeps it with the run, under Artifacts: access-report.
# Correct it, put it into the repository as {policy}, and from then on every pull request is reviewed against it.
# Start a run by hand under Actions, access, Run workflow.
# https://github.com/AhmedSec8/supabase-access-review
name: access

on:
  pull_request:
  push:
    branches: [main, master]
  workflow_dispatch:
    inputs:
      task:
        description: "auto: draft while there is no {policy}, and review once there is one"
        type: choice
        options: [auto, draft, review]
        default: auto

permissions:
  contents: read

jobs:
  access:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: AhmedSec8/supabase-access-review@v{version}
        with:
          task: ${{{{ inputs.task != 'auto' && inputs.task || (hashFiles('{policy}') == '' && 'draft' || 'review') }}}}
          project: {project}
          policy: {policy}
          # If your supabase/config.toml is from before version 3 of the Supabase CLI:
          # cli: 2.122.1
"""


CONFIGS = ("config.toml", "config.jsonc")
"""Version 3 of the Supabase CLI writes the second one."""


def find_project(root: Path) -> Path | None:
    """The folder with supabase/config.toml or config.jsonc: this one, or the nearest one below it."""
    if any((root / "supabase" / name).is_file() for name in CONFIGS):
        return Path()
    found = sorted(
        {config.parent.parent.relative_to(root) for name in CONFIGS for config in root.glob(f"**/supabase/{name}") if not SKIPPED & set(config.relative_to(root).parts)},
        key=lambda one: (len(one.parts), str(one)),
    )
    return found[0] if found else None


def workflow(project: Path, policy: str = "access.yaml", version: str = __version__) -> str:
    return TEXT.format(project=project.as_posix() or ".", policy=policy, version=version)


def run(root: Path, say: Callable[[str], None], draw: Callable[[Path, Path], None] | None = None) -> int:
    """
    Writes the workflow, but never over a file that is there, and a first access.yaml if a Supabase of this project runs and there is none.
    `draw` writes a draft for the project into the file, and fails if no Supabase runs.
    """
    project = find_project(root)
    if project is None:
        say(f"No supabase/config.toml in {root.resolve()} or below it. Run it in the repository of your app, or create one there with: supabase init")
        return 2
    target = root / WORKFLOW
    if target.exists():
        say(f"{WORKFLOW} is there already, and stays as it is")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(workflow(project), "utf-8")
        print(f"Written: {WORKFLOW}. Put it into the repository, and GitHub runs it on every pull request")
    policy = root / "access.yaml"
    if policy.exists():
        say("access.yaml is there already, and stays as it is")
    elif draw is not None:
        try:
            draw(root / project, policy)
        except Exception as problem:  # whatever stops the draft here, the workflow can make one
            say(f"No first access.yaml here ({str(problem).splitlines()[0] if str(problem) else type(problem).__name__}). The workflow writes one on GitHub")
        else:
            print("Written: access.yaml, with what works today. Go through it line by line, and correct it to what should work")
    return 0
