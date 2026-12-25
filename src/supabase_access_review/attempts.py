"""
Trying one thing as one caller, at two layers.

"api" is the way everybody on the internet has: the project's own address, the public key and a real token. "database" asks the
database with the same token and leaves out what the API or the app's functions check on the way. An app is only as tight as the
database under it, and a function that asks twice hides that the rule below it has gone.

An answer alone proves nothing. Supabase answers a change that was not permitted with success and no rows. So what counts is what
is there afterwards, read as the owner of the database.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, replace
from enum import Enum
from functools import partial
from typing import Any
from urllib.parse import quote

import httpx
import psycopg
from psycopg import sql

from . import __version__
from .guess import fields, from_a_list
from .policy import ANYONE, PLACE, SELF, SIGNED_IN, Function, Policy
from .project import PROTOCOL, Caller, ProjectError, name
from .record import Kind
from .rows import ACCOUNTS, State, adapted, quoted, where
from .stage import ALIVE, Stage, first_line


class Result(str, Enum):
    DONE = "done"
    NOTHING = "nothing"  # answered, without effect
    REFUSED = "refused"
    BLOCKED = "blocked"  # something else was in the way, so it says nothing about permissions


@dataclass(frozen=True)
class Attempt:
    layer: str
    result: Result
    told: str
    """What came back, in short: HTTP 200, 0 rows."""
    same: bool = False
    """The value that is there already was written again, because the review knows no other. A trigger may still guard it."""
    changed: bool = False
    """Something of the review was different afterwards, and was put back."""
    kept: bool = False
    """It got as far as the row, and a trigger has silently kept the old value."""


@dataclass(frozen=True)
class Task:
    """What is tried, without who tries it."""

    kind: Kind
    thing: str
    action: str  # read, add, change, move, remove, call
    column: str | None = None

    @property
    def id(self) -> str:
        return ".".join(part for part in (self.kind, self.thing, self.action, self.column) if part)


def expected(policy: Policy, task: Task, caller: Caller) -> bool:
    """What the table of permissions says. Whatever is not in it is refused."""
    owner: str | None = None
    if task.kind == "table":
        table = policy.tables[task.thing]
        owner = table.belongs_to
        if task.action == "move":
            return False
        if task.action == "add_for":  # with "signed_in" everybody may add something, but only in their own name
            return caller.role in table.add and caller.kind in ("role", "colleague", "assistant")
        if task.action == "change":
            who = table.change.get(str(task.column), []) if isinstance(table.change, dict) else table.change
        else:
            who = getattr(table, task.action)
        for_assistant = task.action in table.assistant
    elif task.kind == "file":
        bucket = policy.files[task.thing]
        owner, who, for_assistant = bucket.belongs_to, getattr(bucket, task.action), task.action in bucket.assistant
    elif task.kind == "function":
        who, for_assistant = policy.functions[task.thing].call, policy.functions[task.thing].assistant
    else:
        assert policy.assistant is not None
        who, for_assistant = policy.assistant.tools[task.thing].call, True
    assistant = caller.kind in ("assistant", "other_assistant")
    if assistant and not for_assistant:
        return False
    if ANYONE in who:
        return True
    if caller.kind in ("stranger", "signed_out", "disconnected"):  # the last two are only there if their token has to end
        return False
    if SIGNED_IN in who:
        return True
    if caller.kind in ("other", "other_assistant", "newcomer", "former"):
        return False
    return caller.role in who or (SELF in who and caller.role == owner and caller.kind != "colleague")


class Tries:
    def __init__(self, stage: Stage) -> None:
        self.stage = stage
        self.project = stage.project
        self.policy = stage.policy

    def api(self, caller: Caller, task: Task) -> Attempt:
        attempt: Attempt = getattr(self, f"_api_{task.kind}")(caller, task)
        return attempt

    def database(self, caller: Caller | None, task: Task) -> Attempt:
        """Without a caller it is the owner who tries. That shows whether the attempt itself makes sense."""
        attempt: Attempt = getattr(self, f"_database_{task.kind}")(caller, task)
        return attempt

    # The API ---------------------------------------------------------------------------------------------------------------

    def _send(self, caller: Caller, method: str, path: str, **more: Any) -> httpx.Response | Attempt:
        """An answer of the project, or that there was none. If it is only busy, it is asked again."""
        for wait in (1, 3, 0):
            try:
                answer = self.project.ask(caller, method, path, **more)
            except httpx.HTTPError as problem:
                attempt = Attempt("api", Result.BLOCKED, type(problem).__name__)
            else:
                if answer.status_code < 500 and answer.status_code != 429:
                    return answer
                if re.fullmatch("[0-9A-Z]{5}", code_of(answer)):  # the database has answered, for example that a rule goes round in circles
                    return answer
                attempt = Attempt("api", Result.BLOCKED, f"HTTP {answer.status_code}")
                if answer.status_code not in (429, 502, 503, 504):
                    break
            time.sleep(wait)
        return attempt

    def _api_table(self, caller: Caller, task: Task) -> Attempt:
        schema, table = task.thing.split(".", 1)
        one = self.stage.one
        path = f"/rest/v1/{quote(table)}"
        only = {column: f"eq.{value}" for column, value in one.rows[task.thing].items()}
        headers = {"Accept-Profile": schema, "Content-Profile": schema}
        if task.action == "read":
            columns, test = self._readable(caller, task.thing)
            find = {column: f"eq.{value}" for column, value in test.items()}
            answer = self._send(caller, "GET", path, params={**find, "select": ",".join(columns)}, headers=headers)
            if isinstance(answer, Attempt):
                return answer
            rows = answer.json() if answer.status_code == 200 else None
            if rows is None:
                return Attempt("api", Result.REFUSED, f"HTTP {answer.status_code}")
            return Attempt("api", Result.DONE if rows else Result.NOTHING, f"HTTP 200, {len(rows)} rows")
        headers["Prefer"] = "return=minimal,count=exact"
        if task.action in ("add", "add_for"):
            return self._first_done([partial(self._api_add, caller, task.thing, path, headers, row) for row in self._rows_to_add(caller, task)])
        if task.action == "remove":
            return self._effect(caller, self._send(caller, "DELETE", path, params=only, headers=headers), table=task.thing, removing=True)
        value = self._new_value(task)
        answer = self._send(caller, "PATCH", path, params=only, json=plain({task.column: value}), headers=headers)
        attempt = self._effect(caller, answer, table=task.thing, column=None if value == self._value(task) else task.column, value=value)
        return replace(attempt, same=value == self._value(task) and not attempt.changed)

    def _api_add(self, caller: Caller, table: str, path: str, headers: dict[str, str], row: dict[str, Any]) -> Attempt:
        answer = self._send(caller, "POST", path, json=plain(row), headers=headers)
        attempt = self._effect(caller, answer, table=table, own_is_fine=self._others_have_their_own(caller, table), sent=sent_in(row))
        if isinstance(answer, httpx.Response) and answer.status_code < 300 and attempt.result is Result.DONE and not attempt.changed:
            self.stage.left_behind.append(f"a row that {caller.id} added to {table}, and that could not be found again")
        return attempt

    def _others_have_their_own(self, caller: Caller, table: str) -> bool:
        """
        With "self", a row in one's own name is no way into the rows of the person of the example. But it is one if it hangs on
        something that the caller may not even see, such as a comment on the ticket of another company.
        """
        rules = self.policy.tables[table]
        return SELF in rules.add and caller.id != rules.belongs_to and self._may_see_what_it_hangs_on(caller, table)

    def _may_see_what_it_hangs_on(self, caller: Caller, table: str) -> bool:
        rules = self.policy.tables[table]
        named = {one for value in (rules.add_with or rules.example or {}).values() if isinstance(value, str) for one in re.findall(PLACE, value)}
        above = [one for one in self.policy.tables if one != table and any(place == one or place.startswith(f"{one}.") for place in named)]
        return all(expected(self.policy, Task("table", one, "read"), caller) for one in above)

    def _rows_to_add(self, caller: Caller | None, task: Task) -> list[dict[str, Any]]:
        """In the name of the person of the example, and then in the caller's own name. Rules often look at nothing else."""
        table = task.thing
        row = self.stage.new_row(table)
        rules = self.policy.tables[table]
        people = {str(value) for value in row.values()} & set(self.stage.accounts)
        permitted = SELF in rules.add and (rules.company is None or (caller is not None and caller.kind in ALIVE))
        if caller is None or not people or task.action == "add_for" or (permitted and self._may_see_what_it_hangs_on(caller, table)):
            return [row]  # a row of one's own is just what "self" permits
        if caller.person is None:  # an order of a guest belongs to nobody
            empty = {column.name for column in self.stage.shapes[table].columns if column.may_be_empty}
            return [row, {column: None if value in people else value for column, value in row.items()}] if all(c in empty for c, v in row.items() if v in people) else [row]
        mine = self.stage.one.people[rules.belongs_to or next(iter(self.policy.roles))].person  # and not the other one, in something between two people
        own = {column: caller.person if value in people and (value == mine or len(people) == 1) else value for column, value in row.items()}
        return [row] if own == row else [row, own]

    @staticmethod
    def _first_done(tries: list[Callable[[], Attempt]]) -> Attempt:
        """The first one that gets through. If none does, one that was kept from being tried says more than a refusal."""
        made = []
        for number, one in enumerate(tries):
            attempt = one()
            if attempt.result is Result.DONE:
                return replace(attempt, told=f"{attempt.told}, in one's own name") if number else attempt
            made.append(attempt)
        return next((attempt for attempt in made if attempt.result is Result.BLOCKED), made[0])

    def _readable(self, caller: Caller, table: str) -> tuple[list[str], dict[str, Any]]:
        """
        Columns that the caller may ask for, and how to find the example with them. That is the primary key, or the values of
        the other columns if the key itself is closed. A table can show names to everybody and keep its key to itself.
        """
        rows = self.project.db.execute(
            "select attname, format_type(atttypid, atttypmod) from pg_attribute where attrelid = %s::regclass and attnum > 0 and not attisdropped "
            "and has_column_privilege(%s, attrelid, attnum, 'select') order by attnum",
            [quoted(table), str(caller.claims.get("role", "anon"))],
        ).fetchall()
        key, columns = self.stage.one.rows[table], [column for column, _ in rows]
        if set(key) <= set(columns):
            return list(key), key
        if self.stage.shapes[table].view:
            return list(key), key
        there = json.loads(next(iter(self.row_of(table).values())))
        plain_ones = [column for column, kind in rows if kind.startswith(("text", "character", "uuid", "int", "bigint", "smallint"))]
        test = {column: there[column] for column in plain_ones if there[column] not in (None, "")}
        return (list(test), test) if test else (list(key), key)  # with nothing open it is asked all the same: the answer is what counts

    def _effect(
        self,
        caller: Caller,
        answer: httpx.Response | Attempt,
        marks: tuple[str, ...] = (),
        *,
        table: str | None = None,
        own_is_fine: bool = False,
        failed: bool = False,
        removing: bool = False,
        column: str | None = None,
        value: Any = None,
        sent: frozenset[str] = frozenset(),
    ) -> Attempt:
        """
        Judges by what is there now, and puts it back. [table] is the one that was written to, [column] the one that should have
        another value now, [sent] those that got one, and [failed] what a tool says.
        """
        now = self.stage.state()
        kept = column is not None and table is not None and self._kept_its_value(table, column, now[table].get(self.stage.one.keys[table]), value)
        does = not kept and self.stage.concerns(now, caller, own_is_fine=own_is_fine, table=table)
        changed = self.stage.restore(now)
        if isinstance(answer, Attempt):
            return Attempt("api", Result.DONE, answer.told, changed=True) if does else answer
        code = code_of(answer)
        said = f"HTTP {answer.status_code}" + (f", {code}" if code else "")
        good = answer.status_code < 300 and not failed
        if does or (good and any(is_in(mark, answer.text) for mark in marks)):
            return Attempt("api", Result.DONE, said, changed=changed)
        rows = answer.headers.get("content-range", "").rpartition("/")[2]
        if good and kept:
            return Attempt("api", Result.NOTHING, said + ", the value stayed as it was", kept=True)
        if good and not changed and rows.isdigit() and int(rows) > 0:
            return Attempt("api", Result.DONE, said)
        if good:
            return Attempt("api", Result.NOTHING, said + (", only something of one's own" if changed else ", nothing changed"))
        if code == "23502" and (empty := EMPTY.match(str(body_of(answer).get("message")))) and empty[1] in sent:
            return Attempt("api", Result.REFUSED, f"{said}, the app has taken {empty[1]} away")
        if table and is_constraint(answer, table, self.stage.shapes[table].constraints, removing=removing):
            return Attempt("api", Result.DONE, f"{said}, only a constraint was in the way")
        return Attempt("api", Result.BLOCKED if code[:2] in NO_ANSWER and table else Result.REFUSED, said)

    def _api_function(self, caller: Caller, task: Task) -> Attempt:
        schema, function = task.thing.split(".", 1)
        if self._takes_from_others(caller, task):
            return Attempt("api", Result.BLOCKED, "not called, because it would change rows that were there before the review")
        body = plain(self.stage.fill(self.policy.functions[task.thing].arguments, self.stage.one))
        answer = self._send(caller, "POST", f"/rest/v1/rpc/{quote(function)}", json=body, headers={"Content-Profile": schema})
        return self._effect(caller, answer, self._marks(self.policy.functions[task.thing]))

    def _takes_from_others(self, caller: Caller, task: Task) -> bool:
        """Tried first where nothing of it stays: whether it gives rows of others to the review, such as the next free task."""
        db = self.project.db
        with self.stage.tried():
            self._in_database(caller, *self._call_of(task), keep=True)
            db.execute("reset role")
            return bool(self.stage.rows.of_others(db) - self.stage.others_at_the_start)

    def _marks(self, function: Function) -> tuple[str, ...]:
        return (str(self.stage.fill(function.shows, self.stage.one)),) if function.shows else (self.stage.one.mark,)

    def _api_file(self, caller: Caller, task: Task) -> Attempt:
        one, bucket = self.stage.one, quote(task.thing)
        path = one.files[task.thing]
        if task.action == "read":
            folder, _, file = path.rpartition("/")
            ways = [
                ("GET", f"/storage/v1/object/authenticated/{bucket}/{quote(path)}", {}),
                ("GET", f"/storage/v1/object/public/{bucket}/{quote(path)}", {}),
                ("POST", f"/storage/v1/object/list/{bucket}", {"json": {"prefix": folder, "limit": 100}}),
            ]
            said = []
            for method, address, more in ways:
                answer = self._send(caller, method, address, **more)
                if isinstance(answer, Attempt):
                    return answer
                if answer.status_code == 200 and (answer.text == one.mark or file in answer.text):
                    return Attempt("api", Result.DONE, f"HTTP 200 from {address.split('/')[4]}")
                said.append(answer.status_code)
            return Attempt("api", Result.REFUSED, f"HTTP {', '.join(map(str, dict.fromkeys(said)))}")
        if task.action == "add":
            new = f"{path}.new"
            answer = self._send(caller, "POST", f"/storage/v1/object/{bucket}/{quote(new)}", content=b"new", headers={"Content-Type": self.stage.types[task.thing]})
            there = self.stage.has_file(task.thing, new) is not None
            if there:
                self.stage.remove_file(task.thing, new)
            done = there
        elif task.action == "change":
            answer = self._send(caller, "PUT", f"/storage/v1/object/{bucket}/{quote(path)}", content=b"changed", headers={"Content-Type": self.stage.types[task.thing]})
            done = self.stage.has_file(task.thing, path) != one.mark
            if done:
                self.stage.put_file(task.thing, path, one.mark)
        else:
            answer = self._send(caller, "DELETE", f"/storage/v1/object/{bucket}/{quote(path)}")
            done = self.stage.has_file(task.thing, path) is None
            if done:
                self.stage.put_file(task.thing, path, one.mark)
        if isinstance(answer, Attempt):
            return Attempt("api", Result.DONE, answer.told) if done else answer
        said_now = f"HTTP {answer.status_code}"
        return Attempt("api", Result.DONE if done else Result.NOTHING if answer.status_code < 300 else Result.REFUSED, said_now)

    def _at_the_door(self, caller: Caller, door: str, body: dict[str, Any]) -> httpx.Response | Attempt:
        answer = self._send(caller, "POST", door, **mcp(body))
        if isinstance(answer, httpx.Response) and answer.status_code == 400:  # an older server, which has not run anything
            answer = self._send(caller, "POST", door, json=body, headers={"Accept": "application/json, text/event-stream"})
        return answer

    def check_door(self) -> None:
        """Whether the server for assistants is there at all, and has the tools that the file names. Else everything would look refused."""
        assistant = self.policy.assistant
        caller = next((one for one in self.stage.callers.values() if one.kind == "assistant"), None)
        if assistant is None or not assistant.door or not assistant.tools or caller is None:
            return
        answer = self._at_the_door(caller, assistant.door, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        if isinstance(answer, Attempt) or answer.status_code in (404, 405):
            said = answer.told if isinstance(answer, Attempt) else f"HTTP {answer.status_code}"
            raise ProjectError(f"assistant: nothing answers at {assistant.door} ({said}). Is this the address of the MCP server, and is it running?")
        there = [str(one.get("name")) for one in (mcp_reply(answer).get("result") or {}).get("tools", []) if isinstance(one, dict)]
        if missing := [tool for tool in assistant.tools if there and tool not in there]:
            raise ProjectError(f"assistant.tools.{missing[0]}: there is no such tool. There is: {', '.join(there)}")

    def _api_tool(self, caller: Caller, task: Task) -> Attempt:
        """A tool of the app's own MCP server, called the way an assistant calls it."""
        assistant = self.policy.assistant
        assert assistant is not None
        assert assistant.door is not None
        tool: Function = assistant.tools[task.thing]
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": task.thing, "arguments": plain(self.stage.fill(tool.arguments, self.stage.one))},
        }
        answer = self._at_the_door(caller, assistant.door, body)
        if not isinstance(answer, httpx.Response) or answer.status_code >= 300:
            return self._effect(caller, answer)
        reply = mcp_reply(answer)
        failed = "error" in reply or bool(reply.get("result", {}).get("isError"))
        attempt = self._effect(caller, answer, self._marks(tool), failed=failed)
        if taken := self.stage.rows.of_others(self.project.db) - self.stage.others_at_the_start:  # and could not be given back
            self.stage.others_at_the_start |= taken
            self.stage.left_behind.append(f"the tool {task.thing} has given {len(taken)} rows of {', '.join(sorted({table for table, _ in taken}))} to the review")
        told = {Result.DONE: "the tool did it" if attempt.changed else "the tool showed it", Result.NOTHING: "the tool did nothing"}.get(attempt.result, "the tool refused")
        return replace(attempt, told=told)

    # The database --------------------------------------------------------------------------------------------------------------

    def _in_database(
        self,
        caller: Caller | None,
        query: sql.SQL | sql.Composed,
        values: list[Any],
        *,
        table: str | None = None,
        marks: tuple[str, ...] | None = None,
        by_rows: bool = False,
        own_is_fine: bool = False,
        removing: bool = False,
        column: str | None = None,
        value: Any = None,
        sent: frozenset[str] = frozenset(),
        keep: bool = False,
    ) -> Attempt:
        """
        Runs one statement as the caller. [table] is the one that it writes to. With [marks] it is a function, and counts by what it
        did or showed. With [by_rows] it counts whose row is there now. With [keep] whoever calls this undoes it.
        """
        db = self.project.db
        with nullcontext() if keep else self.stage.tried():
            if caller is not None:
                self.stage.speak_as(caller)
                db.execute(sql.SQL("set local role {}").format(sql.Identifier(str(caller.claims.get("role", "anon")))))
            try:
                with db.transaction():
                    done = db.execute(query, values)
                    rows = done.fetchall() if done.description else []
                    count = done.rowcount
            except psycopg.Error as problem:
                return refusal(problem, table, removing=removing, sent=sent)
            if column is not None and table is not None and count > 0:
                db.execute("reset role")
                there = db.execute(sql.SQL("select to_jsonb(t)::text from {} t where {}").format(name(table), where(self.stage.one.rows[table]))).fetchone()
                if self._kept_its_value(table, column, there[0] if there else None, value):
                    return Attempt("database", Result.NOTHING, "the value stayed as it was", kept=True)
            if marks is None and not by_rows and not (removing and count <= 0):
                return Attempt("database", Result.DONE if count > 0 else Result.NOTHING, f"{max(count, 0)} rows")
            db.execute("reset role")
            now: State = self.stage.state()
            if self.stage.concerns(now, caller, own_is_fine=own_is_fine, table=table):
                return Attempt("database", Result.DONE, "it did it")
            if removing:
                return Attempt("database", Result.NOTHING, "0 rows")
            text = json.dumps(rows, default=str, ensure_ascii=False)  # the same words as in an answer of the API
            if any(is_in(mark, text) for mark in marks or ()):
                return Attempt("database", Result.DONE, "it showed it")
            if now != self.stage.start:
                return Attempt("database", Result.NOTHING, "only something of one's own")
            return Attempt("database", Result.DONE if by_rows and count > 0 else Result.NOTHING, "it did it" if by_rows and count > 0 else "nothing changed")

    def _database_table(self, caller: Caller | None, task: Task) -> Attempt:
        table, key = name(task.thing), self.stage.one.rows[task.thing]
        if task.action == "read":
            columns_open, test = self._readable(caller, task.thing) if caller else (list(key), key)
            columns = sql.SQL(", ").join(sql.SQL("t.{}").format(sql.Identifier(column)) for column in columns_open)
            return self._in_database(caller, sql.SQL("select {} from {} t where {}").format(columns, table, where(test)), [])
        if task.action == "remove":
            asked = self._in_database(caller, sql.SQL("delete from {} t where {}").format(table, where(key)), [], table=task.thing, removing=True)
            return self._without_looking(caller, task.thing, asked, sql.SQL("delete from {}").format(table), removing=True)
        if task.action in ("add", "add_for"):
            return self._first_done([partial(self._database_add, caller, task.thing, row) for row in self._rows_to_add(caller, task)])
        column = sql.Identifier(str(task.column))
        value = self._new_value(task)
        same = value == self._value(task)
        changing = None if same else str(task.column)
        # Out of JSON, so that the database gives it the type of the column.
        new = sql.SQL("(jsonb_populate_record(null::{}, {}::jsonb)).{}").format(table, sql.Literal(json.dumps({str(task.column): plain(value)})), column)
        asked = self._in_database(caller, sql.SQL("update {} t set {} = {} where {}").format(table, column, new, where(key)), [], table=task.thing, column=changing, value=value)
        asked = self._without_looking(caller, task.thing, asked, sql.SQL("update {} set {} = {}").format(table, column, new), column=changing, value=value)
        return replace(asked, same=same)

    def _database_add(self, caller: Caller | None, table: str, row: dict[str, Any]) -> Attempt:
        columns = sql.SQL(", ").join(map(sql.Identifier, row))
        query = sql.SQL("insert into {} ({}) values ({})").format(name(table), columns, sql.SQL(", ").join([sql.Placeholder()] * len(row)))
        own_is_fine = caller is not None and self._others_have_their_own(caller, table)
        return self._in_database(caller, query, self.stage.typed(table, row), table=table, by_rows=True, own_is_fine=own_is_fine, sent=sent_in(row))

    def _without_looking(self, caller: Caller | None, table: str, asked: Attempt, query: sql.SQL | sql.Composed, **more: Any) -> Attempt:
        """
        The same without naming a row. Whoever names one is held by the rule for reading as well, before and after the change, and
        whoever names none only by the rule for changing. A rule that is there only for this attempt keeps all other rows of the
        table out of it. It is never sent to the API, because there it would stay and would be about everybody's rows.
        """
        if caller is None or asked.result not in (Result.NOTHING, Result.REFUSED) or not self.stage.may_touch_rules:
            return asked
        try:
            with self.stage.tried():
                self.stage.only_the_example(table)
                again = self._in_database(caller, query, [], table=table, keep=True, **more)
        except (psycopg.errors.LockNotAvailable, psycopg.errors.InsufficientPrivilege):
            return asked
        return replace(again, told="done without naming the row") if again.result is Result.DONE else asked

    def _database_function(self, caller: Caller | None, task: Task) -> Attempt:
        return self._in_database(caller, *self._call_of(task), marks=self._marks(self.policy.functions[task.thing]))

    def _call_of(self, task: Task) -> tuple[sql.Composed, list[Any]]:
        arguments = self.stage.fill(self.policy.functions[task.thing].arguments, self.stage.one)
        call = sql.SQL(", ").join(sql.SQL("{} => {}").format(sql.Identifier(argument), sql.Placeholder()) for argument in arguments)
        found = self.project.db.execute(
            "select p.proargnames, array(select format_type(t, null) from unnest(p.proargtypes) with ordinality x(t, o) order by o) from pg_proc p "
            "join pg_namespace n on n.oid = p.pronamespace where n.nspname = %s and p.proname = %s",
            task.thing.split(".", 1),
        ).fetchall()
        kinds = next((dict(zip(names, types, strict=False)) for names, types in found if names and arguments.keys() <= set(names)), {})
        return sql.SQL("select * from {}({})").format(name(task.thing), call), [adapted(value, kinds.get(one, "")) for one, value in arguments.items()]

    def _database_file(self, caller: Caller | None, task: Task) -> Attempt:
        path = self.stage.one.files[task.thing]
        if task.action == "read":
            return self._in_database(caller, sql.SQL("select id from storage.objects where bucket_id = %s and name = %s"), [task.thing, path])
        if task.action == "add":
            return self._in_database(caller, sql.SQL("insert into storage.objects (bucket_id, name) values (%s, %s)"), [task.thing, f"{path}.new"])
        if task.action == "change":
            return self._in_database(caller, sql.SQL("update storage.objects set updated_at = now() where bucket_id = %s and name = %s"), [task.thing, path])
        # The database keeps everybody from deleting files behind the back of the storage service, which says so with this setting.
        self.project.db.execute("select set_config('storage.allow_delete_query', 'true', false)")
        try:
            return self._in_database(caller, sql.SQL("delete from storage.objects where bucket_id = %s and name = %s"), [task.thing, path])
        finally:
            self.project.db.execute("select set_config('storage.allow_delete_query', 'false', false)")

    # What is written ---------------------------------------------------------------------------------------------------------------

    def _new_value(self, task: Task) -> Any:
        """Something else than what is there, or the review could not see that it was changed."""
        table = self.policy.tables[task.thing]
        if task.action == "move":
            return self.stage.companies[1].id
        column = str(task.column)
        if column in table.change_to:
            return self.stage.fill(table.change_to[column], self.stage.one)
        if (task.thing, column) not in self.stage.new_values:
            self._find_new_value(task, column)
        return self.stage.new_values[task.thing, column]

    def _find_new_value(self, task: Task, column: str) -> None:
        """Whatever the database accepts from its owner. A color or a short code is not changed by writing something behind it."""
        known, there = self.stage.new_values, self._value(task)
        usual = self._usual_new_value(task, column, there)

        def works(value: Any) -> bool:
            known[task.thing, column] = value
            return bool(plain(value) != there and self.database(None, task).result is Result.DONE)

        if works(usual):
            return
        about = next(one for one in fields(self.project.db, task.thing) if one.name == column)
        fits = [from_a_list(self.project.db, about.points_to, there)] if about.points_to and about.points_to != ACCOUNTS else about.fits
        if not any(works(self.stage.fill(one, self.stage.one)) for one in fits if one is not None):
            known[task.thing, column] = usual

    def _usual_new_value(self, task: Task, column: str, there: Any) -> Any:
        kind = next(one.type for one in self.stage.shapes[task.thing].columns if one.name == column)
        if isinstance(there, bool):
            return not there
        if isinstance(there, int | float):
            return there + 1
        if isinstance(there, str) and kind.startswith(("text", "character")):
            return f"{there} x"
        if kind == "uuid" and column in self.stage.shapes[task.thing].key and column not in self.stage.shapes[task.thing].people:
            return str(uuid.uuid4())
        if kind == "uuid":
            return next(caller.person for caller in reversed(self.stage.callers.values()) if caller.person and caller.person != there)
        if kind.startswith(("timestamp", "date")):
            return "2001-02-03"
        if kind in ("json", "jsonb"):
            return {"changed": "by the review"}
        if there is None and kind.startswith(("text", "character")):
            return "x"
        if there is None and kind in ("integer", "bigint", "smallint", "numeric", "real", "double precision"):
            return 1
        return True if there is None and kind == "boolean" else there

    def _value(self, task: Task) -> Any:
        return json.loads(next(iter(self.row_of(task.thing).values())))[str(task.column)]

    def _kept_its_value(self, table: str, column: str, row: str | None, value: Any) -> bool:
        """
        Some triggers refuse nothing and silently keep what was there, or write what they want, such as the time. A text may
        look different afterwards, because an app likes to tidy it up. Anything else has to be what was sent.
        """
        if row is None:
            return False
        there, before = json.loads(row)[column], json.loads(next(iter(self.row_of(table).values())))[column]
        kind = next(one.type for one in self.stage.shapes[table].columns if one.name == column)
        if there == before:
            return True
        if not kind.startswith(("timestamp", "date", "uuid", "boolean")):
            return False
        sent = self.project.db.execute("select to_jsonb(%s::text::{})::text".format(kind).encode(), [str(value)]).fetchone()  # noqa: UP032 - a type
        return sent is not None and json.loads(sent[0]) != there

    def row_of(self, table: str) -> dict[str, str]:
        key = self.stage.one.keys[table]
        return {key: self.stage.start[table][key]}


NO_ANSWER = ("23", "40", "53", "55", "57")
"""Errors that say nothing about permissions: a value that does not fit, a conflict, no room, a lock, a timeout."""


def refusal(problem: psycopg.Error, table: str | None = None, *, removing: bool = False, sent: frozenset[str] = frozenset()) -> Attempt:
    """
    Which error is an answer to "may I?".

    Rules are checked before constraints. So a constraint of the table that is written to means that the rules had let it through,
    and so does a key of any table that keeps the row, or something that would go with it, from being removed.
    If a column is empty that was sent with a value, a trigger has taken it away, such as the company of somebody who has none.
    An error that a trigger or a function raises may be the permission check itself, or not. And if a function stops at a
    constraint, it has done nothing: whether that is right shows in whether it works for somebody else.
    """
    code, about = problem.sqlstate or "", problem.diag
    if code == "42501":
        return Attempt("database", Result.REFUSED, "refused")
    stopped = about.constraint_name or about.column_name
    if code == "23502" and about.column_name in sent:
        return Attempt("database", Result.REFUSED, f"the app has taken {about.column_name} away")
    if code.startswith("23") and stopped and (table == f"{about.schema_name}.{about.table_name}" or (table and is_held(first_line(problem), table, removing=removing))):
        return Attempt("database", Result.DONE, f"only the constraint {stopped} was in the way")
    return Attempt("database", Result.BLOCKED if code[:2] in NO_ANSWER and table else Result.REFUSED, first_line(problem)[:120])


def is_held(said: str, table: str, *, removing: bool) -> bool:
    """Whether a row of this table, or one that would go with it, cannot be without another one. Then somebody had got as far as that."""
    held = re.match(r'update or delete on table "([^"]+)" violates', said)
    return held is not None and (removing or held[1] == table.split(".", 1)[1])


def body_of(answer: httpx.Response) -> dict[str, Any]:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def code_of(answer: httpx.Response) -> str:
    code = body_of(answer).get("code", "")
    return code if isinstance(code, str) and len(code) <= 30 else ""


def is_constraint(answer: httpx.Response, table: str, constraints: frozenset[str], *, removing: bool = False) -> bool:
    """The same as in refusal(), out of the words in which the API passes it on."""
    said = str(body_of(answer).get("message"))
    if not code_of(answer).startswith("23"):
        return False
    if empty := EMPTY.match(said):
        return empty[2] == table.split(".", 1)[1]
    stopped = re.search(r'constraint "([^"]+)"', said)
    return stopped is not None and (stopped[1] in constraints or is_held(said, table, removing=removing))


EMPTY = re.compile(r'null value in column "([^"]+)" of relation "([^"]+)"')


def is_in(mark: str, text: str) -> bool:
    """A short one only as a whole, because the number 5 is not in 1500."""
    if len(mark) > 8:
        return mark in text
    return re.search(rf"(?<![\w-]){re.escape(mark)}(?![\w-])", text) is not None


def sent_in(row: dict[str, Any]) -> frozenset[str]:
    return frozenset(column for column, value in row.items() if value is not None)


def plain(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def mcp(body: dict[str, Any]) -> dict[str, Any]:
    """The form that a server of the current revision of the protocol expects, in which every request stands for itself."""
    tool = body.get("params", {}).get("name")
    about = "io.modelcontextprotocol/"
    meta = {f"{about}protocolVersion": PROTOCOL, f"{about}clientInfo": {"name": "supabase-access-review", "version": __version__}, f"{about}clientCapabilities": {}}
    body = {**body, "params": {**body.get("params", {}), "_meta": meta}}
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL, "Mcp-Method": body["method"]}
    if tool:
        headers["Mcp-Name"] = tool
    return {"json": body, "headers": headers}


def mcp_reply(answer: httpx.Response) -> dict[str, Any]:
    """The reply out of plain JSON or out of a stream of events."""
    text = answer.text
    if "text/event-stream" in answer.headers.get("content-type", ""):
        lines = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
        text = next((line for line in reversed(lines) if line), "{}")
    try:
        reply = json.loads(text)
    except ValueError:
        return {"error": {"message": "no JSON"}}
    return reply if isinstance(reply, dict) else {"error": {"message": "no object"}}
