"""
The rows of the review: which they are, how they were at the start, and how they are put back and removed.

A review works in a database with other people's data. So before it adds anything, it writes down the keys of all rows that are
there, in tables that belong to its own connection and are gone with it. A row from that list is never removed, whatever the
file says and whatever a function of the app has done to it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from .project import ProjectError, name

State = dict[str, dict[str, str]]
"""Rows as JSON, by table and key."""

Signs = Callable[[str], list[sql.Composable]]
"""How to know a row of the review in a table by itself. Whatever hangs on such a row is one as well."""

ACCOUNTS = "auth.users"
USER_LIKE = re.compile(r"^(user|owner|author|creator|auth|auth_user)_?id$|^(created|owned|added|uploaded)_?by(_?id)?$|^(uid|user|owner|author|creator)$", re.IGNORECASE)
"""How a column is usually called that names an account. Many apps do not tell the database that it does."""
NOT_OURS = "^(auth|storage|realtime|vault|extensions|net|cron|graphql|graphql_public|pgbouncer|information_schema|pg_.*|pgsodium.*|supabase_.*|_.*)$"


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    writable: bool
    """Somebody can give it a value."""
    stored: bool
    """It is no result of the others."""


@dataclass
class Shape:
    """What the database says about a table."""

    key: list[str]
    columns: list[Column]
    protected: bool
    people: list[str]
    """Columns that name an account."""
    points: list[str]
    """Columns that point to another table or name an account."""
    constraints: frozenset[str] = frozenset()
    view: str = ""
    """If it is no table: view, view_as_asker (security_invoker) or materialized_view."""


@dataclass(frozen=True)
class Link:
    """A table that points to another one."""

    table: str
    columns: tuple[str, ...]
    points_to: tuple[str, ...]
    when_removed: str
    """a and r: refuse, c: remove as well, n: set null, d: set default"""


class Rows:
    def __init__(self, db: psycopg.Connection[Any], shapes: dict[str, Shape], signs: Signs) -> None:
        self.listed = [table for table, form in shapes.items() if not form.view]
        self.signs = signs
        self.links = links(db)
        self.shapes = {table: shapes[table] for table in self.listed}
        self._add_what_hangs_on_them(db)
        self.start: State = {}
        self._asks: dict[bool, bytes] = {}

    def _add_what_hangs_on_them(self, db: psycopg.Connection[Any]) -> None:
        """Tables that point to one in the file or to an account. The app writes there by itself, and removing a row reaches them."""
        for table in self._that_name_accounts(db):
            if table not in self.shapes:
                self.shapes[table] = shape(db, table)
        todo = [*self.shapes, ACCOUNTS]
        while todo:
            for link in self.links.get(todo.pop(), []):
                if link.table in self.shapes or re.match(NOT_OURS, link.table.split(".", 1)[0]):
                    continue
                try:
                    self.shapes[link.table] = shape(db, link.table)
                except ProjectError:  # without a primary key
                    continue
                todo.append(link.table)

    @staticmethod
    def _that_name_accounts(db: psycopg.Connection[Any]) -> list[str]:
        rows = db.execute(
            "select n.nspname || '.' || c.relname, array_agg(a.attname::text) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped where c.relkind in ('r', 'p') and not c.relispartition and n.nspname !~ %s "
            "and exists (select from pg_index i where i.indrelid = c.oid and i.indisprimary) group by 1 order by 1",
            [NOT_OURS],
        ).fetchall()
        return [table for table, columns in rows if any(map(USER_LIKE.search, columns))]

    # What was there before ----------------------------------------------------------------------------------------------------

    def remember(self, db: psycopg.Connection[Any]) -> None:
        for table, form in self.shapes.items():
            before = self._before(table)
            db.execute(sql.SQL("drop table if exists pg_temp.{}").format(before))
            db.execute(sql.SQL("create temp table {} as select {} as key from {} t").format(before, key_text(form.key), name(table)))
            db.execute(sql.SQL("create index on pg_temp.{} using hash (key)").format(before))

    def _before(self, table: str) -> sql.Identifier:
        return sql.Identifier(f"review_before_{list(self.shapes).index(table)}")

    def _was_there(self, table: str) -> sql.Composable:
        return sql.SQL("exists (select from pg_temp.{} b where b.key = {})").format(self._before(table), key_text(self.shapes[table].key))

    # Which rows are ours ---------------------------------------------------------------------------------------------------------

    def _in_order(self) -> list[str]:
        """Tables that others point to come first, as far as they do not point to each other in a circle."""
        above: dict[str, list[str]] = {}
        for parent, found in self.links.items():
            for link in found:
                above.setdefault(link.table, []).append(parent)
        order: list[str] = []
        begun: set[str] = set()

        def add(table: str) -> None:
            if table in begun or table not in self.shapes:
                return
            begun.add(table)
            for parent in above.get(table, []):
                add(parent)
            order.append(table)

        for table in self.shapes:
            add(table)
        return order

    def _ours(self, signs: Signs, *, remembered: bool = True) -> sql.Composed:
        """
        All rows of the review, as one list for each table that can be used below: ours_0, ours_1, ... A row is in it by its signs,
        or because it hangs on one that is in the list of another table and is new. In each stand the columns that others point to,
        the key and the whole row as text, and whether it was there before. Nobody knows that ([remembered]) after an earlier
        review that has ended without cleaning up.
        """
        lists, done = [], set()
        for table in self._in_order():
            tests = signs(table)
            itself = None
            wanted = {*self.shapes[table].key, *(column for link in self.links.get(table, []) for column in link.points_to)}
            for parent, found in self.links.items():
                for link in found:
                    if link.table != table or parent not in self.shapes:
                        continue
                    if parent == table:
                        itself = link if len(link.columns) == 1 else itself
                    elif parent in done:
                        above = sql.SQL("select {} from {} t where not t.review_before").format(columns_of(link.points_to), self._list(parent))
                        tests.append(sql.SQL("({}) in ({})").format(columns_of(link.columns), above))
                    elif own := signs(parent):  # they point to each other
                        above = sql.SQL("select {} from {} t where {}").format(columns_of(link.points_to), name(parent), sql.SQL(" or ").join(own))
                        tests.append(sql.SQL("({}) in ({})").format(columns_of(link.columns), above))
            some = sql.SQL("({})").format(sql.SQL(" or ").join(tests)) if tests else sql.SQL("false")
            if itself:  # an answer to an answer to a comment
                some = sql.SQL(
                    "({some} or t.{mine} in (with recursive up(k) as (select t.{key} from {table} t where {some} "
                    "union select t.{key} from {table} t join up on t.{mine} = up.k) select k from up))"
                ).format(some=some, mine=sql.Identifier(itself.columns[0]), key=sql.Identifier(itself.points_to[0]), table=name(table))
            lists.append(
                sql.SQL("{} as materialized (select {}, {} as review_key, to_jsonb(t)::text as review_row, {} as review_before from {} t where {})").format(
                    self._list(table),
                    columns_of(sorted(wanted)),
                    key_text(self.shapes[table].key),
                    self._was_there(table) if remembered else sql.SQL("false"),
                    name(table),
                    some,
                )
            )
            done.add(table)
        return sql.SQL("with ") + sql.SQL(", ").join(lists)

    def _list(self, table: str) -> sql.Identifier:
        return sql.Identifier(f"ours_{list(self.shapes).index(table)}")

    def _ask(self, db: psycopg.Connection[Any], *, before: bool) -> State:
        """All tables in one question."""
        if before not in self._asks and self.shapes:
            parts = [
                sql.SQL("select {}, review_key, review_row from {} where {} review_before").format(sql.Literal(table), self._list(table), sql.SQL("" if before else "not"))
                for table in self.shapes
            ]
            self._asks[before] = (self._ours(self.signs) + sql.SQL(" ") + sql.SQL(" union all ").join(parts)).as_bytes(db)
        found: State = {table: {} for table in self.shapes}
        for table, key, row in db.execute(self._asks[before]).fetchall() if self.shapes else []:
            found[table][key] = row
        return found

    def forget_how(self) -> None:
        """The signs have changed, because something has been added."""
        self._asks = {}

    def now(self, db: psycopg.Connection[Any]) -> State:
        return self._ask(db, before=False)

    def of_others(self, db: psycopg.Connection[Any]) -> set[tuple[str, str]]:
        """Rows that were there before and that somebody has given to the review, such as the next free task."""
        return {(table, key) for table, rows in self._ask(db, before=True).items() for key in rows}

    # Putting back and removing ----------------------------------------------------------------------------------------------------

    def restore(self, db: psycopg.Connection[Any], now: State) -> None:
        with db.transaction():
            db.execute("set local session_replication_role = replica")  # no triggers, and rows in any order
            for table, rows in self.start.items():
                form, there = self.shapes[table], now[table]
                gone = [key for key in there if key not in rows] + [key for key, row in rows.items() if key in there and there[key] != row]
                self._drop(db, table, gone)
                stored = sql.SQL(", ").join(sql.Identifier(column.name) for column in form.columns if column.stored)
                for key, row in rows.items():
                    if there.get(key) != row:
                        db.execute(
                            sql.SQL("insert into {0} ({1}) overriding system value select {1} from jsonb_populate_record(null::{0}, {2}::jsonb)").format(
                                name(table), stored, sql.Literal(row)
                            )
                        )
        if self.now(db) != self.start:
            raise ProjectError("The rows of the review could not be put back after an attempt. The project is no longer as it was at the start")

    def _drop(self, db: psycopg.Connection[Any], table: str, keys: Iterable[str]) -> None:
        columns, wanted = self.shapes[table].key, list(keys)
        for some in (wanted[start : start + 100] for start in range(0, len(wanted), 100)):
            rows = [one_row(dict(zip(columns, json.loads(key, parse_int=str, parse_float=str), strict=True))) for key in some]
            db.execute(sql.SQL("delete from {} t where {}").format(name(table), sql.SQL(" or ").join(rows)))

    def remove(self, db: psycopg.Connection[Any]) -> list[str]:
        """Everything of this review. Says what is still there."""
        self._let_go(db)
        for _ in range(5):  # what hangs on something that hangs on something ...
            now = self.now(db)
            if not any(now.values()):
                break
            with db.transaction():
                db.execute("set local session_replication_role = replica")
                for table, rows in now.items():
                    self._drop(db, table, rows)
        kept = self._ask(db, before=True)
        return [f"{len(rows)} rows in {table} that were there before, and that the app has given to the review" for table, rows in kept.items() if rows]

    def _let_go(self, db: psycopg.Connection[Any]) -> None:
        """Rows of others that point to one of ours and may be empty there: what the database itself would do."""
        ours = self._ours(self.signs) if self.shapes else sql.SQL("")
        for parent, found in self.links.items():
            for link in found:
                if link.when_removed != "n" or link.table not in self.shapes or parent not in self.shapes:
                    continue
                parts = sql.SQL(", ").join(sql.SQL("{} = null").format(sql.Identifier(column)) for column in link.columns)
                query = sql.SQL("{} update {} t set {} where ({}) in (select {} from {} t where not t.review_before) and {}")
                query_of_link = query.format(ours, name(link.table), parts, columns_of(link.columns), columns_of(link.points_to), self._list(parent), self._was_there(link.table))
                try:
                    with db.transaction():
                        db.execute("set local session_replication_role = replica")
                        db.execute(query_of_link)
                except psycopg.errors.NotNullViolation:
                    continue  # told with the others at the end

    def remove_earlier(self, db: psycopg.Connection[Any], signs: Signs) -> None:
        """What carries the mark of a review that was killed, and what hangs on it. What was only given to its accounts is left to the app."""
        if not self.shapes:
            return
        ours = self._ours(signs, remembered=False)
        for table in reversed(self._in_order()):
            key = self.shapes[table].key
            with db.transaction():
                db.execute("set local session_replication_role = replica")
                db.execute(sql.SQL("{} delete from {} t where ({}) in (select {} from {} t)").format(ours, name(table), columns_of(key), columns_of(key), self._list(table)))

    def traces(self, db: psycopg.Connection[Any], words: list[str], *, everywhere: bool) -> list[str]:
        """Looks through the tables of the app for anything of the review that no key leads to."""
        tables = db.execute(
            "select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where c.relkind in ('r', 'p') and not c.relispartition and n.nspname !~ %s and (%s or c.reltuples < 50000) order by 1",
            [NOT_OURS, everywhere],
        ).fetchall()
        found = []
        for (table,) in tables:
            count = db.execute(sql.SQL("select count(*) from {} t where t::text ~ {}").format(name(table), sql.Literal("|".join(map(re.escape, words))))).fetchone()
            if count and count[0]:
                found.append(f"{count[0]} rows in {table} that the app itself has written")
        return found


# Out of the catalogue ----------------------------------------------------------------------------------------------------------------


def links(db: psycopg.Connection[Any]) -> dict[str, list[Link]]:
    """Which tables point to which, for the whole database."""
    columns = "(select array_agg(x.attname::text order by k.o) from unnest(c.{0}) with ordinality k(n, o) join pg_attribute x on x.attrelid = c.{1} and x.attnum = k.n)"
    rows = db.execute(
        "select f.nspname || '.' || b.relname, n.nspname || '.' || a.relname, c.confdeltype::text, "
        f"{columns.format('conkey', 'conrelid')}, {columns.format('confkey', 'confrelid')} "
        "from pg_constraint c join pg_class a on a.oid = c.conrelid join pg_namespace n on n.oid = a.relnamespace "
        "join pg_class b on b.oid = c.confrelid join pg_namespace f on f.oid = b.relnamespace where c.contype = 'f' and c.conparentid = 0"
    ).fetchall()
    found: dict[str, list[Link]] = {}
    for points_at, table, when_removed, mine, theirs in rows:
        found.setdefault(points_at, []).append(Link(table, tuple(mine), tuple(theirs), when_removed))
    return found


def shape(db: psycopg.Connection[Any], table: str) -> Shape:
    row = db.execute(
        "select c.oid, c.relrowsecurity, c.relkind::text, coalesce(c.reloptions::text ~* 'security_invoker=(true|on|1|yes)', false) from pg_class c where c.oid = to_regclass(%s)",
        [quoted(table)],
    ).fetchone()
    if row is None:
        raise ProjectError(f"tables.{table}: there is no such table")
    oid, protected, kind, as_asker = row
    columns = db.execute(
        "select attname, format_type(atttypid, atttypmod), attgenerated = '' and attidentity <> 'a', attgenerated = '' from pg_attribute "
        "where attrelid = %s and attnum > 0 and not attisdropped order by attnum",
        [oid],
    ).fetchall()
    key = db.execute(
        "select a.attname from pg_index i join lateral unnest(i.indkey) with ordinality k(n, o) on true "
        "join pg_attribute a on a.attrelid = i.indrelid and a.attnum = k.n where i.indrelid = %s and i.indisprimary order by k.o",
        [oid],
    ).fetchall()
    if kind in ("v", "m"):
        view = "materialized_view" if kind == "m" else "view_as_asker" if as_asker else "view"
        return Shape([], [Column(*column) for column in columns], False, [], [], view=view)
    if not key:
        raise ProjectError(f'tables.{table}: it has no primary key, so the review cannot name a single row. Put it under "leave_out"')
    points = db.execute(
        "select distinct a.attname, c.confrelid = 'auth.users'::regclass from pg_constraint c join pg_attribute a on a.attrelid = c.conrelid and a.attnum = any (c.conkey) "
        "where c.conrelid = %s and c.contype = 'f' order by 1",
        [oid],
    ).fetchall()
    linked = {one for one, _ in points}
    usual = [one for one, kind, *_ in columns if one not in linked and USER_LIKE.search(one) and kind.startswith(("uuid", "text", "character"))]
    constraints = db.execute(
        "select conname from pg_constraint where conrelid = %s union select x.relname from pg_index i join pg_class x on x.oid = i.indexrelid where i.indrelid = %s", [oid, oid]
    ).fetchall()
    return Shape(
        key=[one for (one,) in key],
        columns=[Column(*column) for column in columns],
        protected=protected,
        people=[*(one for one, person in points if person), *usual],
        points=[*(one for one, _ in points), *usual],
        constraints=frozenset(one for (one,) in constraints),
    )


# Pieces of SQL -----------------------------------------------------------------------------------------------------------------------


def columns_of(columns: Iterable[str]) -> sql.Composable:
    return sql.SQL(", ").join(sql.SQL("t.{}").format(sql.Identifier(column)) for column in columns)


def among(column: str, values: Iterable[str], kind: str = "") -> sql.Composed:
    """Compared as what it is, where that is possible. In a table with a million rows, making a text of each takes ten times as long."""
    wanted = list(dict.fromkeys(values))
    as_it_is = kind.startswith(("text", "character")) and not kind.endswith("[]")
    as_it_is |= kind == "uuid" and all(re.fullmatch("[0-9a-f-]{36}", one) for one in wanted)
    if digits := {"bigint": 18, "integer": 9, "smallint": 4}.get(kind):
        as_it_is = all(re.fullmatch(rf"-?\d{{1,{digits}}}", one) for one in wanted)
    return sql.SQL("t.{}{} in ({})").format(sql.Identifier(column), sql.SQL("" if as_it_is else "::text"), sql.SQL(", ").join(map(sql.Literal, wanted)))


def one_row(key: dict[str, Any]) -> sql.Composed:
    """The same row by its key. The values are given as text, so that the database reads them as the type of the column."""
    return sql.SQL("({})").format(sql.SQL(" and ").join(sql.SQL("t.{} = {}").format(sql.Identifier(column), sql.Literal(str(value))) for column, value in key.items()))


def where(key: dict[str, Any]) -> sql.Composable:
    return sql.SQL(" and ").join(sql.SQL("t.{} = {}").format(sql.Identifier(column), sql.Literal(value)) for column, value in key.items())


def key_text(key: list[str]) -> sql.Composable:
    return sql.SQL("jsonb_build_array({})::text").format(columns_of(key))


def quoted(table: str) -> str:
    return ".".join('"' + part.replace('"', '""') + '"' for part in table.split(".", 1))


def values_of(row: str) -> set[str]:
    """What stands in the fields of a row, as text."""
    fields: dict[str, Any] = json.loads(row)
    return {str(value) for value in fields.values() if value is not None}


def adapted(value: Any, kind: str = "") -> Any:
    """A list is JSON, or text such as {a,b} for a column with a list in it, of which the database knows the type."""
    if isinstance(value, list) and kind.endswith("[]"):
        return "{" + ",".join("null" if one is None else adapted(one, kind) if isinstance(one, list) else json.dumps(str(one), ensure_ascii=False) for one in value) + "}"
    return Jsonb(value) if isinstance(value, dict | list) else value
