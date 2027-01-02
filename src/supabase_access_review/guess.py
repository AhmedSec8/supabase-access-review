"""
Reads out of the database how an app is made: its tables, who belongs to which company, which roles there are, and what a row
needs so that the database accepts it. Everything in here is a guess that is tried afterwards, and never a judgement.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

import psycopg

from .policy import PLACE, Setup, has_place
from .rows import ACCOUNTS, NOT_OURS, USER_LIKE, adapted, people_in_rules, quoted

ROLE_LIKE = re.compile(r"(^|_)(role|type|level|kind|rank|position)$|Role$")
ROLE_KEY = re.compile(r"(^|_)role(_?(id|key|name|slug|code))?$|[rR]oleId$")
ROLE_WORDS = re.compile(
    r"^(super|co)?[ _-]?(admin\w*|owner|manager|moderator|editor|member|user|staff|employee|worker|teacher|student|parent|viewer|guest|customer|client|support|coach|captain|player"
    r"|doctor|nurse|patient|boss|head|lead|agent|author|writer|reader|buyer|seller|vendor|driver|host|organi[sz]er|operator|supervisor|director|accountant)$",
    re.IGNORECASE,
)
"""How roles are usually called. A column that is only a "kind" of something has to have one of these."""
ORDINARY = re.compile(r"user|member|customer|client|student|viewer|reader|guest|employee|basic|normal|default|buyer|patient|player|subscriber|child|worker|visitor", re.IGNORECASE)
"""The role of somebody who has no special one."""
LABEL = re.compile(r"^(name|key|slug|code|title|label|role|role_name)$", re.IGNORECASE)
ADMIN_LIKE = re.compile(r"^(?:is_?)?((?:super_?)?(?:admin|administrator|staff|moderator|manager|owner))$", re.IGNORECASE)
"""A column with yes or no that makes somebody more than the others."""
COMPANY_LIKE = re.compile(r"compan|org|team|tenant|workspace|account|business|agenc|firm|group|club|school|clinic|shop|store|household|famil|customer|client", re.IGNORECASE)
PEOPLE_LIKE = re.compile(r"member|team|user|staff|people|profile|employee|role|admin", re.IGNORECASE)
BY = re.compile(r"by(_?(user_?)?id)?$", re.IGNORECASE)
"""Who has done something with a row, such as invited_by. It says nothing about whose row it is."""
SAMPLE = "review-0a1b2c3d-one"
WORDS = (
    *("{mark}", "{mark}@example.com", "https://example.com/{mark}", "+10000000000", "ABC", "AB", "abc", "en", "USD", "US", "A", "1", "12345"),
    *("#000000", "AB-123", "2026-01-02", "10:00", "x", "#ffffff", "XYZ", "XY", "xyz", "ar", "EUR", "B", "2", "54321", "AB-124"),
)
"""Texts that a condition may accept, the most useful one first."""
OTHERS = (
    *("1 hour", "2 hours", "127.0.0.1", "127.0.0.2", "[2026-01-02,2026-01-03)", "[2035-01-02,2035-01-03)", "[1,5)", "[6,9)", "(1,1)", "(2,2)"),
    *("POINT(1 1)", "SRID=4326;POINT(1 1)", "a.b", "a=>b", "08:00:2b:01:02:03", "1", "a", "{mark}"),
)
"""Texts that types of all kinds understand: lengths of time, addresses, ranges, places."""
NUMBERS = (1, 2, 0, 5, 10, 100, 1000, -1)
HINTS = {"mail": "{mark}@example.com", "url": "https://example.com/{mark}", "website": "https://example.com/{mark}", "phone": "+10000000000"}


@dataclass
class Field:
    name: str
    sql: str
    """The name as SQL needs it, in quotes if it has to be."""
    type: str
    needed: bool
    """Without a value, a default or a trigger that is known, a row cannot be added."""
    points_to: str | None = None
    points_at: str | None = None
    """The column there."""
    behind: str | None = None
    """The table with profiles that it points to, if that only stands for the account."""
    choices: list[str] = field(default_factory=list)
    alone: bool = False
    """Part of a unique index, so that a second row needs another value."""
    key: bool = False
    """The whole primary key."""
    by_itself: bool = False
    """Unique on its own."""
    may_be_empty: bool = True
    base: str = ""
    """What the type is made of, if the app has given it a name of its own."""
    writable: bool = True
    """Somebody can give it a value."""
    fits: list[Any] = field(default_factory=list)
    """Values that the conditions of the column accept, the best one first."""
    labels: dict[str, Any] = field(default_factory=dict)
    """For a role that stands in a table of roles: the key of each there."""
    label: str = ""
    """As SQL: how the key of such a role is found by its name."""
    copied: str = ""
    """As SQL: how a new company gets the same roles as another one, if every company has its own."""

    @property
    def is_text(self) -> bool:
        return self.base.startswith(("text", "character")) or self.base.endswith("citext")


Tables = dict[str, list[Field]]


@dataclass
class Given:
    """The table that gives people a role in the whole app, as in many apps without companies."""

    table: str
    person: Field
    role: Field
    without: str | None = None
    """What people are called here who have no row in this table, if only special people are in it."""

    @property
    def roles(self) -> list[str]:
        return [*self.role.choices, *([self.without] if self.without else [])]


@dataclass
class Team:
    """The table that says who belongs to which company. Often it is the profile, or the role stands in another table."""

    members: str
    companies: str
    company: Field
    person: Field
    role: Field | None
    given: Given | None = None

    @property
    def roles(self) -> list[str]:
        return self.role.choices if self.role else self.given.roles if self.given else []


OPEN = "has_table_privilege('authenticated', c.oid, 'delete') or has_any_column_privilege('authenticated', c.oid, 'select, insert, update')"
"""Whether somebody with an account may ask for anything in it, as far as grants go."""


def open_tables(db: psycopg.Connection[Any], schemas: list[str]) -> set[str]:
    """What the app offers over its API to people who have signed in."""
    rows = db.execute(
        f"select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace where c.relkind in ('r', 'p') and n.nspname = any (%s) and ({OPEN})",
        [schemas],
    ).fetchall()
    return {table for (table,) in rows}


def tables_of(db: psycopg.Connection[Any]) -> Tables:
    """All of the app's own tables, also closed ones, because the roles of people are often kept in one of these."""
    rows = db.execute(
        "select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
        f"where c.relkind in ('r', 'p') and n.nspname !~ '{NOT_OURS}' and exists (select from pg_index i where i.indrelid = c.oid and i.indisprimary) order by 1"
    ).fetchall()
    found = {table: fields(db, table) for (table,) in rows}
    for _ in range(3):  # whoever points to the column of a profile that is the account points to the person
        for columns in found.values():
            for one in columns:
                there = next((other for other in found.get(one.points_to or "", []) if other.name == one.points_at), None)
                if there and there.points_to == ACCOUNTS and (there.key or there.by_itself):
                    one.points_to, one.points_at, one.behind = ACCOUNTS, "id", one.points_to
    return found


def fields(db: psycopg.Connection[Any], table: str) -> list[Field]:
    rows = db.execute(
        """
        select a.attname, quote_ident(a.attname), format_type(a.atttypid, a.atttypmod),
               a.attnotnull and not a.atthasdef and a.attidentity = '' and a.attgenerated = '',
               (select array[n.nspname || '.' || f.relname, x.attname] from pg_constraint c join pg_class f on f.oid = c.confrelid join pg_namespace n on n.oid = f.relnamespace
                join pg_attribute x on x.attrelid = f.oid and x.attnum = c.confkey[array_position(c.conkey, a.attnum)]
                where c.conrelid = a.attrelid and c.contype = 'f' and a.attnum = any (c.conkey) and (array_length(c.conkey, 1) = 1  -- or together with others, to the key
                  or exists (select from pg_index i where i.indrelid = f.oid and i.indisprimary and i.indnkeyatts = 1 and i.indkey[0] = x.attnum))
                order by array_length(c.conkey, 1) limit 1),
               coalesce((select array_agg(e.enumlabel::text order by e.enumsortorder) from pg_enum e where e.enumtypid = a.atttypid), '{}'),
               coalesce((select array_agg(pg_get_expr(c.conbin, c.conrelid)) from pg_constraint c
                         where c.conrelid = a.attrelid and c.contype = 'c' and c.conkey = array[a.attnum]), '{}'),
               exists (select from pg_index i where i.indrelid = a.attrelid and i.indisunique and a.attnum = any (i.indkey)),
               exists (select from pg_index i where i.indrelid = a.attrelid and i.indisprimary and i.indnkeyatts = 1 and a.attnum = any (i.indkey)),
               exists (select from pg_index i where i.indrelid = a.attrelid and i.indisunique and i.indpred is null and i.indnkeyatts = 1 and a.attnum = any (i.indkey)),
               not a.attnotnull, a.attgenerated = '' and a.attidentity <> 'a',
               (with recursive of(id, mod) as (select a.atttypid, a.atttypmod
                  union all select t.typbasetype, t.typtypmod from of join pg_type t on t.oid = of.id where t.typtype = 'd')
                select format_type(of.id, of.mod) from of join pg_type t on t.oid = of.id where t.typtype <> 'd')
        from pg_attribute a where a.attrelid = to_regclass(%s) and a.attnum > 0 and not a.attisdropped order by a.attnum
        """,
        [quoted(table)],
    ).fetchall()
    found, asked = [], people_in_rules(db, table).get(table, set())
    for name, as_sql, kind, needed, points, labels, checks, alone, key, by_itself, may_be_empty, writable, base in rows:
        points_to, points_at = points or (None, None)
        if points_to is None and kind == "uuid" and ((USER_LIKE.search(name) and not key) or name in asked):
            points_to, points_at = ACCOUNTS, "id"  # many apps leave the key to the accounts away, and call the column by its usual name
        choices = list(labels) or listed_in(checks)
        one = Field(name, as_sql, kind, needed, points_to, points_at, None, choices, alone, key, by_itself, may_be_empty, base, writable)
        one.fits = [*choices] if choices else [] if points_to else fitting(db, one, checks)
        found.append(one)
    return found


def listed_in(checks: list[str]) -> list[str]:
    """The values out of a condition such as: status in ('open', 'closed')."""
    text = " ".join(checks)
    if not re.search(r"= ANY|= '", text):
        return []
    return [one.replace("''", "'") for one in dict.fromkeys(re.findall(r"'((?:[^']|'')*)'::", text))]


def fitting(db: psycopg.Connection[Any], one: Field, checks: list[str]) -> list[Any]:
    """Which usual values the type and the conditions of the column let through. The database is asked, without any row being written."""
    usual = usual_values(one)
    if not checks and one.type == one.base and "(" not in one.type and usual is not OTHERS:
        return [*usual]
    test = " and ".join(["true", *(f"({check})" for check in checks)]).replace("%", "%%")
    found: list[Any] = []
    for value in usual:
        if len(found) == 3:
            break  # one for the example, one for a second row, and one to change it to
        sample = value.replace("{mark}", SAMPLE).replace("{number}", "12345") if isinstance(value, str) else adapted(value, one.type)
        whole = f"and t.{one.sql}::text = %(v)s::text" if one.is_text else ""  # a type with a length would cut it off
        try:
            row = db.execute(f"select coalesce({test}, true) {whole} from (select %(v)s::{one.type} as {one.sql}) t".encode(), {"v": sample}).fetchone()
        except psycopg.Error:
            continue
        if row and row[0]:
            found.append(value)
    return found


def usual_values(one: Field) -> tuple[Any, ...]:
    kind, name = one.base, one.name.lower()
    if one.type.endswith("[]"):
        return ([], ["{mark}"])
    if kind in ("json", "jsonb"):
        return ({}, [])
    if kind == "boolean":
        return (False, True)
    if kind.startswith(("timestamp", "date")) and "range" not in kind:
        return ("2035-01-03", "2036-01-03") if re.search(r"(^|_)(end|until|to|expir|due|finish|stop|last|close)", name) else ("2026-01-02", "2035-01-02", "1990-01-02")
    if kind.startswith("time"):
        return ("18:00", "19:00") if re.search(r"(^|_)(end|until|to|close)", name) else ("10:00", "11:00")
    if kind.startswith(("integer", "bigint", "smallint", "numeric", "real", "double")):
        return ("{number}", "-{number}", "{number}2", *NUMBERS) if one.by_itself and one.needed else NUMBERS
    if kind == "uuid":
        return ("00000000-0000-4000-8000-000000000000",)
    if one.is_text:
        hint = next((value for part, value in HINTS.items() if part in name), None)
        return (*((hint,) if hint else ()), *(word for word in WORDS if word != hint))
    size = re.search(r"(?:vector|halfvec)\((\d+)\)", kind)
    return (*OTHERS, "[" + ",".join(["0"] * int(size[1])) + "]") if size else OTHERS


COMPARED = r"""(?:=|<>|!=|in)\s*(?:any\s*)?[\s(]*(?:array\s*\[)?((?:\s*'[^']+'(?:::[\w" ]+)?\s*,?)+)"""
"""What something is compared with in a rule or a function: = 'a', in ('a', 'b') or = any (array['a', 'b'])."""


def rules_of(db: psycopg.Connection[Any]) -> list[tuple[str, bool]]:
    """What stands in the rules and in the functions of the app, and whether a trigger calls the function."""
    return db.execute(
        "select coalesce(qual, '') || ' ' || coalesce(with_check, ''), false from pg_policies where schemaname !~ '^(pg_|auth)' "
        "union all select p.prosrc, p.prorettype = 'trigger'::regtype from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
        f"where n.nspname !~ '{NOT_OURS}' and not exists (select from pg_depend d where d.objid = p.oid and d.deptype = 'e')"
    ).fetchall()


def words_for_roles(db: psycopg.Connection[Any], table: str, role: Field) -> list[str]:
    """Where the database does not list the roles: those that are in use, and those that rules and functions compare with."""
    used = [str(value) for (value,) in db.execute(f"select distinct {role.sql} from {quoted(table)} where {role.sql} is not null limit 9".encode()).fetchall()]
    texts = [text for text, _ in rules_of(db)]
    usual = db.execute(
        "select pg_get_expr(d.adbin, d.adrelid) from pg_attrdef d join pg_attribute a on a.attrelid = d.adrelid and a.attnum = d.adnum "
        "where d.adrelid = %s::regclass and a.attname = %s",
        [quoted(table), role.name],
    ).fetchone()
    name = re.escape(role.name)
    ways = (
        rf"""\b{name}"?\)?(?:::\w+)?\s*{COMPARED}""",  # role = 'admin'
        rf"""\w*{name}\w*"?\(\)(?:\s+as\s+"?\w+"?)?\)*(?:::\w+)?\s*{COMPARED}""",  # (select my_role()) = 'admin'
        rf"""\w*{name}\w*"?\((?:[^()']|\(\))*('[^']+')""",  # has_role(auth.uid(), 'admin')
    )
    named = [word for text in texts for way in ways for found in re.findall(way, text, re.IGNORECASE) for word in re.findall(r"'([^']+)'", found)]
    default = re.findall(r"^'([^']+)'", usual[0]) if usual else []
    return list(dict.fromkeys([*(word for word in [*named, *used] if word not in default), *default]))


def team_of(db: psycopg.Connection[Any], tables: Tables) -> Team | None:
    """It points to the accounts and to one other table. If several do, the one with roles and few other columns is taken."""
    given = given_roles(db, tables)
    rules = " ".join(text for text, by_trigger in rules_of(db) if not by_trigger)
    best: tuple[int, Team] | None = None
    for table, columns in tables.items():
        people = [one for one in columns if one.points_to == ACCOUNTS and not BY.search(one.name)]
        others = [one for one in columns if one.points_to and one.points_to != ACCOUNTS and one.points_to in tables and one.points_to != table]
        for person in people:
            for company in others:
                usual = bool(COMPANY_LIKE.search(str(company.points_to)))
                if not usual and not re.search(rf"\b{re.escape(company.name)}\b", rules):
                    continue  # such as the country of a person, which gives nobody any rights
                likely = bool(PEOPLE_LIKE.search(table))
                role = role_in(db, table, columns, tables, company)
                if role is company or (role and not likely and not ROLE_KEY.search(role.name)):
                    continue
                score = 4 * bool(role) + 2 * bool(role and role.choices) + 2 * likely + 2 * usual + person.by_itself - max(0, len(columns) - 8)
                if (role is None or not role.choices) and not (given and likely and given.table != table):
                    continue
                if score < 2:
                    continue
                team = Team(table, str(company.points_to), company, person, role if role and role.choices else None, given)
                if best is None or score > best[0]:
                    best = (score, team)
    return best[1] if best else None


def team_by_hand(tables: Tables, setup: Setup) -> Team:
    """A person has written how a company is added. Then only the table of the companies has to be found, if there is one at all."""
    into = re.search(r"insert\s+into\s+([\w.\"-]+)", setup.company or "", re.IGNORECASE)
    table = into[1].replace('"', "") if into else ""
    nobody = Field("", "", "", False)
    return Team("", table if table in tables else f"public.{table}", nobody, nobody, None)


def link_companies(tables: Tables, team: Team) -> None:
    """Many apps do not tell the database that such a column names a company, but they call it by the same name everywhere."""
    key = key_of(tables.get(team.companies, []))
    names = {one.name for columns in tables.values() for one in columns if one.points_to == team.companies}
    names |= {re.sub(r"(?<=[^s])s$", "", re.sub("ies$", "y", team.companies.split(".", 1)[1])) + "_id"}
    names |= {f"{word}_id" for word in ("company", "tenant", "org", "organization", "organisation", "workspace", "team")}
    for table, columns in tables.items():
        for one in columns:
            if table != team.companies and one.points_to is None and one.name in names and not one.key and (key is None or one.type == key.type):
                one.points_to = team.companies


def given_roles(db: psycopg.Connection[Any], tables: Tables) -> Given | None:
    """The table that says most clearly who has which role: by its name, by the name of the column, and because the rules ask it."""
    rules = " ".join(text for text, _ in rules_of(db))
    best: tuple[int, Given] | None = None
    for table, columns in tables.items():
        person = next((one for one in columns if one.points_to == ACCOUNTS and not BY.search(one.name)), None)
        role = role_in(db, table, columns, tables) if person and PEOPLE_LIKE.search(table) else None
        if not person or not role or not role.choices:
            continue
        short = table.split(".", 1)[1]
        # Only special people stand in there, and it is no table in which everybody has a row.
        special = role.needed and role.type != "boolean" and not any(map(ORDINARY.search, role.choices)) and not re.search(r"profile|people|person|account|^users?$", short)
        given = Given(table, person, role, "user" if special else None)
        score = 4 * bool(ROLE_KEY.search(role.name)) + 2 * ("role" in short.lower()) + 2 * bool(re.search(rf"\b{re.escape(short)}\b", rules))
        if len(given.roles) > 1 and (best is None or score > best[0]):
            best = (score, given)
    return best[1] if best else None


def role_in(db: psycopg.Connection[Any], table: str, columns: list[Field], tables: Tables, company: Field | None = None) -> Field | None:
    """The column that says which role a person has, with the names of the roles, the one with the most rights first where that is known."""
    for one in columns:
        if one.points_to in tables and ROLE_KEY.search(one.name) and (found := roles_in_table(db, one, tables[str(one.points_to)], company)):
            return found
    for one in columns:
        if ROLE_LIKE.search(one.name) and not one.points_to:
            choices = one.choices
            if not choices and one.is_text:
                named = words_for_roles(db, table, one)
                choices = [*named, "user"] if len(named) == 1 and named != ["user"] else named
            if choices and (ROLE_KEY.search(one.name) or any(map(ROLE_WORDS.match, choices))):
                one.choices = choices
                return one
    for one in columns:
        if one.type == "boolean" and (what := ADMIN_LIKE.match(one.name)):
            one.choices = [what[1].lower(), "user"]
            return one
    return None


def roles_in_table(db: psycopg.Connection[Any], one: Field, columns: list[Field], company: Field | None) -> Field | None:
    """The roles stand in a table of their own, and people point to them. Every company may have its own there."""
    key = next((other for other in columns if other.name == one.points_at), None)
    label = next((other for other in columns if other.is_text and LABEL.match(other.name)), key if key and key.is_text else None)
    if key is None or label is None or one.points_to is None or one.points_to == (company.points_to if company else None):
        return None
    of = next((other for other in columns if company and other.points_to == company.points_to), None)
    rows = db.execute(f"select {label.sql}, {key.sql} from {quoted(one.points_to)} order by {key.sql} limit 200".encode()).fetchall()
    table = named(one.points_to)
    one.labels = {str(name): value if isinstance(value, int) else str(value) for name, value in rows}
    one.choices = sorted(one.labels, key=lambda name: bool(ORDINARY.search(name)))[:20]
    one.label = f"(select {key.sql} from {table} where {label.sql} = {{role}})"
    if of:
        same = ", ".join(other.sql for other in columns if other.writable and not other.key and other is not of)
        another = f"(select {of.sql} from {table} where {of.sql} <> {{company}} group by {of.sql} order by count(*) desc limit 1)"
        missing = f"not exists (select from {table} where {of.sql} = {{company}})"
        copy = f"insert into {table} ({of.sql}, {same}) select {{company}}, {same} from {table} where {of.sql} = {another} and {missing} returning {key.sql}, {label.sql}"
        one.copied = f"copied as ({copy}), roles as (select {key.sql}, {label.sql} from copied union all select {key.sql}, {label.sql} from {table} where {of.sql} = {{company}})"
        one.label = f"(select {key.sql} from {table} where {of.sql} = {{company}} and {label.sql} = {{role}})"
    return one if one.choices else None


def roles_in_token(db: psycopg.Connection[Any]) -> tuple[str, list[str]] | None:
    """Some apps write the role into app_metadata, from where it gets into the token. Then only the rules tell which ones there are."""
    text = " ".join(one for one, _ in rules_of(db))
    found = re.findall(rf"""app_metadata'(?:::text)?\)*\s*->>\s*'(\w+)'(?:::text)?\)*(?:::\w+)?\s*{COMPARED}""", text, re.IGNORECASE)
    for field_name in dict.fromkeys(name for name, _ in found if ROLE_LIKE.search(name)):
        named = list(dict.fromkeys(word for name, words in found if name == field_name for word in re.findall(r"'([^']+)'", words)))
        return field_name, named if any(map(ORDINARY.search, named)) else [*named, "user"]
    return None


def whose(columns: list[Field], among: Collection[str] | None = None) -> str | None:
    """The column that says to whom a row belongs. Who has added it is asked only if there is no other."""
    people = [one.name for one in columns if one.points_to == ACCOUNTS and (among is None or one.name in among)]
    return next((one for one in people if not BY.search(one)), next(iter(people), None))


def value_for(one: Field, team: Team | None) -> Any:
    """Something that such a column accepts, as far as the database tells."""
    if one.points_to == ACCOUNTS:
        return "{person}"
    if team and one.points_to == team.companies:
        return "{company}"
    if one.points_to:
        return "{" + one.points_to + "}"
    return one.fits[0] if one.fits else "{mark}"


def from_a_list(db: psycopg.Connection[Any], table: str, other_than: Any = None) -> Any:
    """The first row of a table that belongs to nobody, such as countries or plans. Others may point to it without doing it any harm."""
    columns = fields(db, table)
    key = key_of(columns)
    if key is None or any(one.points_to for one in columns):
        return None
    query = f"select {key.sql} from {quoted(table)} where {key.sql}::text is distinct from %s order by 1 limit 1"
    row = db.execute(query.encode(), [None if other_than is None else str(other_than)]).fetchone()
    return None if row is None else row[0] if isinstance(row[0], int) else str(row[0])


def accepted(db: psycopg.Connection[Any], table: str, columns: list[Field], values: dict[str, Any], team: Team | None = None, known: Collection[str] = ()) -> dict[str, Any]:
    """
    The row, with more in it if the database wants that, such as a short name for every company that is no single person, or
    another person where nobody may deal with themselves. It is tried in a transaction of which nothing stays. That the rows it
    points to are not there yet does not matter here.
    """
    kinds = {one.name: one for one in columns}
    left = [one for one in columns if one.writable and not one.key and one.name not in values]
    plain = {one.name: one.fits[0] for one in left if one.fits and not one.points_to}
    texts = {one.name: one.fits[0] for one in left if one.fits and not one.points_to and one.is_text}
    links = {one.name: value_for(one, team) for one in left if one.points_to and (one.points_to in known or one.points_to == ACCOUNTS)}
    people = [column for column in values if kinds[column].points_to == ACCOUNTS]
    beside: list[dict[str, Any]] = [{}, {people[1]: "{colleague}"}] if len(people) > 1 else [{}]
    without = [{one: value for one, value in values.items() if one != column} for column in reversed(values) if not kinds[column].needed]
    less = [row for row in without if any(map(has_place, row.values()))]  # such as the cart of a person or of a guest, but not of both
    for base, more in [(values, {}), *((row, {}) for row in less), (values, texts), (values, plain), *((values, {column: value}) for column, value in {**links, **plain}.items())]:
        for other in beside:
            row = {**base, **more, **{column: value for column, value in other.items() if column in base}}
            filled = [adapted(standing_in(kinds[column], value), kinds[column].type) for column, value in row.items()]
            names = ", ".join(kinds[column].sql.replace("%", "%%") for column in row)
            query = f"insert into {quoted(table).replace('%', '%%')} ({names}) values ({', '.join(['%s'] * len(row))})"
            try:
                with db.transaction(force_rollback=True):
                    db.execute("select set_config('request.jwt.claims', %s, true)", [json.dumps({"sub": str(uuid.uuid4()), "role": "authenticated"})])
                    db.execute(query.encode(), filled)
            except psycopg.errors.ForeignKeyViolation:
                return row
            except psycopg.Error:
                continue
            return row
    return values


def standing_in(one: Field, value: Any) -> Any:
    if not isinstance(value, str) or not has_place(value):
        return value
    if "{mark}" in value or "{number}" in value:
        return value.replace("{mark}", SAMPLE).replace("{number}", "12345")
    # The same place stands for the same thing, so that a condition on two columns is really tried.
    return str(uuid.uuid5(uuid.NAMESPACE_OID, value)) if one.type == "uuid" or one.is_text else sum(map(ord, value))


def with_parents(db: psycopg.Connection[Any], tables: Tables, wanted: set[str]) -> set[str]:
    """A closed table has to be there as well, if a row of an open one cannot be without a row of it."""
    found = set(wanted)
    for table in reversed(in_order(tables)):
        for one in tables[table] if table in found else []:
            if one.needed and one.points_to in tables and one.points_to not in found and from_a_list(db, one.points_to) is None:
                found.add(one.points_to)
    return found


def another(one: Field, value: Any) -> Any:
    """For a second row beside the first one, where both cannot have the same."""
    if one.choices:
        return one.choices[-1]
    if isinstance(value, str) and "{mark}" in value:
        return value.replace("{mark}", "{mark}-2")
    return next((other for other in one.fits if other != value), value)


# How companies and people are added ---------------------------------------------------------------------------------------------------


def as_sql(value: Any) -> str:
    if isinstance(value, str) and re.fullmatch(PLACE, value):
        return value
    if isinstance(value, str) and "{mark}" in value:
        before, _, after = value.partition("{mark}")
        return f"'{before}' || {{mark}} || '{after}'"
    if isinstance(value, str) and "{number}" in value:
        before, _, after = value.partition("{number}")
        return f"('{before}' || {{number}}::text || '{after}')::numeric"
    if isinstance(value, bool | int):
        return str(value).lower()
    if isinstance(value, dict | list):
        return "'{}'"
    return "'" + str(value).replace("'", "''") + "'"


def named(table: str) -> str:
    """A table as a person would write it, with quotes only where they are needed."""
    return ".".join(part if re.fullmatch("[a-z_][a-z0-9_]*", part) else '"' + part.replace('"', '""') + '"' for part in table.split(".", 1))


def insert(table: str, values: dict[str, str]) -> str:
    return f"insert into {named(table)} ({', '.join(values)}) values ({', '.join(values.values())})"


def highest(role: Field) -> Any:
    if role.copied:  # every company has its own, also the one of the review
        return f"{{{role.points_to}}}"
    return True if role.type == "boolean" else role.labels[role.choices[0]] if role.labels else role.choices[0]


def role_as_sql(role: Field, without: str | None = None) -> str:
    if role.type == "boolean":
        return f"({{role}} = '{role.choices[0]}')"
    if role.label:
        return role.label
    return (f"nullif({{role}}, '{without}')" if without else "{role}") + ("" if role.is_text else f"::{role.type}")


def key_of(columns: list[Field]) -> Field | None:
    return next((one for one in columns if one.key), None)


def for_setup(one: Field, team: Team, tables: Tables) -> str:
    """As in an example, but there are no examples yet. So whatever is needed from another table is the first row there."""
    if one.points_to and one.points_to not in (ACCOUNTS, team.companies):
        key = key_of(tables.get(one.points_to, []))
        return f"(select {key.sql if key else 'id'} from {named(one.points_to)} order by 1 limit 1)"
    return as_sql(value_for(one, team))


def above_company(db: psycopg.Connection[Any], team: Team, tables: Tables) -> tuple[Field, dict[str, Any], str] | None:
    """Something that every company needs, such as the clinic of a branch: the column, the row to add, and the text in it that is found again."""
    for one in tables.get(team.companies, []):
        if one.needed and one.points_to in tables and one.points_to != team.companies and key_of(tables[str(one.points_to)]):
            table = str(one.points_to)
            if from_a_list(db, table) is not None and not COMPANY_LIKE.search(table):
                continue  # a list, such as countries or plans
            values = {other.name: value_for(other, None) for other in tables[table] if other.needed}
            text = next((other.name for other in tables[table] if other.is_text and not other.points_to and other.fits[:1] == ["{mark}"]), None)
            if text and not any(other.needed and other.points_to not in (None, ACCOUNTS) for other in tables[table]):
                return one, accepted(db, table, tables[table], values | {text: "{mark}"}), text
    return None


def row_of_company(db: psycopg.Connection[Any], team: Team, tables: Tables) -> dict[str, Any]:
    """What is needed for a company, with a text that is found again."""
    columns = tables[team.companies]
    values = {one.name: value_for(one, None) for one in columns if one.needed}
    if not any(isinstance(value, str) and "{mark}" in value for value in values.values()):
        text = next((one.name for one in columns if one.is_text and not one.choices and not one.points_to and one.fits[:1] == ["{mark}"]), None)
        values |= {text: "{mark}"} if text else {}
    return accepted(db, team.companies, columns, values)


def give_role(given: Given, columns: list[Field]) -> str:
    values = {given.person.sql: "{person}", given.role.sql: role_as_sql(given.role, given.without)}
    values |= {one.sql: as_sql(value_for(one, None)) for one in columns if one.needed and one.sql not in values}
    if given.without:
        return f"insert into {named(given.table)} ({', '.join(values)}) select {', '.join(values.values())} where {{role}} <> '{given.without}' on conflict do nothing"
    return insert(given.table, values) + " on conflict do nothing"


def has_role(given: Given) -> str:
    """Whether the person really has it now."""
    there = f"exists (select from {named(given.table)} where {given.person.sql} = {{person}} and {given.role.sql} = {role_as_sql(given.role, given.without)})"
    return f"select {{role}} = '{given.without}' or {there}" if given.without else f"select {there}"


def setup_of(db: psycopg.Connection[Any], team: Team, tables: Tables) -> Setup:
    key = key_of(tables[team.companies])
    if key is None:
        return Setup()
    wanted = row_of_company(db, team, tables)
    company = {one.sql: for_setup(one, team, tables) if one.points_to else as_sql(wanted[one.name]) for one in tables[team.companies] if one.name in wanted}
    add = f"insert into {named(team.companies)} ({', '.join(company)}) values ({', '.join(company.values())}) returning {key.sql}"
    owner = next((one for one in tables[team.companies] if one.sql in company and one.points_to == ACCOUNTS and one.by_itself), None)
    if owner:  # one company for each owner, which the app often makes by itself for a new account. Then the review takes that one
        others = [one for one in company if one != owner.sql] or [owner.sql]
        add = add.replace(f" returning {key.sql}", f" on conflict ({owner.sql}) do update set {', '.join(f'{one} = excluded.{one}' for one in others)} returning {key.sql}")
    clean = f"delete from {named(team.companies)} where {key.sql} = {{company}}"
    if above := above_company(db, team, tables):
        column, row, _ = above
        table, names = str(column.points_to), {one.name: one.sql for one in tables[str(column.points_to)]}
        its_key = key_of(tables[table])
        assert its_key is not None
        company[column.sql] = f"(select {its_key.sql} from above)"
        first = insert(table, {names[one]: as_sql(value) for one, value in row.items()})
        add = f"with above as ({first} returning {its_key.sql}) insert into {named(team.companies)} ({', '.join(company)}) select {', '.join(company.values())} returning {key.sql}"
        clean = f"with gone as ({clean} returning {column.sql}) delete from {named(table)} where {its_key.sql} in (select {column.sql} from gone)"
    join = {team.company.sql: "{company}", team.person.sql: "{person}"}
    if team.role:
        join[team.role.sql] = role_as_sql(team.role)
    changed = [one for one in join if one != team.person.sql]
    join |= {one.sql: for_setup(one, team, tables) for one in tables[team.members] if one.needed and one.sql not in join}
    members = insert(team.members, join)
    if team.person.by_itself:  # one company for each person, and the app may have made the row already
        members += f" on conflict ({team.person.sql}) do update set {', '.join(f'{one} = excluded.{one}' for one in changed)}"
    else:
        members += " on conflict do nothing"
    if team.role and team.role.copied and team.role.label:  # the new roles are not in the table yet, as far as the same statement can see
        table = team.role.label.split(" from ", 1)[1].split(" where ", 1)[0]
        inside = team.role.label.replace(f" from {table} ", " from roles ")
        inside = re.sub(r" where .*? and ", " where ", inside, count=1)
        members = f"with {team.role.copied} {members.replace(team.role.label, inside)}"
    if team.role is None and team.given:
        members = f"with given as ({give_role(team.given, tables[team.given.table])}) {members}"
    about = f"where {team.company.sql} = {{company}} and {team.person.sql} = {{person}}"
    keeps_row = team.person.by_itself and team.company.may_be_empty
    has = f"select exists (select from {named(team.members)} {about} and {team.role.sql} = {role_as_sql(team.role)})" if team.role else has_role(team.given) if team.given else None
    return Setup(
        company=add,
        join=members,
        check=has,
        leave=f"update {named(team.members)} set {team.company.sql} = null {about}" if keeps_row else f"delete from {named(team.members)} {about}",
        clean=clean,
    )


def setup_for(given: Given, columns: list[Field]) -> Setup:
    """Without companies, joining only means to get the role, and leaving to lose it."""
    join = give_role(given, columns)
    if given.person.by_itself:
        join = join.removesuffix("do nothing") + f"({given.person.sql}) do update set {given.role.sql} = excluded.{given.role.sql}"
        back = None if given.role.needed else f"update {named(given.table)} set {given.role.sql} = default where {given.person.sql} = {{person}}"
        return Setup(join=join, check=has_role(given), leave=back)
    leave = f"delete from {named(given.table)} where {given.person.sql} = {{person}} and {given.role.sql} = {role_as_sql(given.role, given.without)}"
    return Setup(join=join, check=has_role(given), leave=leave)


def setup_in_token(field_name: str) -> Setup:
    return Setup(
        join=f"update auth.users set raw_app_meta_data = raw_app_meta_data || jsonb_build_object('{field_name}', {{role}}::text) where id = {{person}}",
        leave=f"update auth.users set raw_app_meta_data = raw_app_meta_data - '{field_name}' where id = {{person}}",
    )


def in_order(tables: Tables) -> list[str]:
    """Tables that others point to come first, because their examples are needed."""
    found: list[str] = []

    def add(table: str, way: tuple[str, ...]) -> None:
        if table in found or table in way or table not in tables:
            return
        for one in tables[table]:
            for above in (one.points_to, one.behind):
                if above:
                    add(above, (*way, table))
        found.append(table)

    for table in tables:
        add(table, ())
    return found
