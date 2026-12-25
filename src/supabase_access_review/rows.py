"""
The rows of the review: which they are, how they were at the start, and how they are put back and removed.

A review works in a database with other people's data. So before it adds anything, it writes down the keys of all rows that are
there. A row from that list is never removed, whatever the file says. The list stands in a schema of its own, which is removed at
the end. If the review is stopped by force, the next one finds it there and knows what belongs to whom.

What stands in the rows is noted as well. If the app gives one to the review, such as the next free invitation, it is given back
as it was. On a project elsewhere these notes belong to the connection and are gone with it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from .project import ProjectError, name

State = dict[str, dict[str, str]]
"""Rows as JSON, by table and key."""

Sign = dict[str, Any]
"""{"column": ..., "among": [...]} for a value that only the review has, or {"key": {...}} for one row."""
Signs = Callable[[str], list[Sign]]
"""How to know a row of the review in a table by itself. Whatever hangs on such a row is one as well."""

NOTES = "access_review"
"""The schema in which a review writes down what was there before."""

ACCOUNTS = "auth.users"
USER_LIKE = re.compile(r"^(user|owner|author|creator|auth|auth_user)_?id$|^(created|owned|added|uploaded)_?by(_?id)?$|^(uid|user|owner|author|creator)$", re.IGNORECASE)
"""How a column is usually called that names an account. Many apps do not tell the database that it does."""
MANY = 50_000
"""Of a table with more rows than this only the keys are remembered."""
NOT_OURS = "^(auth|storage|realtime|vault|extensions|net|cron|graphql|graphql_public|pgbouncer|information_schema|pg_.*|pgsodium.*|supabase_.*|access_review|_.*)$"


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    writable: bool
    """Somebody can give it a value."""
    stored: bool
    """It is no result of the others."""
    may_be_empty: bool = True


@dataclass
class Shape:
    """What the database says about a table."""

    key: list[str]
    """The primary key, or else columns that are unique and never empty. Without either a row is known by all that stands in it."""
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
        self.taken: set[tuple[str, str]] = set()
        """Rows that were there before and that belong to somebody or something of the review now, as of the last look."""
        self.unsure: set[tuple[str, str]] = set()
        """New ones in a table without a key, where one that was there before is gone. It may be the same one."""
        self.aside: dict[str, Shape] = {}
        """Other tables of the app. A trigger can change them too."""
        self.everything = False
        self.noted = False
        """Whether it is known what stood in the rows, and not only which ones were there."""
        self.numbers: dict[str, int] = {}
        """Under which number the notes about a table stand."""
        self.put_back: dict[str, int] = {}
        """How many rows of others something in the app had changed."""
        self._ask: bytes = b""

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
                self.shapes[link.table] = shape(db, link.table)
                todo.append(link.table)

    @staticmethod
    def _that_name_accounts(db: psycopg.Connection[Any]) -> list[str]:
        rows = db.execute(
            "select n.nspname || '.' || c.relname, array_agg(a.attname::text) from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped where c.relkind in ('r', 'p') and not c.relispartition and n.nspname !~ %s "
            "group by 1 order by 1",
            [NOT_OURS],
        ).fetchall()
        return [table for table, columns in rows if any(map(USER_LIKE.search, columns))]

    # What was there before ----------------------------------------------------------------------------------------------------

    def remember(self, db: psycopg.Connection[Any], run: str, *, everything: bool) -> None:
        """
        The keys of all rows. Besides its own tables these are the ones that they point to, and with [everything] all others of
        the app. Then, on somebody's own computer, all that stands in the rows is written down in the same place.
        """
        self.everything = everything
        if everything:
            tables = db.execute(
                "select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                "where c.relkind in ('r', 'p') and not c.relispartition and n.nspname !~ %s order by 1",
                [NOT_OURS],
            ).fetchall()
            others = [table for (table,) in tables]
        else:
            others = [one for one, found in self.links.items() if any(link.table in self.shapes for link in found) and not re.match(NOT_OURS, one.split(".", 1)[0])]
        self.aside = {table: shape(db, table) for table in others if table not in self.shapes}
        forms = {**self.shapes, **self.aside}
        self.numbers = {table: number for number, table in enumerate(forms)}
        with db.transaction():
            self.forget(db)
            db.execute(f"create schema {NOTES}")
            db.execute(f"create table {NOTES}.journal (run text, everything boolean, tables jsonb, signs jsonb, companies jsonb, clean text)")
            keys = [[table, form.key] for table, form in forms.items()]
            db.execute(f"insert into {NOTES}.journal values (%s, %s, %s, '{{}}', '[]', null)", [run, everything, Jsonb(keys)])
            for table, form in forms.items():
                whole = self._if_not_too_many(db, table) if everything else sql.SQL("null::text")
                query = sql.SQL("create unlogged table {} as select {} as key, {} as row from {} t")
                db.execute(query.format(self._before(table), key_text(form.key), whole, name(table)))
                db.execute(sql.SQL("create index on {} using hash (key)").format(self._before(table)))

    def remember_more(self, db: psycopg.Connection[Any]) -> None:
        """What stands in the rows, if that is only for this connection to know."""
        self.noted = True
        if self.everything:
            return
        for table, form in {**self.shapes, **self.aside}.items():
            db.execute(sql.SQL("drop table if exists {}").format(self._content(table)))
            query = sql.SQL("create temp table {} as select {} as key, {} as row from {} t")
            db.execute(query.format(sql.Identifier(f"review_before_{self.numbers[table]}"), key_text(form.key), self._if_not_too_many(db, table), name(table)))
            db.execute(sql.SQL("create index on {} using hash (key)").format(self._content(table)))

    @staticmethod
    def _if_not_too_many(db: psycopg.Connection[Any], table: str) -> sql.Composable:
        count = db.execute(sql.SQL("select count(*) from (select from {} limit {}) x").format(name(table), MANY + 1)).fetchone()
        return sql.SQL("to_jsonb(t)::text" if count and count[0] <= MANY else "null::text")

    def note(self, db: psycopg.Connection[Any], companies: list[Any], clean: str | None) -> None:
        """How to know the rows of this review, for the next one, should this one be stopped by force."""
        signs = {table: self.signs(table) for table in self.shapes}
        db.execute(f"update {NOTES}.journal set signs = %s, companies = %s, clean = %s", [Jsonb(signs), Jsonb([str(one) for one in companies]), clean])

    @staticmethod
    def forget(db: psycopg.Connection[Any]) -> None:
        db.execute(f"drop schema if exists {NOTES} cascade")

    @classmethod
    def of_earlier(cls, db: psycopg.Connection[Any], more: Signs) -> tuple[Rows, str, list[str], str | None] | None:
        """The rows of a review that was stopped by force, its name, its companies, and how these are removed. [more] are signs that hold for all."""
        there = db.execute("select to_regclass(%s) is not null", [f"{NOTES}.journal"]).fetchone()
        journal = db.execute(f"select run, everything, tables, signs, companies, clean from {NOTES}.journal").fetchone() if there and there[0] else None
        if journal is None:
            return None
        run, everything, tables, signs, companies, clean = journal
        numbers, shapes = {}, {}
        for number, (table, key) in enumerate(tables):
            with suppress(ProjectError):  # it is gone by now
                form = shape(db, table)
                if form.key == key:
                    numbers[table], shapes[table] = number, form
        found = cls(db, {table: form for table, form in shapes.items() if table in signs}, lambda table: [*signs.get(table, []), *more(table)])
        found.shapes = {table: form for table, form in found.shapes.items() if table in numbers}
        found.numbers, found.everything, found.noted = numbers, everything, everything
        return found, run, companies, clean

    def _before(self, table: str) -> sql.Identifier:
        return sql.Identifier(NOTES, f"before_{self.numbers[table]}")

    def _content(self, table: str) -> sql.Identifier:
        return self._before(table) if self.everything else sql.Identifier("pg_temp", f"review_before_{self.numbers[table]}")

    def _was_there(self, table: str) -> sql.Composable:
        # Not with "exists", for which the database would sometimes read the whole list each time.
        return sql.SQL("coalesce((select true from {} b where b.key = {} limit 1), false)").format(self._before(table), key_text(self.shapes[table].key))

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

    def _tests(self, table: str) -> list[sql.Composable]:
        kinds = {column.name: column.type for column in self.shapes[table].columns}
        signs = [sign for sign in self.signs(table) if (sign.get("column") in kinds if "column" in sign else sign["key"].keys() <= kinds.keys())]
        return [among(sign["column"], sign["among"], kinds[sign["column"]]) if "column" in sign else one_row(sign["key"]) for sign in signs if sign.get("among", True)]

    def _ours(self) -> sql.Composed:
        """
        All rows of the review, as one list for each table that can be used below: ours_0, ours_1, ... A row is in it by its signs,
        or because it hangs on one that is in the list of another table and is new. In each stand the columns that others point to,
        the key and the whole row as text, and whether it was there before.
        """
        lists, done = [], set()
        for table in self._in_order():
            tests = self._tests(table)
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
                    elif own := self._tests(parent):  # they point to each other
                        above = sql.SQL("select {} from {} t where {}").format(columns_of(link.points_to), name(parent), sql.SQL(" or ").join(own))
                        tests.append(sql.SQL("({}) in ({})").format(columns_of(link.columns), above))
            some = sql.SQL("({})").format(sql.SQL(" or ").join(tests)) if tests else sql.SQL("false")
            if itself:  # an answer to an answer to a comment
                some = sql.SQL(
                    "({some} or t.{mine} in (with recursive up(k) as (select t.{key} from {table} t where {some} "
                    "union select t.{key} from {table} t join up on t.{mine} = up.k) select k from up))"
                ).format(some=some, mine=sql.Identifier(itself.columns[0]), key=sql.Identifier(itself.points_to[0]), table=name(table))
            lists.append(
                sql.SQL("{} as materialized (select {}{} as review_key, to_jsonb(t)::text as review_row, {} as review_before from {} t where {})").format(
                    self._list(table),
                    sql.SQL("").join(sql.SQL("t.{}, ").format(sql.Identifier(column)) for column in sorted(wanted)),
                    key_text(self.shapes[table].key),
                    self._was_there(table),
                    name(table),
                    some,
                )
            )
            done.add(table)
        return sql.SQL("with ") + sql.SQL(", ").join(lists)

    def _list(self, table: str) -> sql.Identifier:
        return sql.Identifier(f"ours_{list(self.shapes).index(table)}")

    def _can_let_go(self, link: Link) -> bool:
        empty = {column.name for column in self.shapes[link.table].columns if column.may_be_empty}
        return bool(empty & set(link.columns))

    def forget_how(self) -> None:
        """The signs have changed, because something has been added."""
        self._ask = b""

    def now(self, db: psycopg.Connection[Any]) -> State:
        """All rows of the review, and in [taken] those of others that belong to it at the moment. All tables in one question."""
        found: State = {table: {} for table in self.shapes}
        self.taken = set()
        if not self.shapes:
            return found
        if not self._ask:
            parts = [sql.SQL("select {}, review_key, review_row, review_before from {}").format(sql.Literal(table), self._list(table)) for table in self.shapes]
            self._ask = (self._ours() + sql.SQL(" ") + sql.SQL(" union all ").join(parts)).as_bytes(db)
        for table, key, row, before in db.execute(self._ask).fetchall():
            if before:
                self.taken.add((table, key))
            else:
                found[table][key] = row
        return found

    def of_others(self, db: psycopg.Connection[Any]) -> set[tuple[str, str]]:
        """Rows that were there before and that somebody has given to the review, such as the next free task."""
        self.now(db)
        return self.taken

    # Putting back and removing ----------------------------------------------------------------------------------------------------

    def restore(self, db: psycopg.Connection[Any], now: State) -> None:
        with db.transaction():
            db.execute("set local session_replication_role = replica")  # no triggers, and rows in any order
            for table, rows in self.start.items():
                form, there = self.shapes[table], now[table]
                gone = [key for key in there if key not in rows] + [key for key, row in rows.items() if key in there and there[key] != row]
                self._drop(db, table, gone)
                for key, row in rows.items():
                    if there.get(key) != row:
                        self._write(db, table, form, row)
        self.give_back(db, self.taken)
        self.exchange(db)
        if self.now(db) != self.start:
            raise ProjectError("The rows of the review could not be put back after an attempt. The project is no longer as it was at the start")

    @staticmethod
    def _write(db: psycopg.Connection[Any], table: str, form: Shape, row: str) -> None:
        stored = sql.SQL(", ").join(sql.Identifier(column.name) for column in form.columns if column.stored)
        query = sql.SQL("insert into {0} ({1}) overriding system value select {1} from jsonb_populate_record(null::{0}, {2}::jsonb)")
        db.execute(query.format(name(table), stored, sql.Literal(row)))

    def held(self, db: psycopg.Connection[Any], people: list[str]) -> dict[str, list[str]]:
        """Who of them still has a row, and in which tables. It is somebody else's, and removing the account could remove it as well."""
        found: dict[str, list[str]] = {}
        for table, form in {**self.shapes, **self.aside}.items():
            for column in form.people if people else []:
                kind = next(one.type for one in form.columns if one.name == column)
                query = sql.SQL("select distinct t.{}::text from {} t where {}").format(sql.Identifier(column), name(table), among(column, people, kind))
                for (person,) in db.execute(query).fetchall():
                    found.setdefault(person, []).append(table)
        return found

    def exchange(self, db: psycopg.Connection[Any]) -> None:
        """
        In a table without a key, a row that the app has given to the review looks like a new one, and the old one is gone. So the
        most similar one of those that are gone takes its place again.
        """
        self.unsure = set()
        for table, form in self.shapes.items():
            if form.key or not (new := self.now(db)[table]):
                continue
            new = {key: row for key, row in new.items() if key not in self.start.get(table, {})}
            gone = self._gone(db, table)
            pairs = similar([row for row in gone if row is not None], new)
            self._swap(db, table, pairs)
            if None in gone:  # it was not noted what stood there
                self.unsure |= {(table, key) for key in new if key not in pairs}

    def _gone(self, db: psycopg.Connection[Any], table: str) -> list[str | None]:
        query = sql.SQL("select {} from {} b {} where not exists (select from {} t where {} = b.key)")
        content = sql.SQL("left join {} c on c.key = b.key").format(self._content(table)) if self.noted else sql.SQL("")
        rows = db.execute(query.format(sql.SQL("c.row" if self.noted else "null"), self._before(table), content, name(table), key_text([]))).fetchall()
        return [row for (row,) in rows]

    def _swap(self, db: psycopg.Connection[Any], table: str, pairs: dict[str, str]) -> None:
        """Another row for the one with the key."""
        with db.transaction():
            db.execute("set local session_replication_role = replica")
            self._drop(db, table, pairs)
            for row in pairs.values():
                self._write(db, table, self.shapes.get(table) or self.aside[table], row)

    def give_back(self, db: psycopg.Connection[Any], only: Iterable[tuple[str, str]] | None = None) -> list[str]:
        """
        Rows of others as they were at the start. With [only] these, else all in which something is different now. Says which
        could not be put back.
        """
        if not self.noted:
            return []
        failed = []
        keys: dict[str, list[str]] = {table: [] for table in ([*self.shapes, *self.aside] if only is None else [])}
        for table, key in only or ():
            keys.setdefault(table, []).append(key)
        for table, some in keys.items():
            form = self.shapes.get(table) or self.aside[table]
            try:
                if not form.key:
                    count = self._give_back_whole(db, table)
                else:
                    count = self._give_back_some(db, table, form, None if only is None else some)
            except psycopg.Error:
                failed.append(f"rows in {table}, which could not be put back")
                continue
            if only is None and count:
                self.put_back[table] = self.put_back.get(table, 0) + count
        return failed

    def _give_back_some(self, db: psycopg.Connection[Any], table: str, form: Shape, some: list[str] | None) -> int:
        test = sql.SQL("" if some is None else " and b.key = any ({})").format(sql.Literal(some))
        query = sql.SQL("select b.key, b.row, t is null from {} b left join {} t on {} = b.key where b.row is not null and to_jsonb(t)::text is distinct from b.row{}")
        with db.transaction():
            different = db.execute(query.format(self._content(table), name(table), key_text(form.key), test)).fetchall()
            db.execute("set local session_replication_role = replica")
            self._drop(db, table, [key for key, _, gone in different if not gone])
            for _, row, _ in different:
                self._write(db, table, form, row)
        return len(different)

    def _give_back_whole(self, db: psycopg.Connection[Any], table: str) -> int:
        gone = [row for row in self._gone(db, table) if row is not None]
        if not gone:
            return 0
        query = sql.SQL("select {}, to_jsonb(t)::text from {} t where not exists (select from {} b where b.key = {})")
        new = dict(db.execute(query.format(key_text([]), name(table), self._before(table), key_text([]))).fetchall())
        pairs = dict(zip(new, gone, strict=True)) if len(new) == len(gone) else similar(gone, new)
        self._swap(db, table, pairs)
        with db.transaction():
            db.execute("set local session_replication_role = replica")
            for row in gone:
                if row not in pairs.values():
                    self._write(db, table, self.shapes.get(table) or self.aside[table], row)
        return len(gone)

    def different(self, db: psycopg.Connection[Any]) -> list[str]:
        """Tables in which something of others is not as an earlier review had noted it, if it had."""
        found = []
        for table in self.numbers if self.everything else ():
            form = self.shapes.get(table) or self.aside.get(table) or shape(db, table)
            query = sql.SQL("select from {} b left join {} t on {} = b.key where b.row is not null and to_jsonb(t)::text is distinct from b.row limit 1")
            if db.execute(query.format(self._before(table), name(table), key_text(form.key))).rowcount:
                found.append(table)
        return found

    def borrowed(self, db: psycopg.Connection[Any]) -> list[str]:
        """
        Rows of others that a row of the review points to, such as a time slot, and that are different now. A trigger of the app
        may count there. On a project that others work with nobody knows who it was, so this is only told.
        """
        found = []
        for parent, links_to in self.links.items():
            if parent not in self.shapes and parent not in self.aside:
                continue
            tests = []
            for link in links_to:
                rows = [json.loads(row) for row in self.start.get(link.table, {}).values()]
                tests += [one_row(dict(zip(link.points_to, values, strict=True))) for one in rows if None not in (values := [one[column] for column in link.columns])]
            if not tests:
                continue
            form = self.shapes.get(parent) or self.aside[parent]
            query = sql.SQL("select count(*) from {} t join {} b on b.key = {} where ({}) and b.row is not null and to_jsonb(t)::text <> b.row")
            count = db.execute(query.format(name(parent), self._content(parent), key_text(form.key), sql.SQL(" or ").join(tests))).fetchone()
            if count and count[0]:
                found.append(f"{count[0]} rows in {parent} that the review only pointed to are different now. A trigger of the app or somebody else has changed them")
        return found

    def _drop(self, db: psycopg.Connection[Any], table: str, keys: Iterable[str]) -> None:
        columns, wanted = (self.shapes.get(table) or self.aside[table]).key, list(keys)
        for some in (wanted[start : start + 100] for start in range(0, len(wanted), 100)):
            if columns:
                rows = [one_row(dict(zip(columns, json.loads(key, parse_int=str, parse_float=str), strict=True))) for key in some]
                db.execute(sql.SQL("delete from {} t where {}").format(name(table), sql.SQL(" or ").join(rows)))
            else:
                db.execute(sql.SQL("delete from {} t where {} = any ({})").format(name(table), key_text([]), sql.Literal(some)))

    def remove(self, db: psycopg.Connection[Any], people: list[str]) -> list[str]:
        """Everything of this review. Says what of others could not be given back as it was."""
        self.exchange(db)
        self.now(db)
        self.give_back(db, self.taken)
        told = self._let_go(db, people)
        for _ in range(5):  # what hangs on something that hangs on something ...
            found = self.now(db)
            stay = self.unsure | self._what_others_need(db, found)
            now = {table: [key for key in rows if (table, key) not in stay] for table, rows in found.items()}
            if not any(now.values()):
                break
            with db.transaction():
                db.execute("set local session_replication_role = replica")
                for table, rows in now.items():
                    self._drop(db, table, rows)
        for table in sorted({table for table, _ in self.taken}):
            count = sum(one == table for one, _ in self.taken)
            told.append(f"{count} rows in {table}, which the app had given to the review. They have to belong to somebody, so what they belong to now stays")
        return told

    def _what_others_need(self, db: psycopg.Connection[Any], now: State) -> set[tuple[str, str]]:
        """New rows without which a row of others could not be, such as the profile that a customer was given to."""
        found: set[tuple[str, str]] = set()
        todo: list[tuple[str, dict[str, Any]]] = []
        for table, key in self.taken:
            query = sql.SQL("select to_jsonb(t)::text from {} t where {} = {}").format(name(table), key_text(self.shapes[table].key), sql.Literal(key))
            todo += [(table, json.loads(row)) for (row,) in db.execute(query).fetchall()]
        while todo:
            table, row = todo.pop()
            for parent, links_to in self.links.items():
                for link in links_to if parent in self.shapes else ():
                    if link.table != table:
                        continue
                    wanted = [row[column] for column in link.columns]
                    for key, above in now[parent].items():
                        fields = json.loads(above)
                        if (parent, key) not in found and None not in wanted and [fields[column] for column in link.points_to] == wanted:
                            found.add((parent, key))
                            todo.append((parent, fields))
        return found

    def _let_go(self, db: psycopg.Connection[Any], people: list[str]) -> list[str]:
        """
        Rows of others that still point to a row or to an account of the review, because nobody has noted what stood there. Where
        they can be without it they are set free. They are not removed with it, whatever the app would do with them.
        """
        told = []
        ours = self._ours() if self.shapes else sql.SQL("")
        for parent, found in self.links.items():
            for link in found:
                if link.table in self.shapes and parent in self.shapes:
                    above = sql.SQL("select {} from {} t where not t.review_before").format(columns_of(link.points_to), self._list(parent))
                    told += self._set_free(db, ours, link.table, link.columns, sql.SQL("({}) in ({})").format(columns_of(link.columns), above))
        for table, form in self.shapes.items():
            for column in form.columns:
                if people and column.name in form.people:
                    told += self._set_free(db, ours, table, (column.name,), among(column.name, people, column.type))
        return told

    def _set_free(self, db: psycopg.Connection[Any], ours: sql.Composable, table: str, columns: tuple[str, ...], test: sql.Composable) -> list[str]:
        form = self.shapes[table]
        empty = [column.name for column in form.columns if column.may_be_empty and column.name in columns]
        if not empty:
            return []
        parts = sql.SQL(", ").join(sql.SQL("{} = null").format(sql.Identifier(column)) for column in empty)
        theirs = self._was_there(table)
        if not form.key and (unsure := [key for one, key in self.unsure if one == table]):
            theirs = sql.SQL("({} or {} = any ({}))").format(theirs, key_text([]), sql.Literal(unsure))
        try:
            with db.transaction():
                db.execute("set local session_replication_role = replica")
                count = db.execute(sql.SQL("{} update {} t set {} where {} and {}").format(ours, name(table), parts, test, theirs)).rowcount
        except psycopg.errors.IntegrityError:
            return []  # whoever has it is not removed then
        return [f"{count} rows in {table}, which the app had given to the review. They belong to nobody again, and anything else in them may be different"] if count else []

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
        "select attname, format_type(atttypid, atttypmod), attgenerated = '' and attidentity <> 'a', attgenerated = '', not attnotnull from pg_attribute "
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
        key = other_key(db, table, oid)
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


def other_key(db: psycopg.Connection[Any], table: str, oid: int) -> list[tuple[str]]:
    """Columns that are unique together and never empty, for a table without a primary key."""
    found = db.execute(
        "select array_agg(a.attname::text order by k.o) from pg_index i join lateral unnest(i.indkey) with ordinality k(n, o) on true "
        "join pg_attribute a on a.attrelid = i.indrelid and a.attnum = k.n "
        "where i.indrelid = %s and i.indisunique and i.indisvalid and i.indpred is null and i.indexprs is null "
        "group by i.indexrelid order by bool_and(a.attnotnull) desc, count(*)",
        [oid],
    ).fetchall()
    for (columns,) in found:
        empty = sql.SQL(" or ").join(sql.SQL("t.{} is null").format(sql.Identifier(column)) for column in columns)
        if db.execute(sql.SQL("select from {} t where {} limit 1").format(name(table), empty)).rowcount == 0:
            return [(column,) for column in columns]
    return []


def similar(gone: list[str], new: dict[str, str]) -> dict[str, str]:
    """For each new row the one that is gone and has most in common with it, if that is at least half of it."""
    left, pairs = list(gone), {}
    for key, row in new.items():
        fields = json.loads(row)
        common = {one: sum(value == fields.get(column) for column, value in json.loads(one).items()) for one in left}
        best = max(common, key=lambda one: common[one], default=None)
        if best is not None and 2 * common[best] >= len(fields):
            pairs[key] = best
            left.remove(best)
    return pairs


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
    return sql.SQL("jsonb_build_array({})::text").format(columns_of(key)) if key else sql.SQL("md5(to_jsonb(t)::text)")


def quoted(table: str) -> str:
    return ".".join('"' + part.replace('"', '""') + '"' for part in table.split(".", 1))


def adapted(value: Any, kind: str = "") -> Any:
    """A list is JSON, or text such as {a,b} for a column with a list in it, of which the database knows the type."""
    if isinstance(value, list) and kind.endswith("[]"):
        return "{" + ",".join("null" if one is None else adapted(one, kind) if isinstance(one, list) else json.dumps(str(one), ensure_ascii=False) for one in value) + "}"
    return Jsonb(value) if isinstance(value, dict | list) else value
