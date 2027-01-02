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
from dataclasses import dataclass
from typing import Any

import psycopg
import yaml

from .attempts import Result as Tried
from .attempts import Task, Tries, expected
from .guess import (
    OPEN,
    above_company,
    accepted,
    another,
    fields,
    from_a_list,
    given_roles,
    highest,
    in_order,
    link_companies,
    open_tables,
    roles_in_token,
    row_of_company,
    setup_for,
    setup_in_token,
    setup_of,
    tables_of,
    team_by_hand,
    team_of,
    value_for,
    whose,
    with_parents,
)
from .policy import ANYONE, SELF, SIGNED_IN, PlainLoader, Policy, PolicyError, Sessions, Setup, Table, Words, has_place, read
from .project import Caller, Project, ProjectError, undisturbed
from .review import tasks
from .rows import ACCOUNTS, NOT_OURS, quoted
from .stage import Stage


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
    shapes = tables_of(db)
    schemas = given.schemas if given else offered(project)
    if given:
        team = team_by_hand(shapes, given.setup) if given.setup.company else None
        team = (team_of(db, shapes) or team) if team else None
    else:
        team = team_of(db, shapes)
    if team:
        link_companies(shapes, team)
    behind = db.execute(f"select array_agg(nspname::text) from pg_namespace where nspname !~ '{NOT_OURS}'").fetchone()
    # Some apps offer nothing but functions. Then their tables are tried in the database.
    wanted = with_parents(db, shapes, open_tables(db, schemas) or open_tables(db, behind[0] if behind else []))
    if not wanted & set(shapes):
        raise ProjectError("The project has no tables that the app could ask. Are the migrations applied?")
    alone = None if team or given else given_roles(db, shapes)
    token = None if team or alone or given else roles_in_token(db)
    written = team.roles if team else alone.roles if alone else token[1] if token else []
    labels = {role: label_of(role) for role in written} or {"user": "user"}
    roles = list(given.roles) if given else list(dict.fromkeys(labels.values()))
    last = roles[-1]
    setup = given.setup if given else setup_of(db, team, shapes) if team else setup_for(alone, shapes[alone.table]) if alone else setup_in_token(token[0]) if token else Setup()
    if setup.join and not given:
        setup = setup.model_copy(update={part: text and with_names(text, labels) for part in ("join", "check", "leave") for text in [getattr(setup, part)]})
    above = above_company(db, team, shapes) if team and not given else None
    tables: dict[str, Table] = {}
    skipped: dict[str, str] = {}
    others: dict[str, Table] = {}
    for table in in_order(shapes):
        if table not in wanted:
            continue
        columns = shapes[table]
        key = next((one.name for one in columns if one.key), None)
        if team and table == team.companies and key:
            values = row_of_company(db, team, shapes)
            tables[table] = Table(company=key, row={key: "{company}"}, add_with=values if any(map(has_place, values.values())) else None)
            continue
        if above and table == above[0].points_to:
            _, values, text = above
            tables[table] = Table(row={text: "{mark}"}, add_with=values)
            continue
        if team and table == team.members:
            row = {team.person.name: "{" + last + "}"} | ({} if team.person.by_itself else {team.company.name: "{company}"})
            joining = {team.company.name: "{company}", team.person.name: "{person}"} | ({team.role.name: highest(team.role)} if team.role else {})
            values = {one.name: value_for(one, team) for one in columns if one.needed} | joining
            tables[table] = Table(company=team.company.name, belongs_to=last, row=row, add_with=values)
            continue
        if (alone and table == alone.table) or (team and team.given and team.given.table == table):
            by = alone or team.given  # type: ignore[union-attr]
            assert by is not None
            most = {one.name: value_for(one, team) for one in columns if one.needed} | {by.person.name: "{person}", by.role.name: highest(by.role)}
            tables[table] = Table(belongs_to=label_of(by.role.choices[-1]), row={by.person.name: "{person}"}, add_with=most)
            continue
        company = next((one.name for one in columns if team and one.points_to == team.companies), None)
        person = whose(columns)
        marked = next((one.name for one in columns if one.is_text and not one.choices and not one.points_to and one.fits and has_place(one.fits[0])), None)
        example = {one.name: value_for(one, team) for one in columns if one.needed or one.name in (company, person, marked)}
        if not any(map(has_place, example.values())):  # without any text a number has to do
            numbers = [one.name for one in columns if one.base in ("integer", "bigint", "numeric") and one.writable and not (one.key or one.points_to or one.choices)]
            number = next(iter(numbers), None)
            example |= {number: "{number}"} if number else {}
        known = {ACCOUNTS, *([team.companies] if team else []), *tables}
        missing = []
        for one in columns:
            if one.name in example and one.points_to and one.points_to not in known:
                example[one.name] = from_a_list(db, one.points_to)
                missing += [one.points_to] if example[one.name] is None else []
        if missing or not any(map(has_place, example.values())):
            skipped[table] = f"needs a row of {missing[0]}" if missing else "no column in which a row of the review could be recognised"
            continue
        hangs_on = any(one.points_to in tables and tables[str(one.points_to)].belongs_to for one in columns if one.name in example)  # such as a line of an order
        example = accepted(db, table, columns, example, team, tables)
        person = person or whose(columns, example)
        tables[table] = Table(company=company, belongs_to=last if person or hangs_on else None, example=example)
        if any(one.name == person and one.by_itself for one in columns):  # such as a profile, which the app often makes by itself
            others[table] = tables[table]
            tables[table] = Table(company=company, belongs_to=last, row={str(person): "{person}"}, add_with=example)
        elif person:  # or the use of today, which a trigger has begun to count
            others[table] = Table(company=company, belongs_to=last, row={person: "{person}"}, add_with=example)
    if given:
        return given.model_copy(update={"tables": tables}), skipped, others
    policy = Policy(format=1, title=Words(en=title), roles={role: Words(en=role.replace("_", " ").capitalize()) for role in roles}, setup=setup, tables=tables, schemas=schemas)
    return policy, skipped, others


def offered(project: Project) -> list[str]:
    """The schemas that the API answers for. It is asked for a table that is not there, and says which part of that it does not know."""
    rows = project.db.execute(f"select nspname from pg_namespace where nspname !~ '{NOT_OURS}' order by nspname <> 'public', nspname").fetchall()
    ask = {schema: project.ask(Caller("stranger", "stranger"), "GET", "/rest/v1/access_review", headers={"Accept-Profile": schema}) for (schema,) in rows}
    return [schema for schema, answer in ask.items() if answer.status_code != 406] or ["public"]


def label_of(role: str) -> str:
    """The name of a role in the file. The database may write it with spaces."""
    label = re.sub(r"[^\w-]+", "_", role).strip("_-")
    return label if re.match(r"[^\W\d]", label) else f"role_{label}"


def with_names(text: str, labels: dict[str, str]) -> str:
    """Where the file has another name for a role than the database, the SQL says which one is meant."""
    different = {label: role for role, label in labels.items() if label != role}
    if not different:
        return text
    cases = " ".join("when '{}' then '{}'".format(label, role.replace("'", "''")) for label, role in different.items())
    return text.replace("{role}", f"(case {{role}} {cases} else {{role}} end)")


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
            tables = {}
            for name, table in policy.tables.items():  # those that others point to come first, and who may see them matters for the others
                tables[name] = measured(stage, name, table)
                known = {**stage.policy.tables, name: stage.policy.tables[name].model_copy(update={"read": tables[name].read})}
                stage.policy = stage.policy.model_copy(update={"tables": known})
            sessions = Sessions(signed_out="ends" if signing_out_ends(stage, tables) else "expires", left="ends" if leaving_ends(stage, tables) else "expires")
            break
        except ProjectError as problem:
            told = re.match(r"tables\.(.+?): (.*)", str(problem), re.DOTALL)
            if ready:
                raise
            if told is None or told[1] not in policy.tables:
                raise ProjectError(f"{problem}\nWrite how a company and its people are added into a file, under roles and setup, and pass it with --start") from None
            if told[1] in others and ("duplicate key" in told[2] or policy.tables[told[1]].example is None):
                policy = policy.model_copy(update={"tables": {**policy.tables, told[1]: others.pop(told[1])}})
                continue
            skipped[told[1]] = told[2]
            stubs[told[1]] = policy.tables[told[1]]
            gone = {told[1]}
            while more := {name for name, table in policy.tables.items() if name not in gone and needs_one_of(table, gone)}:  # also what needs those
                gone |= more
            left = {name: table for name, table in policy.tables.items() if name not in gone}
            stubs |= {name: policy.tables[name] for name in policy.tables if name not in left}
            skipped |= {name: f"needs a row of {told[1]}" for name in policy.tables if name not in left and name not in skipped}
            policy = policy.model_copy(update={"tables": left})
        finally:
            with undisturbed(say):
                stage.clean()
    return written(policy.model_copy(update={"tables": tables, "sessions": sessions}), skipped, stubs, stage.left_behind, callable_things(project.db, policy.schemas))


def needs_one_of(table: Table, names: set[str]) -> bool:
    """Whether the example, the row or what is sent to add names the row of one of these tables, also by one of its columns."""
    places = set(re.findall(r"\{([^{}]+)\}", json.dumps([table.example, table.row, table.add_with])))
    return any(place == one or place.startswith(one + ".") for place in places for one in names)


def callable_things(db: psycopg.Connection[Any], schemas: list[str]) -> list[str]:
    """What people can use besides tables, and what the draft cannot write by itself."""
    functions = db.execute(
        "select n.nspname || '.' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')' from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
        "where n.nspname = any (%s) and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype and has_function_privilege('authenticated', p.oid, 'execute') "
        "and not exists (select from pg_depend d where d.objid = p.oid and d.deptype = 'e') order by 1",
        [schemas],
    ).fetchall()
    views = db.execute(
        "select 'view ' || n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = any (%s) and c.relkind in ('v', 'm') "
        "and has_any_column_privilege('authenticated', c.oid, 'select') order by 1",
        [schemas],
    ).fetchall()
    no_key = db.execute(
        f"select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace where c.relkind in ('r', 'p') and n.nspname = any (%s) "
        f"and not exists (select from pg_index i where i.indrelid = c.oid and i.indisprimary) and ({OPEN}) order by 1",
        [schemas],
    ).fetchall()
    buckets = db.execute("select 'bucket ' || id || case when public then ' (public)' else '' end from storage.buckets order by 1").fetchall()
    return [*(f"table {table} (it has no primary key, so it can only stand under leave_out)" for (table,) in no_key), *(one for (one,) in [*views, *functions, *buckets])]


def bare(thing: str) -> str:
    """The name that leave_out knows a thing by."""
    return re.sub(r"^(?:table|view|bucket) | ?\(.*$", "", thing)


def signing_out_ends(stage: Stage, tables: dict[str, Table]) -> bool:
    """Whether a token from before opens nothing any more. Supabase alone lets it work until it expires."""
    role = next(iter(stage.policy.roles))
    person = stage.one.people[role]
    old = stage.again(person, "signed_out")
    stage.project.sign_out(old)
    policy = stage.policy.model_copy(update={"tables": tables})
    readable = [task for name in tables if expected(policy, task := Task("table", name, "read"), person)]
    return bool(readable) and all(Tries(stage).database(old, task).result is not Tried.DONE for task in readable)


def leaving_ends(stage: Stage, tables: dict[str, Table]) -> bool:
    """Whether somebody who has lost the role is refused at once. If the role stands in the token, it takes until that expires."""
    former = stage.callers.get("former")
    if former is None or former.role is None:
        return True
    policy, tries, before = stage.policy.model_copy(update={"tables": tables}), Tries(stage), stage.one.people[former.role]
    of_the_role = [task for task in tasks(policy, stage) if task.action != "move" and expected(policy, task, before) and not expected(policy, task, former)]
    return all(tries.database(former, task).result is not Tried.DONE for task in of_the_role)


def sendable(db: psycopg.Connection[Any], name: str, table: Table) -> Table:
    """The example has values that only the database may write. What a person sends to add a row leaves them out."""
    if table.example is None:
        return table
    may = {column for column in table.example if (db.execute("select has_column_privilege('authenticated', %s, %s, 'insert')", [quoted(name), column]).fetchone() or [False])[0]}
    sent = {key: value for key, value in table.example.items() if key in may or not may}
    for one in fields(db, name):  # a second row beside the example
        if one.alone and one.name in sent and not one.points_to:
            value = sent[one.name]
            sent[one.name] = another(one, value)
    return table if sent == table.example else table.model_copy(update={"add_with": sent})


def measured(stage: Stage, name: str, table: Table) -> Table:
    """Who can do what in this table at the moment. That is asked over the API, or in the database if the API does not offer it."""
    tries = Tries(stage)
    offered = name.split(".", 1)[0] in stage.policy.schemas

    def works(tries: Tries, caller: Caller, task: Task) -> bool:
        by_key = task.column in stage.shapes[name].key  # as in a review, a key is only changed where that is rolled back
        attempt = tries.api(caller, task) if offered and not by_key else tries.database(caller, task)
        return (tries.database(caller, task) if attempt.result is Tried.BLOCKED else attempt).result is Tried.DONE

    can: dict[tuple[str, str], list[str]] = {}
    for task in tasks(stage.policy, stage):
        if task.thing != name or task.action == "move" or (task.action == "add" and table.example is None and table.add_with is None):
            continue
        for caller in stage.trying:
            if works(tries, caller, task):
                can.setdefault((task.action, task.column or ""), []).append(caller.id)

    if table.belongs_to is None:  # such as a team that only the person of the example has been added to
        can_read = can.get(("read", ""), [])
        alone = [role for role in stage.policy.roles if role in can_read and f"colleague_{role}" in stage.callers and f"colleague_{role}" not in can_read]
        table = table.model_copy(update={"belongs_to": next(iter(alone), None)})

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

    if SELF not in who("add") and (table.example or table.add_with):  # some may only add in their own name, such as a teacher their course
        own = Tries(stage)
        own.policy = stage.policy.model_copy(update={"tables": {**stage.policy.tables, name: table.model_copy(update={"add": []})}})
        task = Task("table", name, "add")
        can["add", ""] = [caller.id for caller in stage.trying if caller.id in can.get(("add", ""), []) or works(own, caller, task)]
    columns = {column: who("change", column) for action, column in can if action == "change"}
    change: dict[str, list[str]] | list[str] = {column: roles for column, roles in columns.items() if roles}
    every = {str(task.column) for task in tasks(stage.policy, stage) if task.thing == name and task.action == "change"} - set(stage.shapes[name].key)
    if isinstance(change, dict) and every and every <= set(change) and len({tuple(roles) for roles in change.values()}) == 1:
        change = next(iter(change.values()))
    wanted = change if isinstance(change, dict) else every
    values = json.loads(next(iter(tries.row_of(name).values())))
    limited = [one for one in fields(stage.project.db, name) if one.name in wanted and len(one.choices) > 1]
    other = {one.name: next(choice for choice in one.choices if choice != values[one.name]) for one in limited}
    may = {"read": who("read"), "add": who("add") if table.example or table.add_with else [], "change": change, "remove": who("remove")}
    if SELF not in str(may) and "{person}" not in str([table.example, table.row]):  # whose row it is makes no difference then
        table = table.model_copy(update={"belongs_to": None})
    return table.model_copy(update={"change_to": other, **may})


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


WIDE = {ANYONE: "the whole internet, without signing in", SIGNED_IN: "everybody who opens an account"}
ACTIONS = ("read", "add", "change", "remove")


def widest(value: Any) -> str | None:
    """Whether a line lets in more than the people of the app, and whom."""
    listed = [one for who in value.values() for one in who] if isinstance(value, dict) else value
    return next((one for one in WIDE if one in listed), None)


def wide_open(tables: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
    """What is open today to more than the people of the app: for whom, which table, and what they can do there."""
    found: dict[str, dict[str, list[str]]] = {}
    for name, table in tables.items():
        for action in ACTIONS:
            if whom := widest(table.get(action) or []):
                found.setdefault(WIDE[whom], {}).setdefault(name, []).append(action)
    return dict(sorted(found.items(), key=lambda one: list(WIDE.values()).index(one[0])))


def noted(lines: dict[str, Any], by: int) -> str:
    """As [indented], with a word at every line that lets in more than the people of the app. It is easily overlooked."""
    written = indented(lines, by).splitlines()
    notes = [WIDE[whom] if key in ACTIONS and (whom := widest(value)) else None for key, value in lines.items()]
    return "".join(line + (f"  # TODAY: {note}" if note else "") + "\n" for line, note in zip(written, notes, strict=True))


def written(policy: Policy, skipped: dict[str, str], stubs: dict[str, Table], left_behind: list[str], others: list[str]) -> str:
    data = policy.model_dump(by_alias=True, exclude_none=True, exclude_defaults=True, mode="json")
    text = HEAD.format(date=f"{datetime.date.today():%Y-%m-%d}") + "format: 1\n"
    text += "".join(block({key: value}) for key, value in data.items() if key not in ("format", "roles", "setup", "tables"))
    text += "\nroles:\n" + indented(data["roles"]) + ("\nsetup:\n" + indented(data["setup"]) if data.get("setup") else "") + "\ntables:\n"
    for name, table in data.get("tables", {}).items():
        lines = {key: table[key] for key in ("company", "belongs_to", "example", "row") if key in table}
        always = {"read", "change", "remove"} | ({"add"} if "example" in table or "add_with" in table else set())
        lines |= {key: table.get(key) or [] for key in ("read", "add", "add_with", "change", "change_to", "remove") if key in always or key in table}
        text += f"  {name}:\n" + noted(lines, 4) + "\n"
    if skipped:
        text += "\n# These tables are open to people with an account, and no example could be added for them. Correct the example, write who may\n"
        text += "# do what, and take the # away:\n"
        for name, why in skipped.items():
            text += f"#\n#  {' '.join(why.split())}\n#  {name}:\n"
            stub = stubs[name].model_dump(exclude_none=True, exclude_defaults=True, mode="json") if name in stubs else {}
            lines = {**stub, "read": [], "add": [], "change": {}, "remove": []}
            text += "".join(f"#{line}\n" for line in indented(lines, 4).splitlines())
    if others:
        text += "\n# People can use these as well. Write who may, under functions and files:\n"
        text += "".join(f"#   {one}\n" for one in others)
        text += "# What is open on purpose stands here instead, by its name alone and with the reason:\n#leave_out:\n"
        text += f"#  {bare(others[0])}: {{en: The reason}}\n"
    if left_behind:
        text += "\n# Not as it was before the trial: " + ", ".join(left_behind) + "\n"
    return text
