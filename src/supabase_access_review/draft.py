"""
A first version of the table of permissions, out of the database itself.

How companies, people and roles belong together is read from the keys between the tables. Then everything is tried as everybody,
and what works today is written down. That is not what should work. A person has to go through it, line by line.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import psycopg
import yaml

from .attempts import Result as Tried
from .attempts import Task, Tries
from .policy import SELF, PlainLoader, Policy, PolicyError, Sessions, Setup, Table, Words, has_place, read
from .project import Project, ProjectError, undisturbed
from .review import tasks
from .rows import quoted
from .stage import Stage

ROLE_LIKE = re.compile(r"(^|_)(role|type|level|kind)$")
USERS = "auth.users"


@dataclass
class Field:
    name: str
    type: str
    needed: bool
    """Without a value, a default or a trigger that is known, a row cannot be added."""
    points_to: str | None = None
    choices: list[str] = field(default_factory=list)
    alone: bool = False
    """Part of a unique index, so that a second row needs another value."""
    key: bool = False
    """The whole primary key."""


@dataclass
class Team:
    members: str
    companies: str
    company_column: str
    person_column: str
    role_column: str | None
    role_type: str | None
    roles: list[str]


@dataclass
class Given:
    """The table that gives people a role in the whole app, as in many apps without companies."""

    table: str
    person_column: str
    role_column: str
    role_type: str | None
    roles: list[str]


def fields(db: psycopg.Connection[Any], table: str) -> list[Field]:
    rows = db.execute(
        """
        select a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull and not a.atthasdef and a.attidentity = '' and a.attgenerated = '',
               (select n.nspname || '.' || f.relname from pg_constraint c join pg_class f on f.oid = c.confrelid join pg_namespace n on n.oid = f.relnamespace
                where c.conrelid = a.attrelid and c.contype = 'f' and c.conkey = array[a.attnum] limit 1),
               coalesce((select array_agg(e.enumlabel::text order by e.enumsortorder) from pg_enum e where e.enumtypid = a.atttypid), '{}'),
               coalesce((select string_agg(pg_get_constraintdef(c.oid), ' ') from pg_constraint c
                         where c.conrelid = a.attrelid and c.contype = 'c' and c.conkey = array[a.attnum]), ''),
               exists (select from pg_index i where i.indrelid = a.attrelid and i.indisunique and a.attnum = any (i.indkey)),
               exists (select from pg_index i where i.indrelid = a.attrelid and i.indisprimary and i.indnkeyatts = 1 and a.attnum = any (i.indkey))
        from pg_attribute a where a.attrelid = to_regclass(%s) and a.attnum > 0 and not a.attisdropped order by a.attnum
        """,
        [quoted(table)],
    ).fetchall()
    found = []
    for name, kind, needed, points_to, labels, checks, alone, key in rows:
        listed = re.findall(r"'((?:[^']|'')*)'::", checks) if re.search(r"= ANY|= '", checks) else []
        found.append(Field(name, kind, needed, points_to, list(labels) or [one.replace("''", "'") for one in dict.fromkeys(listed)], alone, key))
    return found


def every_table(db: psycopg.Connection[Any]) -> list[str]:
    """The app's own tables that somebody with the public key may ask for anything."""
    rows = db.execute(
        "select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
        "where c.relkind in ('r', 'p') and n.nspname !~ '^(pg_|auth$|storage$|realtime$|vault$|extensions$|graphql|supabase_|information_schema|net$|cron$|pgsodium)' "
        "and exists (select from pg_index i where i.indrelid = c.oid and i.indisprimary) "
        "and (has_table_privilege('authenticated', c.oid, 'delete') or has_any_column_privilege('authenticated', c.oid, 'select, insert, update')) order by 1"
    ).fetchall()
    return [table for (table,) in rows]


def team_of(shapes: dict[str, list[Field]]) -> Team | None:
    """The table that says who belongs to which company: it points to the accounts and to one other table, and has a role."""
    best: tuple[int, Team] | None = None
    for table, columns in shapes.items():
        people = [one for one in columns if one.points_to == USERS]
        others = [one for one in columns if one.points_to and one.points_to != USERS and one.points_to in shapes and one.points_to != table]
        for person in people:
            for company in others:
                role = next((one for one in columns if ROLE_LIKE.search(one.name)), None)
                score = 4 * bool(role and role.choices) + 2 * bool(role) + bool(re.search(r"member|team|user|staff|people", table)) - max(0, len(columns) - 8)
                if score < 2:
                    continue
                enum, choices = (enum_of(role), role.choices) if role else (None, [])
                team = Team(table, str(company.points_to), company.name, person.name, role.name if role else None, enum, choices)
                if best is None or score > best[0]:
                    best = (score, team)
    return best[1] if best else None


def given_roles(shapes: dict[str, list[Field]]) -> Given | None:
    for table, columns in shapes.items():
        person = next((one for one in columns if one.points_to == USERS), None)
        role = next((one for one in columns if ROLE_LIKE.search(one.name) and len(one.choices) > 1), None)
        if person and role and re.search(r"role|member|staff|admin", table):
            return Given(table, person.name, role.name, enum_of(role), role.choices)
    return None


def enum_of(role: Field) -> str | None:
    return None if role.type.startswith(("text", "character")) else role.type


def value_for(one: Field, team: Team | None, known: dict[str, str]) -> Any:
    """Something that such a column accepts, as far as the database tells."""
    if one.points_to == USERS:
        return "{person}"
    if team and one.points_to == team.companies:
        return "{company}"
    if one.points_to:
        return "{" + known.get(one.points_to, one.points_to) + "}"
    if one.choices:
        return one.choices[0]
    kind = one.type
    if kind.startswith(("text", "character")):
        return "{mark}"
    if kind in ("integer", "bigint", "smallint", "numeric", "real", "double precision") or kind.startswith("numeric"):
        return 1
    if kind == "boolean":
        return False
    if kind.startswith(("timestamp", "date")):
        return "2026-01-02"
    return {} if kind in ("json", "jsonb") else "{company}" if kind == "uuid" else "{mark}"


def setup_of(team: Team, shapes: dict[str, list[Field]]) -> Setup:
    def insert(table: str, values: dict[str, str]) -> str:
        return f"insert into {table} ({', '.join(values)}) values ({', '.join(values.values())})"

    def sql(value: Any) -> str:
        return value if isinstance(value, str) and value.startswith("{") else "'" + str(value).replace("'", "''") + "'"

    company = {one.name: sql(value_for(one, None, {})) for one in shapes[team.companies] if one.needed}
    if not any(value == "{mark}" for value in company.values()):
        text = next((one.name for one in shapes[team.companies] if one.type.startswith(("text", "character")) and not one.choices), None)
        company |= {text: "{mark}"} if text else {}
    join = {team.company_column: "{company}", team.person_column: "{person}"}
    if team.role_column:
        join[team.role_column] = "{role}" + (f"::{team.role_type}" if team.role_type else "")
    join |= {one.name: sql(value_for(one, team, {})) for one in shapes[team.members] if one.needed and one.name not in join}
    return Setup(
        company=insert(team.companies, company) + " returning id",
        join=insert(team.members, join) + " on conflict do nothing",
        leave=f"delete from {team.members} where {team.company_column} = {{company}} and {team.person_column} = {{person}}",
        clean=f"delete from {team.companies} where id = {{company}}",
    )


def setup_for(given: Given, columns: list[Field]) -> Setup:
    """Without companies, joining only means to get the role, and leaving to lose it."""
    role = "{role}" + (f"::{given.role_type}" if given.role_type else "")
    names, values = [given.person_column, given.role_column], ["{person}", role]
    for one in columns:
        if one.needed and one.name not in names:
            names.append(one.name)
            values.append("{mark}")
    return Setup(
        join=f"insert into {given.table} ({', '.join(names)}) values ({', '.join(values)}) on conflict do nothing",
        leave=f"delete from {given.table} where {given.person_column} = {{person}} and {given.role_column} = {role}",
    )


def in_order(shapes: dict[str, list[Field]]) -> list[str]:
    """Tables that others point to come first, because their examples are needed."""
    found: list[str] = []

    def add(table: str, way: tuple[str, ...]) -> None:
        if table in found or table in way or table not in shapes:
            return
        for one in shapes[table]:
            if one.points_to:
                add(one.points_to, (*way, table))
        found.append(table)

    for table in shapes:
        add(table, ())
    return found


@dataclass
class Beginning:
    """What a person has written already: who allowed it, or also the roles and how companies are added."""

    authorization: Words | None = None
    policy: Policy | None = None


def beginning(text: str, name: str) -> Beginning:
    given = yaml.load(text, PlainLoader)  # noqa: S506 - a safe loader
    if not isinstance(given, dict) or not ({"roles", "setup"} <= given.keys() or "authorization" in given):
        raise PolicyError(f'{name}: write at least "roles" and "setup", or "authorization"')
    kept = {key: value for key, value in given.items() if key in ("format", "title", "authorization", "roles", "setup", "schemas")}
    blank = {"format": 1, "title": {"en": "Draft"}, "roles": {"user": {"en": "User"}}, **kept, "tables": {"public.none": {"row": {"id": "{company}"}}}}
    whole = read(yaml.safe_dump(blank, allow_unicode=True, sort_keys=False), name)
    return Beginning(whole.authorization, whole.model_copy(update={"tables": {}}) if {"roles", "setup"} <= given.keys() else None)


def structure(project: Project, title: str, given: Policy | None = None) -> tuple[Policy, dict[str, str], dict[str, Table]]:
    """
    Everything but the permissions, then the tables for which no example could be added, with the reason, and at last another way
    for tables whose row may be there already or not.
    """
    db = project.db
    shapes = {table: fields(db, table) for table in every_table(db)}
    if not shapes:
        raise ProjectError("The project has no tables that the app could ask. Are the migrations applied?")
    team = team_of(shapes)
    alone = None if team or given else given_roles(shapes)
    roles = list(given.roles) if given else team.roles if team and team.roles else alone.roles if alone else ["user"]
    names = {re.sub(r"\W+", "_", role).lower(): role for role in roles}
    if any(label != role for label, role in names.items()):
        raise ProjectError(f"The names of the roles ({', '.join(roles)}) are not plain small letters. Write the policy by hand, with these names in setup.join")
    setup = given.setup if given else setup_of(team, shapes) if team else setup_for(alone, shapes[alone.table]) if alone else Setup()
    tables: dict[str, Table] = {}
    skipped: dict[str, str] = {}
    others: dict[str, Table] = {}
    for table in in_order(shapes):
        columns = shapes[table]
        if team and table == team.companies:
            text = next((one.name for one in columns if one.type.startswith(("text", "character")) and not one.choices), None)
            values = {one.name: value_for(one, None, {}) for one in columns if one.needed or one.name == text}
            tables[table] = Table(company="id", row={"id": "{company}"}, add_with=values if any(map(has_place, values.values())) else None)
            continue
        if team and table == team.members:
            row = {team.company_column: "{company}", team.person_column: "{" + roles[-1] + "}"}
            values = {one.name: value_for(one, team, {}) for one in columns if one.needed} | row | ({team.role_column: roles[0]} if team.role_column else {})
            tables[table] = Table(company=team.company_column, row=row, add_with=values)
            continue
        company = next((one.name for one in columns if team and one.points_to == team.companies), None)
        person = next((one.name for one in columns if one.points_to == USERS), None)
        marked = next((one.name for one in columns if one.type.startswith(("text", "character")) and not one.choices), None)
        example = {one.name: value_for(one, team, {}) for one in columns if one.needed or one.name in (company, person, marked)}
        if given and given.setup.company and not team:
            example = {}
        missing = [one.points_to for one in columns if one.name in example and one.points_to and one.points_to not in (USERS, team.companies if team else "", *tables)]
        if missing or not example:
            skipped[table] = f"needs a row of {missing[0]}" if missing else "no column to fill"
            continue
        tables[table] = Table(company=company, belongs_to=roles[-1] if person else None, example=example)
        if alone and table == alone.table:
            most = {alone.person_column: "{person}", alone.role_column: roles[0]}
            tables[table] = Table(belongs_to=roles[-1], row={alone.person_column: "{person}"}, add_with=most)
        elif any(one.key and one.points_to == USERS for one in columns):  # such as a profile, which the app often makes by itself
            others[table] = tables[table]
            tables[table] = Table(company=company, belongs_to=roles[-1], row={str(person): "{person}"}, add_with=example)
    if given:
        return given.model_copy(update={"tables": tables}), skipped, others
    policy = Policy(format=1, title=Words(en=title), roles={role: Words(en=role.capitalize()) for role in roles}, setup=setup, tables=tables)
    return policy, skipped, others


def draft(project: Project, title: str, given: Beginning | None = None, say: Callable[[str], None] = lambda _: None) -> str:
    given = given or Beginning()
    if not project.keys.local and given.authorization is None:
        raise ProjectError('This project is not on this computer. Write who allowed this, for what and until when, under "authorization" into a file, and pass it with --start')
    policy, skipped, others = structure(project, title, given.policy)
    policy = policy.model_copy(update={"authorization": given.authorization})
    stubs: dict[str, Table] = {}
    while True:  # an example that the database does not accept leaves its table out, and the others are tried without it
        stage = Stage(project, policy, may_touch_rules=project.keys.local)
        ready = False
        try:
            say("Adding examples")
            stage.prepare()
            ready = True
            policy = stage.policy = policy.model_copy(update={"tables": {name: sendable(project.db, name, table) for name, table in policy.tables.items()}})
            say("Trying what works today")
            # With "self" for everybody a row in one's own name is only tried by people from outside, where it would be a hole.
            stage.policy = policy.model_copy(update={"tables": {name: table.model_copy(update={"add": [SELF]}) for name, table in policy.tables.items()}})
            tables = {name: measured(stage, name, table) for name, table in policy.tables.items()}
            sessions = Sessions(signed_out="ends" if signing_out_ends(stage, tables) else "expires")
            break
        except ProjectError as problem:
            told = re.match(r"tables\.([\w.]+): (.*)", str(problem), re.DOTALL)
            if ready:
                raise
            if told is None or told[1] not in policy.tables:
                raise ProjectError(f"{problem}\nWrite how a company and its people are added into a file, under roles and setup, and pass it with --start") from None
            if told[1] in others:
                policy = policy.model_copy(update={"tables": {**policy.tables, told[1]: others.pop(told[1])}})
                continue
            skipped[told[1]] = told[2]
            stubs[told[1]] = policy.tables[told[1]]
            left = {name: table for name, table in policy.tables.items() if name != told[1] and "{" + told[1] + "}" not in (table.example or {}).values()}
            stubs |= {name: policy.tables[name] for name in policy.tables if name not in left}
            skipped |= {name: f"needs a row of {told[1]}" for name in policy.tables if name not in left and name not in skipped}
            policy = policy.model_copy(update={"tables": left})
        finally:
            with undisturbed(say):
                stage.clean()
    return written(policy.model_copy(update={"tables": tables, "sessions": sessions}), skipped, stubs, stage.left_behind, callable_things(project.db))


def callable_things(db: psycopg.Connection[Any]) -> list[str]:
    """What people can use besides tables, and what the draft cannot write by itself."""
    functions = db.execute(
        "select n.nspname || '.' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')' from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
        "where n.nspname = 'public' and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype and has_function_privilege('authenticated', p.oid, 'execute') "
        "and not exists (select from pg_depend d where d.objid = p.oid and d.deptype = 'e') order by 1"
    ).fetchall()
    views = db.execute(
        "select 'view ' || n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relkind in ('v', 'm') "
        "and has_any_column_privilege('authenticated', c.oid, 'select') order by 1"
    ).fetchall()
    buckets = db.execute("select 'bucket ' || id || case when public then ' (public)' else '' end from storage.buckets order by 1").fetchall()
    return [one for (one,) in [*views, *functions, *buckets]]


def signing_out_ends(stage: Stage, tables: dict[str, Table]) -> bool:
    """Whether a token from before opens nothing any more. Supabase alone lets it work until it expires."""
    role = next(iter(stage.policy.roles))
    old = stage.again(stage.one.people[role], "signed_out")
    stage.project.sign_out(old)
    readable = [Task("table", name, "read") for name, table in tables.items() if {role, SELF} & set(table.read)]
    return bool(readable) and all(Tries(stage).database(old, task).result is not Tried.DONE for task in readable)


def sendable(db: psycopg.Connection[Any], name: str, table: Table) -> Table:
    """The example has values that only the database may write. What a person sends to add a row leaves them out."""
    if table.example is None:
        return table
    may = {column for column in table.example if (db.execute("select has_column_privilege('authenticated', %s, %s, 'insert')", [quoted(name), column]).fetchone() or [False])[0]}
    sent = {key: value for key, value in table.example.items() if key in may or not may}
    for one in fields(db, name):  # a second row beside the example
        if one.alone and one.name in sent and not one.points_to:
            value = sent[one.name]
            sent[one.name] = one.choices[-1] if one.choices else value + 1 if type(value) is int else f"{value}-2" if value == "{mark}" else value
    return table if sent == table.example else table.model_copy(update={"add_with": sent})


def measured(stage: Stage, name: str, table: Table) -> Table:
    """Who can do what in this table at the moment."""
    tries = Tries(stage)
    can: dict[tuple[str, str], list[str]] = {}
    for task in tasks(stage.policy, stage):
        if task.thing != name or task.action == "move" or (task.action == "add" and table.example is None and table.add_with is None):
            continue
        for caller in stage.callers.values():
            if tries.database(caller, task).result is Tried.DONE:
                can.setdefault((task.action, task.column or ""), []).append(caller.id)

    def who(action: str, column: str = "") -> list[str]:
        callers = can.get((action, column), [])
        if "stranger" in callers:
            return ["anyone"]
        if "newcomer" in callers:
            return ["signed_in"]
        found = []
        for role in stage.policy.roles:
            if role in callers and table.belongs_to == role and f"colleague_{role}" in stage.callers and f"colleague_{role}" not in callers:
                found.append(SELF)
            elif role in callers:
                found.append(role)
        return found

    columns = {column: who("change", column) for action, column in can if action == "change"}
    change: dict[str, list[str]] | list[str] = {column: roles for column, roles in columns.items() if roles}
    every = {str(task.column) for task in tasks(stage.policy, stage) if task.thing == name and task.action == "change"} - set(stage.shapes[name].key)
    if isinstance(change, dict) and change and set(change) == every and len({tuple(roles) for roles in change.values()}) == 1:
        change = next(iter(change.values()))
    wanted = change if isinstance(change, dict) else every
    values = json.loads(next(iter(tries.row_of(name).values())))
    limited = [one for one in fields(stage.project.db, name) if one.name in wanted and len(one.choices) > 1]
    other = {one.name: next(choice for choice in one.choices if choice != values[one.name]) for one in limited}
    table = table.model_copy(update={"change_to": other})
    return table.model_copy(update={"read": who("read"), "add": who("add") if table.example or table.add_with else [], "change": change, "remove": who("remove")})


HEAD = """\
# A first version, made from the database of the project on {date}.
#
# The permissions are what works TODAY. They are not what should work, and they were not judged by anybody. Go through every line
# and correct it to what you want. Whatever differs then is what the review will find.
#
# Not in here yet: functions, files and assistants. How to write them:
# https://github.com/AhmedSec8/supabase-access-review/blob/main/docs/POLICY.md
"""


def block(data: dict[str, Any], by: int = 0) -> str:
    dumped: str = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=10_000, default_flow_style=None)
    return "".join(" " * by + line + "\n" for line in dumped.splitlines())


def indented(data: dict[str, Any], by: int = 2) -> str:
    """One line for each key, with the value in short form."""
    lines = []
    for key, value in data.items():
        short = yaml.safe_dump(value, sort_keys=False, allow_unicode=True, width=10_000, default_flow_style=True).removesuffix("...\n").strip()
        lines.append(" " * by + f"{key}: {short}\n")
    return "".join(lines)


def written(policy: Policy, skipped: dict[str, str], stubs: dict[str, Table], left_behind: list[str], others: list[str]) -> str:
    data = policy.model_dump(by_alias=True, exclude_none=True, exclude_defaults=True, mode="json")
    text = HEAD.format(date=f"{datetime.date.today():%Y-%m-%d}") + "format: 1\n"
    text += "".join(block({key: value}) for key, value in data.items() if key not in ("format", "roles", "setup", "tables"))
    text += "\nroles:\n" + indented(data["roles"]) + ("\nsetup:\n" + indented(data["setup"]) if data.get("setup") else "") + "\ntables:\n"
    for name, table in data.get("tables", {}).items():
        lines = {key: table[key] for key in ("company", "belongs_to", "example", "row") if key in table}
        always = {"read", "change", "remove"} | ({"add"} if "example" in table or "add_with" in table else set())
        lines |= {key: table.get(key) or [] for key in ("read", "add", "add_with", "change", "change_to", "remove") if key in always or key in table}
        text += f"  {name}:\n" + indented(lines, 4) + "\n"
    if skipped:
        text += "\n# These tables are open to people with an account, and no example could be added for them. Correct the example, write who may\n"
        text += "# do what, and take the # away:\n"
        for name, why in skipped.items():
            text += f"#\n#  {' '.join(why.split())}\n#  {name}:\n"
            stub = stubs[name].model_dump(exclude_none=True, exclude_defaults=True, mode="json") if name in stubs else {}
            lines = {**stub, "read": [], "add": [], "change": {}, "remove": []}
            text += "".join(f"#{line}\n" for line in indented(lines, 4).splitlines())
    if others:
        text += "\n# People can use these as well. Write who may, under functions and files, or name them under leave_out with the reason:\n"
        text += "".join(f"#   {one}\n" for one in others)
    if left_behind:
        text += "\n# Could not be removed after the trial: " + ", ".join(left_behind) + "\n"
    return text
