"""The parts of action.yml that decide something by themselves."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ACTION = Path(__file__).parent.parent / "action.yml"


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed")
def test_only_runs_of_the_repository_itself_are_the_base_of_a_comment() -> None:
    """For GitHub, a pull request from the branch "main" of a fork is a run of "main" too. Its result must not hide what the next change opens."""
    steps = yaml.safe_load(ACTION.read_text("utf-8"))["runs"]["steps"]
    script = next(step["run"] for step in steps if step.get("name") == "Comment")
    found = re.search(r'--jq "(\.workflow_runs(?:[^"\\]|\\.)*)"', script)
    assert found
    program = found[1].replace('\\"', '"').replace("$REPOSITORY", "me/app")

    def run(number: int, event: str, repository: str) -> dict[str, object]:
        return {"id": number, "event": event, "head_branch": "main", "head_repository": {"full_name": repository}}

    runs = [run(1, "pull_request", "stranger/app"), run(2, "pull_request", "me/app"), run(3, "push", "me/app"), run(4, "workflow_dispatch", "me/app")]
    runs.append({"id": 5, "event": "pull_request", "head_branch": "main", "head_repository": None})  # the fork has been deleted
    done = subprocess.run(["jq", program], input=json.dumps({"workflow_runs": runs}), text=True, capture_output=True, check=True)
    assert done.stdout.split() == ["3", "4"]
