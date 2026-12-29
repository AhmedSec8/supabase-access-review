"""The table of permissions: who may do what, written down by a person, before anything is tried."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

SELF = "self"
"""Whoever the row belongs to."""
SIGNED_IN = "signed_in"
"""Anybody with an account, also one that was opened a minute ago."""
ANYONE = "anyone"
"""Also without signing in."""

ACTIONS = ("read", "add", "change", "remove")
SCHEMA, IDENTIFIER = r"[^.\"{}\n]+", r"[^\"{}\n]+"
PLACE = r"\{([^{}\"':,\n]+)\}"
"""Where something is filled in: {mark}, {company}, {public.invoices}, ..."""


class PolicyError(Exception):
    """The file has a mistake. The message says where, for whoever wrote it."""


class PlainLoader(yaml.SafeLoader):
    """YAML in which only true and false are true and false, and in which no line silently replaces an earlier one."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen = set()
        for key, _ in node.value:
            if key.value in seen:
                raise yaml.constructor.ConstructorError(None, None, f'"{key.value}" is there twice', key.start_mark)
            seen.add(key.value)
        return super().construct_mapping(node, deep)


PlainLoader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:bool"] for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
PlainLoader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"), list("tf"))


def has_place(value: Any) -> bool:
    """Whether something is filled in there: {mark}, {company}, {person}, ..."""
    return isinstance(value, str) and re.search(PLACE, value) is not None


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Words(Part):
    """One text in the languages of the report. A person writes each of them."""

    en: Annotated[str, Field(min_length=1)] | None = None
    ar: Annotated[str, Field(min_length=1)] | None = None

    @model_validator(mode="after")
    def any_language(self) -> Words:
        if self.en is None and self.ar is None:
            raise ValueError('a text needs "en", "ar" or both')
        return self


Who = list[str]


class Setup(Part):
    """How the review makes companies of its own. It works on these alone and removes them afterwards."""

    account: dict[str, Any] = {}
    """What a person tells the app at sign-up (user_metadata), if the usual names are not enough."""
    email: str = "{mark}@example.com"
    """The address of a person, if the app does not let everybody in."""
    company: str | None = None
    """Adds a company and returns its id. Without it every person is a company of their own, as in an app for single people."""
    join: str | None = None
    check: str | None = None
    """Whether the person has the role now, with yes or no. Some apps have a trigger that silently keeps it from being changed."""
    leave: str | None = None
    clean: str | None = None
    """Removes a company, if its table is not among [tables]."""
    forget: str | None = None
    """Removes what the app has made for a new account, such as a profile, if that keeps the account from being deleted."""


class Table(Part):
    title: Words | None = None
    company: str | None = None
    """The column with the company of a row."""
    belongs_to: str | None = None
    """The role of the person whose row the example is, for tables in which people have rows of their own."""
    example: dict[str, Any] | None = None
    """A row that the review adds to work on."""
    row: dict[str, Any] | None = None
    """Or how to find one that is there already, because adding a company or a person has made it."""
    read: Who = []
    add: Who = []
    add_with: dict[str, Any] | None = None
    """What a person sends to add a row, if it is not the same as the example."""
    change: dict[str, Who] | Who = []
    """Either who may change a row, or who may change which column. Then all other columns are closed."""
    change_to: dict[str, Any] = {}
    """New values for columns in which not everything is possible, such as a status."""
    remove: Who = []
    assistant: list[Literal["read", "add", "change", "remove"]] = []
    """What an assistant may do for somebody who may do it."""

    @model_validator(mode="after")
    def something_to_work_on(self) -> Table:
        if (self.example is None) == (self.row is None):
            raise ValueError('write either "example", a row to add, or "row", how to find one that is there')
        for name, given in (("example", self.example), ("row", self.row), ("add_with", self.add_with)):
            if given is not None and not any(has_place(value) for value in given.values()):
                raise ValueError(f'"{name}" needs a place such as "{{mark}}", "{{company}}" or "{{person}}", so that it can only be about a row of the review')
        if self.add and self.example is None and self.add_with is None:
            raise ValueError('"add" needs "add_with", what somebody sends to add a row')
        return self


class Bucket(Part):
    title: Words | None = None
    path: str
    """Where the files of a company are: "{company}/{mark}.txt"."""
    belongs_to: str | None = None
    read: Who = []
    add: Who = []
    change: Who = []
    """Who may put another file in its place."""
    remove: Who = []
    assistant: list[Literal["read", "add", "change", "remove"]] = []


class Function(Part):
    """Something that is called by name and then does or shows something. It counts as done if it did or showed it."""

    title: Words | None = None
    arguments: dict[str, Any] = Field({}, alias="with")
    call: Who = []
    shows: Annotated[str | None, BeforeValidator(lambda value: json.dumps(value) if isinstance(value, bool | int) else value)] = None
    """What an answer contains if it was given, such as "{public.invoices}". Without it, the name of the company of the review."""
    assistant: bool = False


class Assistant(Part):
    door: str | None = None
    """The address of the app's own MCP server, such as /functions/v1/assistant."""
    tools: dict[str, Function] = {}


class Sessions(Part):
    """What has to happen to a token that was given out before. Supabase alone lets it work until it expires."""

    signed_out: Literal["ends", "expires"] = "expires"
    disconnected: Literal["ends", "expires"] = "ends"
    left: Literal["ends", "expires"] = "ends"
    """The token of somebody who has lost the role. Where the role stands in the token itself, it is as good as before until it expires."""


class Policy(Part):
    format: Literal[1]
    title: Words
    authorization: Words | None = None
    """Who allowed the review, for what and until when. Needed for a project that is not on this computer."""
    schemas: list[str] = ["public"]
    """What the project offers over its API."""
    roles: Annotated[dict[str, Words], Field(min_length=1)]
    setup: Setup = Setup()
    tables: dict[str, Table] = {}
    files: dict[str, Bucket] = {}
    functions: dict[str, Function] = {}
    assistant: Assistant | None = None
    sessions: Sessions = Sessions()
    leave_out: dict[str, Words] = {}
    """Tables, functions and buckets that are open on purpose or judged elsewhere, each with the reason."""

    @property
    def single_people(self) -> bool:
        return self.setup.company is None

    @model_validator(mode="after")
    def consistent(self) -> Policy:
        problems = list(self._problems())
        if problems:
            raise ValueError("\n".join(problems))
        return self

    def _problems(self) -> list[str]:
        found: list[str] = []
        known = {*self.roles, SELF, SIGNED_IN, ANYONE}
        for name in self.roles:
            if name in (SELF, SIGNED_IN, ANYONE) or not re.fullmatch(r"[^\W\d][\w-]*", name):
                found.append(f'roles: "{name}" cannot be the name of a role. Use letters, digits, _ and -, and none of {SELF}, {SIGNED_IN}, {ANYONE}')

        def people(where: str, who: Who, own: str | None = None) -> None:
            for one in who:
                if one not in known:
                    found.append(f'{where}: there is no role "{one}". There is: {", ".join(self.roles)}, {SELF}, {SIGNED_IN}, {ANYONE}')
                if one == SELF and own == "":
                    found.append(f'{where}: "{SELF}" is not possible here, because a function belongs to nobody. Name the role')
                if one == SELF and own is None:
                    found.append(f'{where}: "{SELF}" needs "belongs_to", the role of the person whose row the example is')

        for name, table in self.tables.items():
            where = f"tables.{name}"
            if not re.fullmatch(f"{SCHEMA}\\.{IDENTIFIER}", name):
                found.append(f"{where}: write the schema too, such as public.{name.rpartition('.')[2] or 'invoices'}")
            if table.belongs_to is not None and table.belongs_to not in self.roles:
                found.append(f'{where}.belongs_to: there is no role "{table.belongs_to}"')
            for action in ("read", "add", "remove"):
                people(f"{where}.{action}", getattr(table, action), table.belongs_to)
            for column, who in table.change.items() if isinstance(table.change, dict) else [("", table.change)]:
                people(f"{where}.change" + (f".{column}" if column else ""), who, table.belongs_to)
        for name, bucket in self.files.items():
            if bucket.belongs_to is not None and bucket.belongs_to not in self.roles:
                found.append(f'files.{name}.belongs_to: there is no role "{bucket.belongs_to}"')
            for action in ("read", "add", "change", "remove"):
                people(f"files.{name}.{action}", getattr(bucket, action), bucket.belongs_to)
            if "{" not in bucket.path:
                found.append(f'files.{name}.path: name the folder of a company, such as "{{company}}/{{mark}}.txt"')
        for name, function in self.functions.items():
            if not re.fullmatch(f"{SCHEMA}\\.{IDENTIFIER}", name):
                found.append(f"functions.{name}: write the schema too, such as public.{name}")
            people(f"functions.{name}.call", function.call, "")
        for name in self.leave_out:
            if told := re.match(r"(\w+\.\w+)\s*\(", name):
                found.append(f"leave_out.{name}: write the name alone, {told[1]}, without what the function takes")
        if self.assistant and self.assistant.tools and not self.assistant.door:
            found.append('assistant: "tools" need a "door", the address of the MCP server')
        for name, tool in (self.assistant.tools if self.assistant else {}).items():
            people(f"assistant.tools.{name}.call", tool.call, "")
        if "{mark}" not in self.setup.email or self.setup.email.count("@") != 1:
            found.append('setup.email: write an address with the place "{mark}", such as "{mark}@example.com"')
        if self.setup.company and not self.setup.join:
            found.append('setup: "company" needs "join", or nobody belongs to it')
        made = [value for table in self.tables.values() for value in (table.row or {}).values()]
        if self.setup.company and not self.setup.clean and "{company}" not in made:
            found.append('setup: "company" needs "clean", which removes the company again: delete from … where id = {company}')
        if not self.tables and not self.files and not self.functions:
            found.append("there is nothing to check: no tables, no files and no functions")
        return found


KNOWN = sorted({field.alias or name for part in Part.__subclasses__() for name, field in part.model_fields.items()})
"""Every word that means something in the file."""


def read_text(path: Path) -> str:
    try:
        return path.read_text("utf-8")
    except OSError as problem:
        raise PolicyError(f"Cannot read {path}: {problem.strerror}") from None
    except UnicodeDecodeError:
        raise PolicyError(f"{path} is not a UTF-8 text file") from None


def load(path: Path) -> tuple[Policy, str]:
    """The policy, and the SHA-256 of the file, so that a report can name exactly the rules it was made with."""
    text = read_text(path)
    return read(text, path.name), hashlib.sha256(text.encode()).hexdigest()


def read(text: str, name: str = "access.yaml") -> Policy:
    try:
        return Policy.model_validate(yaml.load(text, PlainLoader))  # noqa: S506 - a safe loader, see above
    except yaml.YAMLError as problem:
        raise PolicyError(f"{name} is not valid YAML: {problem}") from None
    except ValidationError as problem:
        lines = []
        for error in problem.errors():
            where = ".".join(str(part) for part in error["loc"])
            if error["type"] == "extra_forbidden":
                word = str(error["loc"][-1])
                near = difflib.get_close_matches(word, KNOWN, n=1)
                lines.append(f'- {where}: "{word}" is not known here' + (f'. Do you mean "{near[0]}"?' if near else ""))
                continue
            for line in error["msg"].removeprefix("Value error, ").splitlines():
                lines.append(f"- {where}: {line}" if where else f"- {line}")
        raise PolicyError(f"{name}:\n" + "\n".join(lines)) from None
