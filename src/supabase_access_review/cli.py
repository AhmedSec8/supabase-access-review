"""The command line. Ends with 0 if nothing is in the way, 1 if something has to be repaired, 3 if not everything could be decided, and 2 for a problem."""

from __future__ import annotations

import argparse
import signal
import sys
import traceback
import webbrowser
from contextlib import suppress
from pathlib import Path

import httpx
import psycopg
import yaml
from pydantic import ValidationError

from . import __version__, comment, demo, init, site
from .draft import beginning, draft, wide_open
from .policy import PolicyError, load, read_text
from .project import Project, ProjectError, keys_from_environment, local_keys
from .record import Result
from .report import LANGUAGES, Language, render
from .review import Review

ENDS = {"ready": 0, "hold": 1, "unclear": 3}


UNDECIDED = {
    "blocked": "something else was in the way, such as a value that does not fit. add_with and change_to can name another one",
    "never_works": "it does not work for anybody, not even with full rights",
    "same_value": "name another value under change_to",
    "not_given": "write what somebody would send, under add_with",
}


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def connected(folder: Path | None) -> Project:
    """The project named in the environment, or the one that runs on this computer for the folder."""
    keys = keys_from_environment() if folder is None else None
    return Project(keys or local_keys(folder or Path.cwd()))


def previous(file: Path | None) -> Result | None:
    if file is None:
        return None
    try:
        return Result.model_validate_json(read_text(file))
    except ValidationError:
        raise PolicyError(f"{file} is not the results.json of an earlier review") from None


def write(folder: Path, result: Result, languages: tuple[Language, ...], before: Result | None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    last = folder / "results.json"
    if last.exists():
        last.replace(folder / "results.before.json")
    last.write_text(result.text(), "utf-8")
    (folder / "report.html").write_text(render(result, languages, before), "utf-8")


def last_one(folder: Path, title: str) -> Result | None:
    """The review of the same app that was written into this folder before. The new report says what has changed since."""
    if folder.exists() and not folder.is_dir():
        raise PolicyError(f"{folder} is a file. Name a folder with --output")
    file = folder / "results.json"
    if not file.exists():
        return None
    try:
        found = previous(file)
    except PolicyError:
        return None
    return found if found and str(found.policy.title) == title else None


def review(options: argparse.Namespace) -> int:
    policy, sha256 = load(options.policy)
    before = previous(options.before) or last_one(options.output, str(policy.title))
    searched = site.search(options.site) if options.site else None
    project = connected(options.project)
    try:
        strength = project.keys.local if options.strength is None else options.strength
        result = Review(project, policy, sha256, strength=strength, say=say).run()
    finally:
        project.close()
    if searched:
        result.site = searched
        if finding := site.finding_of(searched):
            result.findings.insert(0, finding)
    languages: tuple[Language, ...] = (options.language,) if options.language else LANGUAGES
    write(options.output, result, languages, before)
    words = {
        "ready": "Nothing in the way, within what was checked.",
        "hold": "Something has to be repaired before launch.",
        "unclear": "Nothing open was found, but not everything could be judged.",
    }
    print(f"\n{words[result.verdict]}")
    for finding in result.findings:
        who = ", ".join(dict.fromkeys(act.who.replace("_", " ") for act in finding.acts))
        print(f"  {finding.severity.value:9} {finding.thing}" + (f"  ({finding.direction.replace('_', ' ')}: {who})" if who else ""))
    print(f"  {len(result.cells)} checks, {len(result.unclear)} undecided, {result.seconds:.0f} seconds")
    if result.rules is not None:
        print(f"  noticed {sum(rule.noticed for rule in result.rules)} of {len(result.rules)} protections that were taken away for a test")
    for task, why in list(dict.fromkeys((cell.task, cell.why) for cell in result.unclear))[:12]:
        print(f"  undecided: {task.partition('.')[2]} ({UNDECIDED[why]})")
    for one in result.not_judged:
        print(f"  not in {options.policy.name}: {one.kind} {one.thing}")
    if result.left_behind:
        print(f"  not as it was before: {'; '.join(result.left_behind)}")
    report = options.output / "report.html"
    print(f"\nReport: {report}")
    if options.open:
        webbrowser.open(report.resolve().as_uri())
    return ENDS[result.verdict]


def draw(options: argparse.Namespace) -> int:
    start = beginning(read_text(options.start), options.start.name) if options.start else None
    if options.output.exists() and not options.replace:
        raise PolicyError(f"{options.output} is there already. Name another file with --output, or use --replace")
    project = connected(options.project)
    try:
        text = draft(project, options.title, start, say)
    finally:
        project.close()
    options.output.write_text(text, "utf-8")
    print(f"{options.output} says what works today. Go through it line by line, and correct it to what should work.")
    for whom, tables in wide_open(yaml.safe_load(text)["tables"] or {}).items():
        print(f"\nOpen today to {whom}. Look at these first:")
        for name, actions in tables.items():
            print(f"  {name}: {', '.join(actions)}")
    return 0


def begin(options: argparse.Namespace) -> int:
    """The workflow for GitHub, and a first table of permissions if Supabase runs here."""

    def draw(folder: Path, target: Path) -> None:
        project = Project(local_keys(folder))
        try:
            text = draft(project, options.title, None, say)
        finally:
            project.close()
        target.write_text(text, "utf-8")

    return init.run(options.folder, say, draw)


def again(options: argparse.Namespace) -> int:
    """A report in another language, or beside an earlier one, without trying anything."""
    result = previous(options.results)
    assert result is not None
    languages: tuple[Language, ...] = (options.language,) if options.language else LANGUAGES
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(render(result, languages, previous(options.before)), "utf-8")
    print(f"Report: {options.output}")
    return 0


def remark(options: argparse.Namespace) -> int:
    """The comment for a pull request, from the results of its review and of the base branch."""
    result = previous(options.results)
    assert result is not None
    languages: tuple[Language, ...] = (options.language,) if options.language else LANGUAGES
    options.output.write_text(comment.written(result, previous(options.before), languages), "utf-8")
    print(f"Comment: {options.output}")
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="supabase-access-review", description="Who can reach what in a Supabase app: people, other companies, and assistants.")
    top.add_argument("--version", action="version", version=f"supabase-access-review {__version__}")
    commands = top.add_subparsers(dest="command", required=True, metavar="command")
    project_help = "folder with the supabase/ directory of a project that runs on this computer. Without it, the environment is asked first: SUPABASE_URL, ..."

    one = commands.add_parser("review", help="try everything in the table of permissions, and write a report")
    one.add_argument("--policy", type=Path, default=Path("access.yaml"), help="the table of permissions (access.yaml)")
    one.add_argument("--project", type=Path, help=project_help)
    one.add_argument("--output", type=Path, default=Path("access-report"), help="folder for report.html and results.json (access-report)")
    one.add_argument("--language", choices=LANGUAGES, help="only this language. Without it the reader can switch")
    one.add_argument("--before", type=Path, help="results.json of an earlier review, to show what has been repaired. Without it, the one in the output folder")
    one.add_argument("--site", type=Path, help="folder with the finished pages of the app, to look for a secret key in them")
    one.add_argument(
        "--strength",
        action=argparse.BooleanOptionalAction,
        help="measure how much the review would notice, by taking each rule away in a transaction that is rolled back. "
        "This locks one table after the other for a moment, so it is done without asking only for a project on this computer",
    )
    one.add_argument("--open", action="store_true", help="open the report in a browser")
    one.set_defaults(run=review)

    two = commands.add_parser("draft", help="write a first table of permissions out of the database, with what works today")
    two.add_argument("--project", type=Path, help=project_help)
    two.add_argument("--output", type=Path, default=Path("access.yaml"), help="the file to write (access.yaml)")
    two.add_argument("--title", default="My app", help="the name of the app, for the report")
    two.add_argument("--start", type=Path, help="a file with roles and setup, if the database alone does not tell how companies are added, or with authorization")
    two.add_argument("--replace", action="store_true", help="write over a file that is there")
    two.set_defaults(run=draw)

    begin_one = commands.add_parser("init", help="write the workflow that reviews every pull request on GitHub, and a first access.yaml if Supabase runs here")
    begin_one.add_argument("--folder", type=Path, default=Path(), help="the repository of the app (this folder)")
    begin_one.add_argument("--title", default="My app", help="the name of the app, for the report")
    begin_one.set_defaults(run=begin)

    three = commands.add_parser("report", help="write a report again from its results.json")
    three.add_argument("results", type=Path)
    three.add_argument("--output", type=Path, default=Path("report.html"))
    three.add_argument("--language", choices=LANGUAGES)
    three.add_argument("--before", type=Path)
    three.set_defaults(run=again)

    five = commands.add_parser("comment", help="write the comment for a pull request: what it opens and closes, against the review of the base branch")
    five.add_argument("results", type=Path, help="results.json of the review of the pull request")
    five.add_argument("--before", type=Path, help="results.json of the review of the base branch. Without it, the comment says that there is none")
    five.add_argument("--output", type=Path, default=Path("comment.md"))
    five.add_argument("--language", choices=LANGUAGES, help="only this language. Without it English, and Arabic folded away under it")
    five.set_defaults(run=remark)

    four = commands.add_parser("demo", help="start the invoice desk, a small app with an assistant, and review it")
    four.add_argument("--folder", type=Path, default=Path("invoice-desk"), help="where to put it (invoice-desk)")
    four.add_argument("--port", type=int, default=3000, help="for the page (3000)")
    four.add_argument("--stop", action="store_true", help="stop it and throw its data away")
    four.add_argument("--open", action="store_true", help="open the page in a browser")
    four.set_defaults(run=lambda options: demo.run(options.folder, options.port, stop=options.stop, show=options.open, say=say))
    return top


def where_it_was(problem: BaseException) -> str:
    last = traceback.extract_tb(problem.__traceback__)[-1]
    return f"{Path(last.filename).name}:{last.lineno}"


def main(arguments: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    options = parser().parse_args(arguments)
    with suppress(ValueError):  # not in the main thread
        for ends in ("SIGTERM", "SIGHUP"):  # also if the window is closed, it cleans up as with Ctrl+C
            if hasattr(signal, ends):
                signal.signal(getattr(signal, ends), signal.default_int_handler)
    try:
        return int(options.run(options))
    except (PolicyError, ProjectError, OSError) as problem:
        say(f"\n{problem}")
    except httpx.HTTPError as problem:
        say(f"\nThe project does not answer: {type(problem).__name__}. Is it running?")
    except psycopg.Error as problem:
        say(f"\nThe database refused something the review needs: {str(problem).splitlines()[0]}")
    except KeyboardInterrupt:
        say("\nStopped")
    except Exception as problem:  # never with the code that means "repair something"
        say(f"\nThis should not happen: {type(problem).__name__} at {where_it_was(problem)}. Please tell: https://github.com/AhmedSec8/supabase-access-review/issues")
    return 2


if __name__ == "__main__":
    sys.exit(main())
