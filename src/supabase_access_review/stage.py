"""
What the review works on: two companies of its own, with people, rows and files in them.

Every row that is added here carries a mark that is found nowhere else, so that it can be recognised in any answer. After each
attempt everything is put back, and at the end it is removed. Data that was there before is given back if the app has changed it.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any
from urllib.parse import quote

import httpx
import psycopg
from psycopg import sql

from .policy import PLACE, Policy, Table, has_place
from .project import Caller, Project, ProjectError, name, told, warn
from .rows import Rows, Sign, State, adapted, is_short, key_text, shape

LOCK = "hashtext('supabase-access-review')"
UNIQUE = ("mark", "person", "company", "number")
"""Places that are filled with something that only the review has."""
ALIVE = ("role", "colleague", "assistant")
"""Kinds of callers who belong to the company and whose session is open."""


@dataclass
class Company:
    label: str
    mark: str
    number: int = 0
    """Another one for each company, for columns with a number that nobody else may have."""
    id: Any = None
    people: dict[str, Caller] = field(default_factory=dict)
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    """The key of the example of each table."""
    keys: dict[str, str] = field(default_factory=dict)
    """The same as one text."""
    files: dict[str, str] = field(default_factory=dict)


class Stage:
    def __init__(self, project: Project, policy: Policy, *, may_touch_rules: bool) -> None:
        self.project = project
        self.policy = policy
        self.run = secrets.token_hex(4)
        self.password = secrets.token_urlsafe(24) + "aA1!"
        self.shapes = {table: shape(project.db, table) for table in policy.tables}
        self.marked: dict[str, dict[str, set[str]]] = {}
        """Columns in which the example has the mark, also where a trigger or a default has put it."""
        self.rows = Rows(project.db, self.shapes, self._signs)
        self.new_values: dict[tuple[str, str], Any] = {}
        """What is written into a column to change it, once it is known that the database accepts it."""
        self.types: dict[str, str] = {}
        """What kind of file a bucket takes."""
        self.keeper: psycopg.Connection[Any] | None = None
        """A second connection. It cleans up, whatever state the first one is in when somebody stops the review."""
        self.may_touch_rules = may_touch_rules
        self.companies: list[Company] = []
        self.callers: dict[str, Caller] = {}
        self.before_leaving: Caller | None = None
        """Somebody whose role was in the token when it was taken away, if the file accepts that."""
        self.assistant: str | None = None
        self.accounts: list[str] = []
        self.left_behind: list[str] = []
        self.others_at_the_start: set[tuple[str, str]] = set()
        self._is_everything_there()

    def _is_everything_there(self) -> None:
        """A name that is written wrongly must not look like a finding later."""
        for table, rules in self.policy.tables.items():
            if not self.shapes[table].view and not self.shapes[table].key:
                raise ProjectError(f'tables.{table}: it has no primary key, so the review cannot name a single row. Put it under "leave_out"')
            there = {column.name for column in self.shapes[table].columns}
            named = {
                **dict.fromkeys(rules.change if isinstance(rules.change, dict) else []),
                **(rules.example or {}),
                **(rules.row or {}),
                **(rules.add_with or {}),
                **rules.change_to,
            }
            for column in [*named, *([rules.company] if rules.company else [])]:
                if column not in there:
                    raise ProjectError(f'tables.{table}: there is no column "{column}". There is: {", ".join(sorted(there))}')
            if self.shapes[table].view and (rules.row is None or rules.add or rules.change or rules.remove or rules.add_with):
                raise ProjectError(f'tables.{table}: this is a view. Write "row", how to find a line about the company in it, and "read"')
        for function, rules_of_it in self.policy.functions.items():
            schema, plain = function.split(".", 1)
            found = self.project.db.execute(
                "select coalesce(p.proargnames, '{}') from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = %s and p.proname = %s", [schema, plain]
            ).fetchall()
            if not found:
                raise ProjectError(f"functions.{function}: there is no such function")
            if not any(set(rules_of_it.arguments) <= set(names) for (names,) in found):
                raise ProjectError(f'functions.{function}: "with" does not fit. It takes: {" or ".join(", ".join(names) or "nothing" for (names,) in found)}')
        buckets = dict(self.project.db.execute("select id, allowed_mime_types from storage.buckets").fetchall()) if self.policy.files else {}
        for bucket in self.policy.files:
            if bucket not in buckets:
                raise ProjectError(f"files.{bucket}: there is no such bucket. There is: {', '.join(buckets) or 'none'}")
            first = next(iter(buckets[bucket] or []), "text/plain")
            self.types[bucket] = first.replace("/*", "/png") if first.startswith("image") else first.replace("/*", "/plain")

    @property
    def one(self) -> Company:
        return self.companies[0]

    # Getting ready ------------------------------------------------------------------------------------------------------

    def prepare(self) -> None:
        keeper = self.project.connect()
        if not (keeper.execute(f"select pg_try_advisory_lock({LOCK})").fetchone() or [False])[0]:
            keeper.close()
            raise ProjectError("Another review is running on this project. Try again when it has finished")
        self.keeper = keeper
        self.remove_earlier()
        self.rows.remember(self.project.db, self.run, everything=self.project.keys.local)
        self.rows.remember_more(self.project.db)
        self.rows.remember_more(keeper)
        for label in ["one"] if self.policy.single_people else ["one", "two"]:
            company = Company(label, f"review-{self.run}-{label}", number=10_000 + 2 * secrets.randbelow(8_000) + len(self.companies))
            self.companies.append(company)
            for role in self.policy.roles:
                company.people[role] = self._person(role if label == "one" else f"other_{role}", "role" if label == "one" else "other", role)
            if self.policy.setup.company:
                company.id = self._sql(self.policy.setup.company, company, person=next(iter(company.people.values())))
                if company.id is None:
                    raise ProjectError('setup.company has to end with "returning id", so that the review knows its company')
                self._note()
            for role, person in company.people.items():
                self._join(company, person, role)
                self._enter(person)
        mine = {table.belongs_to for table in self.policy.tables.values()} | {bucket.belongs_to for bucket in self.policy.files.values()}
        for role in [role for role in self.policy.roles if role in mine]:
            self._enter(self._join(self.one, self._person(f"colleague_{role}", "colleague", role), role))
        self._enter(self._person("newcomer", "newcomer", None))
        if len(self.companies) > 1:
            first, last = next(iter(self.policy.roles)), [*self.policy.roles][-1]
            both = self._person("both", "both", first)
            self._join(self.one, both, first)
            self._enter(self._join(self.companies[1], both, last))
        if any("{colleague}" in str([table.example, table.row, table.add_with]) for table in self.policy.tables.values()):
            for company in self.companies:  # for something between two people. They try nothing, because nobody has said what they may
                last = [*self.policy.roles][-1]
                self._join(company, self._person("beside" if company is self.one else "other_beside", "beside", last), last)
        self.callers["stranger"] = Caller("stranger", "stranger")
        self._give_back()
        for company in self.companies:
            for table, rules in self.policy.tables.items():
                company.rows[table] = self._example(table, rules, company)
                self._note()
            for bucket, files in self.policy.files.items():
                company.files[bucket] = str(self.fill(files.path, company, company.people.get(files.belongs_to or "")))
                self.put_file(bucket, company.files[bucket], company.mark)
        if self.policy.assistant is not None:
            self._connect_assistants()
        if self.policy.setup.leave:
            role = next(iter(self.policy.roles))
            former = self._enter(self._join(self.one, self._person("former", "former", role), role))
            self._set_role(self.policy.setup.leave, self.one, former, role, wanted=False)
            if self.policy.sessions.left == "expires" and former.id in self.callers:
                self.before_leaving = former
                self._enter(former)
        self._end_sessions()
        self._give_back()
        self.rows.start = self.state()
        self.others_at_the_start = self.rows.taken

    def _give_back(self) -> None:
        """Some apps give something to every new account, such as the next free invitation. It belongs to others and goes back at once."""
        self.rows.forget_how()
        self.rows.give_back(self.project.db, self.rows.of_others(self.project.db))
        self.rows.exchange(self.project.db)

    def _note(self) -> None:
        self.rows.note(self.project.db, [(company.id, company.mark) for company in self.companies if company.id is not None], self.policy.setup.clean)

    @property
    def trying(self) -> list[Caller]:
        """Everybody but those who are only there so that something can be between two people."""
        return [caller for caller in self.callers.values() if caller.kind != "beside"]

    def _person(self, label: str, kind: str, role: str | None) -> Caller:
        email = self.address(label)
        person = self.project.add_person(email, self.password, {"access_review": self.run}, self._says(label, role))
        self.accounts.append(person)
        self.callers[label] = Caller(label, kind, role, None, person)
        return self.callers[label]

    def _enter(self, person: Caller) -> Caller:
        """Signs in. That comes after joining, because some projects write the role into the token."""
        inside = replace(person, token=self.project.sign_in(self.address(person.id), self.password), since=time.monotonic())
        self.callers[person.id] = inside
        for company in self.companies:
            company.people = {role: inside if one.id == person.id else one for role, one in company.people.items()}
        return inside

    def keep_alive(self) -> None:
        """In a long review of a slow project a token can expire half way. Then its owner gets a new one, as an app would do it."""
        for caller in [one for one in self.callers.values() if one.is_old and one.kind not in ("signed_out", "disconnected")]:
            if caller.kind in ("assistant", "other_assistant") and self.assistant:
                person = self._enter(self.callers[caller.id.removeprefix("assistant_")])
                self.callers[caller.id] = replace(caller, token=self.project.connect_assistant(person, self.assistant), since=time.monotonic())
            else:
                self._enter(caller)

    def again(self, caller: Caller, kind: str) -> Caller:
        """The same person in a second session, which can be ended without ending the first."""
        return Caller(kind, kind, caller.role, self.project.sign_in(self.address(caller.id), self.password), caller.person)

    def address(self, label: str) -> str:
        """The label can have capital letters, or letters that are not possible in an address. Then something is added that tells it apart."""
        plain = re.sub("[^a-z0-9]+", "-", label)
        apart = "" if plain == label.replace("_", "-") else hashlib.sha256(label.encode()).hexdigest()[:6]
        return self.policy.setup.email.replace("{mark}", f"review-{self.run}-{plain}{apart}")

    def _says(self, label: str, role: str | None) -> dict[str, Any]:
        """What the person tells at sign-up. The usual names are always there, and the file can add others."""
        mark = f"review-{self.run}-{label.replace('_', '-').lower()}"
        short = f"review{self.run}{len(self.accounts):02}"  # some apps want a name in short, small and without a hyphen
        usual = {"name": mark, "full_name": mark, "display_name": mark, "first_name": "Review", "last_name": mark, "username": short, "user_name": short}

        def filled(value: Any) -> Any:
            if isinstance(value, dict | list):
                return {key: filled(one) for key, one in value.items()} if isinstance(value, dict) else [filled(one) for one in value]
            return re.sub(PLACE, lambda found: {"mark": mark, "short": short, "role": role or ""}.get(found[1], found[0]), value) if isinstance(value, str) else value

        own = {key: value for key, value in self.policy.setup.account.items() if role is not None or value != "{role}"}
        return {**usual, **filled(own)}

    def _end_sessions(self) -> None:
        """Two people whose tokens are from before: one has signed out since, the other has disconnected the assistant."""
        role = next(iter(self.policy.roles))
        if self.policy.sessions.signed_out == "ends":
            self.project.sign_out(self._enter(self._join(self.one, self._person("signed_out", "signed_out", role), role)))
        if self.policy.sessions.disconnected == "ends" and self.assistant:
            person = self._enter(self._join(self.one, self._person("disconnected", "disconnected", role), role))
            token = self.project.connect_assistant(person, self.assistant)
            self.project.disconnect_assistant(person, self.assistant)
            self.callers[person.id] = Caller(person.id, person.kind, role, token, person.person)

    def _join(self, company: Company, person: Caller, role: str) -> Caller:
        if self.policy.setup.join:
            self._set_role(self.policy.setup.join, company, person, role, wanted=True)
        return person

    def _set_role(self, text: str, company: Company, person: Caller, role: str, *, wanted: bool) -> None:
        """
        A trigger can keep people from changing roles, their own as well. So if it did not work as the person, it is tried once more
        with nobody signed in, as from the dashboard.
        """
        check = self.policy.setup.check
        for signed_in in (True, False):
            self._sql(text, company, person=person, role=role, signed_in=signed_in)
            if not check:
                return
            if bool(self._sql(check, company, person=person, role=role)) is wanted:
                return
        if wanted:
            raise ProjectError(f"setup.join: afterwards the person does not have the role {role}. Something in the app keeps it from being changed, in: {text}")
        self.callers.pop(person.id, None)  # somebody who cannot lose the role is nobody who has lost it

    def _connect_assistants(self) -> None:
        if not self.project.has_assistants():
            raise ProjectError('The policy has an "assistant", and the OAuth server of the project is off. Switch it on, or remove that part')
        self.assistant = self.project.add_assistant(f"Access review {self.run}")
        others = [company.people[next(iter(self.policy.roles))] for company in self.companies[1:]]
        for person in [*self.one.people.values(), *others]:
            label = f"assistant_{person.id}"
            kind = "assistant" if person.kind == "role" else "other_assistant"
            self.callers[label] = Caller(label, kind, person.role, self.project.connect_assistant(person, self.assistant), person.person)

    def _example(self, table: str, rules: Table, company: Company) -> dict[str, Any]:
        form = self.shapes[table]
        if form.view and rules.row is not None:
            form.key = list(rules.row)
        owner = company.people[rules.belongs_to or next(iter(self.policy.roles))]
        try:
            values = self.fill(rules.example if rules.example is not None else rules.row, company, owner)
        except ProjectError as problem:  # such as the row of a table that had to be left out, so that the draft can leave this one out too
            raise ProjectError(f"tables.{table}: {problem}") from None
        columns = list(values)
        if rules.example is not None:
            query = sql.SQL("insert into {} as t ({}) values ({}) returning {}, to_jsonb(t)").format(
                name(table), sql.SQL(", ").join(map(sql.Identifier, columns)), sql.SQL(", ").join(sql.Placeholder() * len(columns)), key_text(form.key)
            )
        else:
            test = sql.SQL(" and ").join(sql.SQL("{} = {}").format(sql.Identifier(column), sql.Placeholder()) for column in columns)
            query = sql.SQL("select {}, to_jsonb(t) from {} t where {}").format(key_text(form.key), name(table), test)
        try:
            with self.project.db.transaction():
                self.speak_as(owner)
                found = self.project.db.execute(query, self.typed(table, values)).fetchall()
        except psycopg.Error as problem:
            raise ProjectError(f"tables.{table}: the example cannot be added: {first_line(problem)}") from None
        if form.view and not found:
            raise ProjectError(f'tables.{table}: "row" finds nothing in this view. The tables it is made of have to stand above it')
        if len(found) != 1 and not form.view:
            raise ProjectError(f'tables.{table}: "row" finds {len(found)} rows for a new company. It has to be exactly one')
        company.keys[table], whole = found[0]
        for column, value in whole.items():  # a trigger may have written it in capitals
            if isinstance(value, str) and company.mark in value.lower():
                self.marked.setdefault(table, {}).setdefault(column, set()).add(value)
        return {column: whole[column] for column in form.key}

    def typed(self, table: str, row: dict[str, Any]) -> list[Any]:
        kinds = {column.name: column.type for column in self.shapes[table].columns}
        return [adapted(value, kinds.get(column, "")) for column, value in row.items()]

    def speak_as(self, caller: Caller) -> None:
        """What the API tells the database about whoever asks. The database believes it, so it has to come from a real token."""
        self.project.db.execute("select set_config('request.jwt.claims', %s, true)", [json.dumps(caller.claims)])

    @property
    def gives_rights(self) -> set[str]:
        """The tables that say who has which role. Whoever can write into one of them can give rights to themselves."""
        found = re.findall(r"(?:insert\s+into|update(?:\s+only)?)\s+((?:\w+|\"[^\"]+\")(?:\.(?:\w+|\"[^\"]+\"))?)", self.policy.setup.join or "", re.IGNORECASE)
        return {one.replace('"', "") if "." in one else f"public.{one}" for one in found}

    # Texts with places to fill ----------------------------------------------------------------------------------------------

    def words(self, company: Company, person: Caller | None = None) -> dict[str, Any]:
        first = person or next(iter(company.people.values()), None)
        people = {role: one.person for role, one in company.people.items()}
        rows = {table: next(iter(key.values())) for table, key in company.rows.items() if len(key) == 1}
        rows |= {f"{table}.{column}": value for table, key in company.rows.items() for column, value in key.items()}
        beside = self.callers.get("beside" if company.label == "one" else "other_beside")
        own = {"company": company.id, "mark": company.mark, "number": company.number, "person": first.person if first else None}
        return {**rows, **people, **own, "colleague": beside.person if beside else None}

    def fill(self, value: Any, company: Company, person: Caller | None = None) -> Any:
        words = self.words(company, person)
        if isinstance(value, dict):
            return {key: self.fill(one, company, person) for key, one in value.items()}
        if isinstance(value, list):
            return [self.fill(one, company, person) for one in value]
        if not isinstance(value, str):
            return value
        whole = re.fullmatch(PLACE, value)

        def put(match: re.Match[str]) -> str:
            if match[1] not in words:
                raise ProjectError(f'"{match[0]}" is not known here. There is: {", ".join("{" + word + "}" for word in words)}')
            return str(words[match[1]])

        return words[whole[1]] if whole and whole[1] in words else re.sub(PLACE, put, value)

    def _sql(self, text: str, company: Company, *, person: Caller, role: str | None = None, signed_in: bool = True) -> Any:
        """
        The SQL of the policy, with values passed beside it and never inside it. It runs as if the person were signed in, because
        triggers often ask for that. If one refuses just this, it runs once more with nobody signed in.
        """
        words = {**self.words(company, person), "role": role}
        places = list(dict.fromkeys(one for one in re.findall(PLACE, text) if one in words))
        query = re.sub(PLACE, lambda match: f"%(p{places.index(match[1])})s" if match[1] in places else match[0], text.replace("%", "%%"))
        values = {f"p{number}": words[place] for number, place in enumerate(places)}
        first = None
        for as_the_person in (True, False) if signed_in else (False,):
            try:
                with self.project.db.transaction():
                    if as_the_person:
                        self.speak_as(person)
                    done = self.project.db.execute(query.encode(), values)
                    row = done.fetchone() if done.description else None
                    return row[0] if row else None
            except psycopg.Error as problem:
                first = first or problem
        unknown = next((f"{{{one}}} is not known here" for one in re.findall(PLACE, text) if one not in words), None)
        raise ProjectError(f"setup: {unknown or (first_line(first) if first else '')}, in: {text}")

    # What is there, and putting it back ----------------------------------------------------------------------------------------

    def state(self) -> State:
        return self.rows.now(self.project.db)

    @property
    def start(self) -> State:
        return self.rows.start

    def _signs(self, table: str) -> list[Sign]:
        """
        How to know a row of this review by itself: an example, something of its companies or of its people, or a value that nobody
        else has, so that a row that somebody adds is found again.
        """
        tests: list[Sign] = [{"column": column, "among": self.accounts} for column in self.rows.shapes[table].people]
        rules = self.policy.tables.get(table)
        if rules is None or not self.companies:
            return tests
        tests += [{"key": company.rows[table]} for company in self.companies if table in company.keys]
        companies = [str(company.id) for company in self.companies if company.id is not None]
        if rules.company:
            tests.append({"column": rules.company, "among": companies})
        tests += [{"column": column, "among": sorted(values)} for column, values in sorted(self.marked.get(table, {}).items())]
        for column, value in (rules.add_with or rules.example or {}).items():
            if has_place(value) and set(re.findall(PLACE, value)) <= {*UNIQUE, *self.policy.roles}:
                filled = str(self.new_row(table, {column: value})[column])
                if filled != "None":
                    tests.append({"column": column, "among": self.accounts if filled in self.accounts else [filled, filled.upper(), filled.lower()]})
        for company in self.companies:  # the numbers of both, which stand in no text
            tests += [{"column": column, "among": [value.replace("{number}", str(company.number))]} for column, value in (rules.example or {}).items() if "{number}" in str(value)]
        return tests

    def concerns(self, now: State, caller: Caller | None, *, own_is_fine: bool, table: str | None = None) -> bool:
        """
        Whether something in the listed tables has changed that is not only the caller's own business: people of the other company
        may work in theirs, and where the file says "self", everybody may have rows of their own. [table] is the one that was
        written to. What a trigger notes about the caller in another one is no way in.
        """
        for one in self.rows.listed:
            before, after = self.start[one], now[one]
            for key in before.keys() | after.keys():
                rows: list[dict[str, Any]] = [json.loads(row) for row in (before.get(key), after.get(key)) if row is not None]
                aside = table is not None and one != table
                if before.get(key) != after.get(key) and not (caller and all(self._is_own(caller, one, row, now, own_is_fine=own_is_fine, aside=aside) for row in rows)):
                    return True
        return False

    def _is_own(self, caller: Caller, table: str, row: dict[str, Any], now: State, *, own_is_fine: bool, aside: bool) -> bool:
        values = {str(value) for value in row.values() if value is not None}
        known = self._companies_of(table, row, now)
        ids = [str(company.id) for company in self.companies if company.id is not None]
        # Without a column for the company, its id tells something only if it is no small number, which can be anything else as well.
        in_one = ids[0] in known if known and ids else bool(ids and len(ids[0]) > 8 and ids[0] in values)
        if caller.kind in ("other", "other_assistant") and not in_one:
            theirs = self.companies[1]
            if str(theirs.id) in known if known else ({theirs.mark} | ({str(theirs.id)} if len(str(theirs.id)) > 8 else set())) & values:
                return True
        if aside and caller.person in values and not in_one:
            return True
        return own_is_fine and caller.person in values and (not in_one or caller.kind in ALIVE)

    def _companies_of(self, table: str, row: dict[str, Any], now: State, depth: int = 0) -> set[str]:
        """The company of a row: out of its column, or out of all rows that it points to, such as the contact of a reminder."""
        rules = self.policy.tables.get(table)
        if rules and rules.company:
            return set() if row.get(rules.company) is None else {str(row[rules.company])}
        found = set()
        for parent, links in self.rows.links.items() if depth < 4 else ():
            for link in links:
                if link.table != table or parent not in self.rows.shapes or parent == table:
                    continue
                wanted = [row.get(column) for column in link.columns]
                above = next((one for one in map(json.loads, now[parent].values()) if [one[column] for column in link.points_to] == wanted), None)
                if above is not None:
                    found |= self._companies_of(parent, above, now, depth + 1)
        return found

    def new_row(self, table: str, values: dict[str, Any] | None = None) -> dict[str, Any]:
        """What somebody sends to add a row. It is in the name of the person the example belongs to, whoever sends it."""
        rules = self.policy.tables[table]
        if values is None:
            values = rules.add_with if rules.add_with is not None else rules.example if rules.example is not None else rules.row
        filled: dict[str, Any] = self.fill(values, self.one, self.one.people.get(rules.belongs_to or ""))
        return filled

    def names_a_person(self, table: str) -> bool:
        """Whether what somebody adds there belongs to a person, so that it matters in whose name it is added."""
        rules = self.policy.tables[table]
        given = rules.add_with if rules.add_with is not None else rules.example
        return given is not None and bool({str(value) for value in self.new_row(table).values()} & set(self.accounts))

    def restore(self, now: State) -> bool:
        """Back to the start. Says whether there was something to put back."""
        if now == self.start and self.rows.taken == self.others_at_the_start:
            return False
        self.rows.restore(self.project.db, now)
        return now != self.start

    def put_file(self, bucket: str, path: str, content: str) -> None:
        answer = self.project.as_owner(
            "POST", f"/storage/v1/object/{quote(bucket)}/{quote(path)}", content=content.encode(), headers={"Content-Type": self.types[bucket], "x-upsert": "true"}
        )
        if answer.status_code >= 300:
            raise ProjectError(f"files.{bucket}: the example cannot be added: {told(answer)}")

    def has_file(self, bucket: str, path: str) -> str | None:
        answer = self.project.as_owner("GET", f"/storage/v1/object/{quote(bucket)}/{quote(path)}")
        return answer.text if answer.status_code == 200 else None

    def remove_file(self, bucket: str, path: str) -> None:
        answer = self.project.as_owner("DELETE", f"/storage/v1/object/{quote(bucket)}/{quote(path)}")
        if answer.status_code >= 300 and answer.status_code not in (400, 404):  # not there, which is what was wanted
            raise ProjectError(told(answer))

    @contextmanager
    def tried(self) -> Iterator[None]:
        """Room to try something in the database, of which nothing stays."""
        with self.project.db.transaction(force_rollback=True):
            self.project.db.execute("set local statement_timeout = '15s'")
            self.project.db.execute("set local lock_timeout = '5s'")
            yield

    # Leaving -------------------------------------------------------------------------------------------------------------------

    def clean(self) -> None:
        """Removes everything the review has added, also when it stopped half way. What cannot be removed is told, not hidden."""
        if self.keeper is None:
            return  # nothing has been added yet
        with suppress(psycopg.Error):
            self.project.db.close()
        db = self.project.db = self.keeper
        # An account may have been made in the moment in which somebody stopped the review.
        found = self._remove("accounts", lambda: db.execute("select id::text from auth.users where raw_app_meta_data ->> 'access_review' = %s", [self.run]).fetchall())
        self.accounts = [one for (one,) in found] if isinstance(found, list) else self.accounts
        self.rows.forget_how()
        for company in self.companies:
            for bucket, path in company.files.items():
                self._remove(f"the file {path} in {bucket}", partial(self.remove_file, bucket, path))
        if not self.project.keys.local:
            told = self._remove("a look at other rows", lambda: self.rows.borrowed(db))
            self.left_behind += told if isinstance(told, list) else []
        given = self._remove("rows of the review", lambda: self.rows.remove(db, self.accounts)) if self.rows.numbers else None
        self.left_behind += given if isinstance(given, list) else []
        if self.project.keys.local and self.rows.numbers:
            self._remove("changes to other rows", lambda: self.rows.give_back(db))
        for company in reversed(self.companies):
            if self.policy.setup.clean and company.id is not None:
                self._remove(f"the company {company.mark}", partial(self._sql, self.policy.setup.clean, company, person=next(iter(company.people.values()))))
        if self.assistant and not self._remove(f"the assistant {self.assistant}", partial(self.project.remove_assistant, self.assistant)):
            self.left_behind.append(f"the assistant {self.assistant}")
        self._remove_accounts(self.accounts)
        if self.project.keys.local and self.rows.numbers:  # once more, because removing an account can set off something as well
            changed = self._remove("changes to other rows", lambda: self.rows.give_back(db))
            self.left_behind += changed if isinstance(changed, list) else []
        ids = [str(company.id) for company in self.companies if company.id is not None and not is_short(company.id)]
        traces = self._remove("traces", lambda: self.rows.traces(db, [f"review-{self.run}-", f"review{self.run}", *self.accounts, *ids], everywhere=self.project.keys.local))
        self.left_behind += traces if isinstance(traces, list) else []
        self.left_behind = list(dict.fromkeys(self.left_behind))
        if self.rows.put_back:
            warn("Put back as they were: " + ", ".join(f"{count} rows in {table}" for table, count in self.rows.put_back.items()))
        self._remove("the notes about what was there before", lambda: self.rows.forget(db))
        with suppress(psycopg.Error):
            db.execute(f"select pg_advisory_unlock({LOCK})")
        self.keeper = None

    def _remove_accounts(self, accounts: list[str]) -> None:
        nobody = Company("", "")
        found = self._remove("a look at other rows", lambda: self.rows.held(self.project.db, accounts))
        held = found if isinstance(found, dict) else {person: ["one or the other table"] for person in accounts}
        for person in accounts:
            if person in held:
                self.left_behind.append(f"the account {person}, because rows in {', '.join(held[person])} still belong to it")
                continue
            if self.policy.setup.forget:
                self._remove(f"what belongs to the account {person}", partial(self._sql, self.policy.setup.forget, nobody, person=Caller("", "", None, None, person)))
            if not self._remove(f"the account {person}", partial(self.project.remove_person, person)):
                self.left_behind.append(f"the account {person}")

    def _remove(self, what: str, work: Callable[[], object]) -> object:
        """One step of cleaning up. If it fails, the others still have to be done."""
        try:
            return work()
        except (ProjectError, psycopg.Error, httpx.HTTPError) as problem:
            self.left_behind.append(f"{what}: {first_line(problem)}")
            return True

    def remove_earlier(self) -> None:
        """
        What a review has left here that was stopped by force. No other one is running now, so nobody needs it. Its notes say what
        was there before. Without them only the accounts can be removed, and only those that nothing belongs to.
        """
        db = self.project.db
        rows = db.execute("select id::text, raw_app_meta_data ->> 'access_review' from auth.users where raw_app_meta_data ? 'access_review' and email like '%review-%'").fetchall()
        earlier = {person: run for person, run in rows if run and re.fullmatch("[0-9a-f]{8}", run) and run != self.run}
        people = [*earlier]

        def marks(table: str) -> list[Sign]:
            texts = [f"review-{run}-{label}" for run in runs for label in ("one", "two")]
            form = shape(db, table)
            signs: list[Sign] = [{"column": column.name, "among": [*texts, *map(str.upper, texts)]} for column in form.columns if column.type.startswith(("text", "character"))]
            return [*signs, *({"column": column, "among": people} for column in form.people)]

        runs = sorted(set(earlier.values()))
        noted = self._remove("the rows of an earlier review", lambda: self.rows.of_earlier(db, marks))
        found = noted if isinstance(noted, tuple) else None
        if noted is None and not earlier:
            return
        warn("An earlier review was stopped by force. Removing what it has left")
        runs = sorted({*runs, *([found[1]] if found else [])})
        for bucket, path in db.execute("select bucket_id, name from storage.objects where name ~ %s", [f"review-({'|'.join(runs)})-"]).fetchall():
            self._remove(f"the file {path} in {bucket}", partial(self.remove_file, bucket, path))
        if found is not None:
            old, _, companies, clean = found
            told = self._remove("rows of an earlier review", lambda: old.remove(db, people))
            self.left_behind += told if isinstance(told, list) else []
            different = self._remove("a look at other rows", lambda: old.different(db))
            if isinstance(different, list) and different:
                also = "Rows of others in these tables are not as they were before that review. A trigger of the app has changed them, or somebody has worked there since"
                warn(f"{also}: {', '.join(different)}")
            if clean and clean == self.policy.setup.clean:
                for company in companies:
                    self._remove(f"the company {company}", partial(self._sql, clean, Company("", "", id=company), person=Caller("", "")))
        has_clients = db.execute("select to_regclass('auth.oauth_clients') is not null").fetchone()
        names = [f"Access review {run}" for run in runs]
        if has_clients and has_clients[0]:
            for (client,) in db.execute("select id::text from auth.oauth_clients where client_name = any (%s) and deleted_at is null", [names]).fetchall():
                self._remove(f"the assistant {client}", partial(self.project.remove_assistant, client))
        self._remove_accounts(people)
        words = [f"review-{run}-" for run in runs]
        left = self._remove("traces", lambda: self.rows.traces(db, words, everywhere=self.project.keys.local))
        self.left_behind += left if isinstance(left, list) else []

    def only_the_example(self, table: str) -> None:
        """Inside something that is rolled back: a rule that leaves nothing of the table to be touched but the example."""
        db, target = self.project.db, name(table)
        if not self.shapes[table].protected:
            db.execute(sql.SQL("alter table {} enable row level security").format(target))
            db.execute(sql.SQL("create policy {} on {} using (true)").format(sql.Identifier(f"review {self.run} all"), target))
        key = sql.SQL(" and ").join(sql.SQL("{} = {}").format(sql.Identifier(column), sql.Literal(value)) for column, value in self.one.rows[table].items())
        db.execute(sql.SQL("create policy {} on {} as restrictive using ({}) with check (true)").format(sql.Identifier(f"review {self.run} one"), target, key))


def first_line(problem: Exception) -> str:
    return next(iter(str(problem).strip().splitlines()), type(problem).__name__)
