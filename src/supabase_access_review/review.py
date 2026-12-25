"""Tries everything in the table of permissions as everybody, and says where the project does something else."""

from __future__ import annotations

import datetime
import time
from collections.abc import Callable, Iterable
from functools import partial

import psycopg
from psycopg import sql

from . import __version__
from .attempts import Attempt, Task, Tries
from .attempts import Result as Tried
from .policy import ANYONE, SELF, SIGNED_IN, Policy
from .project import Caller, Project, ProjectError, name, undisturbed
from .record import Act, Cause, Cell, Direction, Finding, Half, Layer, Old, Open, Result, Rule, Session, Severity, Verdict
from .stage import Stage

Say = Callable[[str], None]

SEVERITY = {
    # who: (reading, anything else)
    "stranger": (Severity.CRITICAL, Severity.CRITICAL),
    "newcomer": (Severity.CRITICAL, Severity.CRITICAL),
    "other": (Severity.CRITICAL, Severity.CRITICAL),
    "other_assistant": (Severity.CRITICAL, Severity.CRITICAL),
    "former": (Severity.HIGH, Severity.HIGH),
    "colleague": (Severity.MEDIUM, Severity.HIGH),
    "role": (Severity.MEDIUM, Severity.HIGH),
    "both": (Severity.HIGH, Severity.HIGH),
    "assistant": (Severity.MEDIUM, Severity.HIGH),
    "disconnected": (Severity.MEDIUM, Severity.HIGH),
    "signed_out": (Severity.LOW, Severity.MEDIUM),
}


def tasks(policy: Policy, stage: Stage) -> Iterable[Task]:
    for table, rules in policy.tables.items():
        form = stage.shapes[table]
        yield Task("table", table, "read")
        if form.view:
            continue
        yield Task("table", table, "add")
        moves = rules.company is not None and len(stage.companies) > 1 and form.key != [rules.company]
        for column in form.columns:
            only_a_number = [column.name] == form.key and column.name not in form.points  # what a row is called says nothing about whose it is
            if column.writable and not only_a_number and not (moves and column.name == rules.company):
                yield Task("table", table, "change", column.name)
        if moves:
            yield Task("table", table, "move", rules.company)
        yield Task("table", table, "remove")
    for function in policy.functions:
        yield Task("function", function, "call")
    for bucket in policy.files:
        for action in ("read", "add", "change", "remove"):
            yield Task("file", bucket, action)
    for tool in policy.assistant.tools if policy.assistant else {}:
        yield Task("tool", tool, "call")


def expected(policy: Policy, task: Task, caller: Caller) -> bool:
    """What the table of permissions says. Whatever is not in it is refused."""
    owner: str | None = None
    if task.kind == "table":
        table = policy.tables[task.thing]
        owner = table.belongs_to
        if task.action == "move":
            return False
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


def suits(policy: Policy, task: Task, caller: Caller) -> bool:
    """
    A door for assistants is tried by assistants, and by somebody without any token. Somebody who works for both companies only
    tries to move something to the other one, where they have the last role, unless this role may add things there anyway.
    """
    if caller.kind == "both":
        may_add = policy.tables[task.thing].add if task.action == "move" else []
        return task.action == "move" and not {list(policy.roles)[-1], SIGNED_IN, ANYONE} & set(may_add)
    return task.kind != "tool" or caller.kind in ("assistant", "other_assistant", "disconnected", "stranger")


def layer(attempt: Attempt | None) -> Layer | None:
    return Layer(result=attempt.result.value, told=attempt.told, same=attempt.same) if attempt else None


def judge(cell: Cell, makes_sense: bool) -> None:
    layers = [one for one in (cell.api, cell.database) if one]
    results = [one.result for one in layers]
    done = [one for one in layers if one.result == Tried.DONE]
    if not cell.expected and done:
        cell.verdict = Verdict.TOO_MUCH
        if all(one.same for one in done):
            cell.verdict, cell.why = Verdict.UNCLEAR, "same_value"
    elif cell.expected and len(done) == len(layers):
        cell.verdict = Verdict.OK
    elif Tried.BLOCKED in results:
        cell.verdict, cell.why = Verdict.UNCLEAR, "blocked"
    elif not makes_sense:
        cell.verdict, cell.why = Verdict.UNCLEAR, "never_works"
    else:
        cell.verdict = Verdict.TOO_LITTLE if cell.expected else Verdict.OK


def distinct(values: Iterable[str | None]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def allowed_to_run(project: Project, policy: Policy | None) -> None:
    if not project.keys.local and (policy is None or policy.authorization is None):
        raise ProjectError('This project is not on this computer. Say under "authorization" in the file who allowed this, for what and until when')


class Review:
    def __init__(self, project: Project, policy: Policy, sha256: str, *, strength: bool = True, say: Say = lambda _: None) -> None:
        self.project = project
        self.policy = policy
        self.sha256 = sha256
        self.strength = strength
        self.say = say
        self.stage = Stage(project, policy, may_touch_rules=project.keys.local or strength)
        self.tries = Tries(self.stage)

    def run(self) -> Result:
        allowed_to_run(self.project, self.policy)
        started, clock = datetime.datetime.now().astimezone(), time.monotonic()
        try:
            self.say("Adding people of its own" if self.policy.single_people else "Adding two companies of its own")
            self.stage.prepare()
            self.check_sessions()
            self.tries.check_door()
            cells = self.cells()
            findings = self.findings(cells)
            self.say("Looking for what is open and not in the table")
            self.stage.keep_alive()
            unlisted = self.unlisted()
            findings += [one for one in map(finding_of_open, unlisted) if one]
            rules = self.rules(cells) if self.strength else None
            self.stage.keep_alive()
            self.check_sessions()
            sessions = self.old_tokens(cells)
        finally:
            self.say("Removing what it has added")
            with undisturbed(self.say):
                self.stage.clean()
            if self.stage.left_behind:
                self.say("Not as it was before: " + "; ".join(self.stage.left_behind))
        findings.sort(key=lambda finding: (list(Severity).index(finding.severity), finding.id))
        version = self.project.db.execute("select current_setting('server_version')").fetchone()
        return Result(
            id=f"review-{started:%Y%m%d-%H%M%S}",
            started_at=started.isoformat(timespec="seconds"),
            seconds=round(time.monotonic() - clock, 1),
            tool=__version__,
            target=self.project.keys.url,
            local=self.project.keys.local,
            database=f"PostgreSQL {str(version[0]).split()[0]}" if version else "",
            policy=self.policy,
            policy_sha256=self.sha256,
            cells=cells,
            findings=findings,
            rules=rules,
            sessions=sessions,
            open=unlisted,
            left_behind=self.stage.left_behind,
        )

    def check_sessions(self) -> None:
        """A refusal says nothing about permissions if the token was no good to begin with. So each one is shown to the project."""
        for caller in self.stage.callers.values():
            if caller.token and caller.kind not in ("signed_out", "disconnected") and self.project.ask(caller, "GET", "/auth/v1/user").status_code != 200:
                raise ProjectError(f"The session of {caller.id} does not work, so its refusals would prove nothing")

    # The table ---------------------------------------------------------------------------------------------------------------

    def cells(self) -> list[Cell]:
        found: list[Cell] = []
        everybody = self.stage.callers.values()
        todo = list(tasks(self.policy, self.stage))
        for number, task in enumerate(todo, start=1):
            if number % 10 == 1:
                self.say(f"Trying {number} to {min(number + 9, len(todo))} of {len(todo)} things as {len(everybody)} callers")
            self.stage.keep_alive()
            row = [self.cell(task, caller) for caller in everybody if suits(self.policy, task, caller)]
            if row and row[0].why == "not_given":
                found += row
                continue
            works = any(cell.expected and Tried.DONE in [one.result for one in (cell.api, cell.database) if one] for cell in row)
            owner = None if works or task.kind == "tool" else self.tries.database(None, task)
            makes_sense = works or (owner is not None and (owner.result is Tried.DONE or owner.kept))
            for cell in row:
                judge(cell, makes_sense)
            found += row
        for table, rules in self.policy.tables.items():
            if isinstance(rules.change, list):
                self._any_column(table, found)
        return found

    def cell(self, task: Task, caller: Caller) -> Cell:
        cell = Cell(
            kind=task.kind,
            thing=task.thing,
            action=task.action,
            column=task.column,
            caller=caller.id,
            caller_kind=caller.kind,
            role=caller.role,
            expected=expected(self.policy, task, caller),
        )
        if task.kind == "table":
            rules, form = self.policy.tables[task.thing], self.stage.shapes[task.thing]
            if task.action == "add" and rules.add_with is None and rules.example is None:
                cell.why = "not_given"
                return cell
            # A row whose key has changed could not be put back for certain. So that is only tried where it is rolled back.
            if task.thing.split(".")[0] in self.policy.schemas and task.column not in form.key:
                cell.api = layer(self.tries.api(caller, task))
        elif task.kind != "function" or task.thing.split(".")[0] in self.policy.schemas:
            cell.api = layer(self.tries.api(caller, task))
        if task.kind != "tool" and not self._is_public(task):
            cell.database = layer(self.tries.database(caller, task))
        return cell

    def _is_public(self, task: Task) -> bool:
        """The files of a public bucket are given to everybody with the address, and no rule of the database is asked."""
        if (task.kind, task.action) != ("file", "read"):
            return False
        found = self.project.db.execute("select public from storage.buckets where id = %s", [task.thing]).fetchone()
        return bool(found and found[0])

    def _any_column(self, table: str, cells: list[Cell]) -> None:
        """If the policy says who may change a row, and not which columns, one column that can be changed is enough."""
        for caller in {cell.caller for cell in cells}:
            row = [cell for cell in cells if (cell.thing, cell.action, cell.caller) == (table, "change", caller) and cell.expected]
            if any(cell.verdict is Verdict.OK for cell in row):
                cells[:] = [cell for cell in cells if cell not in row or cell.verdict is Verdict.OK]

    # Findings ------------------------------------------------------------------------------------------------------------------

    def findings(self, cells: list[Cell]) -> list[Finding]:
        groups: dict[tuple[Verdict, str, str, str, str, tuple[str, ...]], list[Cell]] = {}
        for cell in cells:
            if cell.verdict in (Verdict.TOO_MUCH, Verdict.TOO_LITTLE):
                open_at = tuple(which for which in ("api", "database") if self._differs(cell, which))
                groups.setdefault((cell.verdict, cell.kind, cell.thing, cell.action, cell.caller_kind, open_at), []).append(cell)
        found: dict[str, Finding] = {}
        for (*_, action, who, layers), group in groups.items():
            kind, thing = group[0].kind, group[0].thing
            too_much = group[0].verdict is Verdict.TOO_MUCH
            direction: Direction = "too_much" if too_much else "too_little"
            cause = self.cause(group, list(layers)) if too_much else None
            severity = SEVERITY[who][action != "read"] if too_much else Severity.HIGH
            if too_much and all(cell.api is not None and cell.api.result in (Tried.REFUSED, Tried.NOTHING) for cell in group):
                severity = Severity.LOW  # the API stops it before it gets there
            gives_rights = too_much and kind == "table" and thing in self.stage.gives_rights and action not in ("read", "remove")
            if gives_rights and severity is not Severity.LOW:
                severity = Severity.CRITICAL
            why = [action] if cause is None else [*layers, cause.kind, *(cause.policies if cause.kind == "policy" else [])]
            label = ".".join([direction, kind, thing, *why])
            finding = found.setdefault(label, Finding(id=label, direction=direction, severity=severity, kind=kind, thing=thing, layers=list(layers), cause=cause))
            roles = [cell.role for cell in group if cell.role and who not in ("former", "signed_out", "disconnected", "other_assistant")]
            finding.acts.append(Act(action=action, columns=distinct(cell.column for cell in group), who=who, roles=distinct(roles)))
            finding.gives_rights = finding.gives_rights or gives_rights
            finding.severity = min(finding.severity, severity, key=list(Severity).index)
            finding.evidence += [self._evidence(cell) for cell in group[:2]] if len(finding.evidence) < 8 else []
        return [finding for finding in found.values() if not self._is_covered(finding, list(found.values()))]

    @staticmethod
    def _is_covered(finding: Finding, others: list[Finding]) -> bool:
        """Nobody has to be told twice to repair the same rule, once for the API and once for what only the database would let through."""
        if finding.severity is not Severity.LOW or finding.cause is None or finding.cause.kind != "policy":
            return False
        return any(
            other.severity is not Severity.LOW and other.thing == finding.thing and other.cause and set(finding.cause.policies) <= set(other.cause.policies) for other in others
        )

    def _differs(self, cell: Cell, which: str) -> bool:
        one: Layer | None = getattr(cell, which)
        return one is not None and (one.result == Tried.DONE) is not cell.expected

    def _evidence(self, cell: Cell) -> str:
        told = [f"{which}: {one.result} ({one.told})" for which, one in (("API", cell.api), ("database", cell.database)) if one]
        return f"{cell.caller}, {cell.task}: {', '.join(told)}"

    def _policies(self, table: str) -> list[tuple[str, str, str, str | None, str | None]]:
        """Name, command, kind and the two conditions of each rule. For files only the rules that name the bucket."""
        schema, plain = ("storage", "objects") if "." not in table else table.split(".", 1)
        rows = self.project.db.execute(
            "select policyname, cmd, permissive, qual, with_check from pg_policies where schemaname = %s and tablename = %s order by policyname", [schema, plain]
        ).fetchall()
        return [row for row in rows if "." in table or table in f"{row[3]}{row[4]}" or "bucket_id" not in f"{row[3]}{row[4]}"]

    def _rewrite(self, table: str, policy: str, *, using: str | None = None, check: str | None = None) -> None:
        target = name(table) if "." in table else name("storage.objects")
        query = sql.SQL("alter policy {} on {}").format(sql.Identifier(policy), target)
        if using is not None:
            query += sql.SQL(f" using ({using})")
        if check is not None:
            query += sql.SQL(f" with check ({check})")
        self.project.db.execute(query)

    def cause(self, group: list[Cell], layers: list[str]) -> Cause:
        """What lets it through. Several roles can come in by several rules, so each of them is asked."""
        cell = group[0]
        if cell.kind in ("function", "tool"):
            return Cause(kind="function")
        if self._is_public(Task(cell.kind, cell.thing, cell.action)):
            return Cause(kind="public_bucket")
        if "database" not in layers:
            return Cause(kind="api_only")
        if cell.kind == "table" and (view := self.stage.shapes[cell.thing].view):
            return cause_of_view(view)
        if cell.kind == "table" and not self.stage.shapes[cell.thing].protected:
            return Cause(kind="no_rls")
        once: dict[str, Cell] = {}
        for one in group:
            once.setdefault(one.caller, one)
        found = [self._guilty(one) for one in once.values()]
        policies = [cause for cause in found if cause.kind == "policy"]
        return Cause(kind="policy", policies=distinct(policy for cause in policies for policy in cause.policies)) if policies else found[0]

    def _guilty(self, cell: Cell) -> Cause:
        """Takes the rules away one by one. The one without which it is refused is the one that lets it through."""
        task = Task(cell.kind, cell.thing, cell.action, cell.column)
        caller = self.stage.callers[cell.caller]
        command = {"read": "SELECT", "add": "INSERT", "remove": "DELETE"}.get(cell.action, "UPDATE")
        rules = [(policy, which, using, check) for policy, which, kind, using, check in self._policies(cell.thing) if kind == "PERMISSIVE" and which in ("ALL", "SELECT", command)]
        names = [policy for policy, which, *_ in rules if which in ("ALL", command)]
        if not self.stage.may_touch_rules:
            return Cause(kind="candidates", policies=names)
        guilty = {}
        try:
            for policy, which, using, check in rules:
                with self.stage.tried():
                    self._rewrite(cell.thing, policy, using="false" if using else None, check="false" if check else None)
                    if self.tries.database(caller, task).result is not Tried.DONE:
                        guilty[policy] = which
        except (psycopg.errors.LockNotAvailable, psycopg.errors.InsufficientPrivilege):
            return Cause(kind="candidates", policies=names)
        # Whoever changes a row has to see it first. If seeing it were wrong as well, that would be a finding of its own.
        if set(guilty.values()) - {"SELECT"} and cell.action != "read":
            guilty = {policy: which for policy, which in guilty.items() if which != "SELECT"}
        return Cause(kind="policy", policies=list(guilty)) if guilty else Cause(kind="unknown", policies=names)

    # How much would the review notice? --------------------------------------------------------------------------------------------

    def rules(self, cells: list[Cell]) -> list[Rule]:
        """
        Takes every protection away for a moment, inside a transaction that is never finished, and looks whether a check notices.
        Without this, "all passed" could also mean that nothing was looked at.
        """
        closed = [cell for cell in cells if not cell.expected and cell.database and cell.database.result != Tried.DONE]
        found: list[Rule] = []
        for table in [*self.policy.tables, *self.policy.files]:
            self.say(f"Taking the rules of {table} away, one at a time")
            nearby = sorted(closed, key=lambda cell: cell.thing != table)
            if "." in table and not self.stage.shapes[table].protected:
                continue  # its rules are written and not in force, so there is nothing to take away
            if "." in table:
                off = sql.SQL("alter table {} disable row level security").format(name(table))
                by = self._without(table, nearby, partial(self.project.db.execute, off))
                found.append(Rule(table=table, name="", part="on", noticed=bool(by), by=by))
            for policy, _, _, using, check in self._policies(table):
                both: list[tuple[Half, str | None]] = [("using", using), ("check", check)]
                halves = [half for half, condition in both if condition is not None and condition.strip("() ") != "true"]
                if halves:
                    found.append(self._rule(table, policy, halves, nearby))
        return found

    def _rule(self, table: str, policy: str, halves: list[Half], cells: list[Cell]) -> Rule:
        """Each half of a rule is opened alone and then both, because one often holds what the other has let go."""
        alone = {half: self._without(table, cells, partial(self._rewrite, table, policy, **{half: "true"})) for half in halves}
        by = [one for ones in alone.values() for one in ones]
        if not by and len(halves) > 1:
            by = self._without(table, cells, partial(self._rewrite, table, policy, **dict.fromkeys(halves, "true")))
        return Rule(table=table, name=policy, part="rule", noticed=bool(by), by=by[:3], no_difference=[half for half, ones in alone.items() if by and not ones])

    def _without(self, table: str, cells: list[Cell], take_away: Callable[[], object]) -> list[str]:
        """What got through meanwhile that had been refused before."""
        by: list[str] = []
        try:
            with self.project.db.transaction(force_rollback=True):
                self.project.db.execute("set local lock_timeout = '5s'")
                take_away()
                for cell in cells:
                    if by and cell.thing != table:
                        break
                    task = Task(cell.kind, cell.thing, cell.action, cell.column)
                    if len(by) < 3 and self.tries.database(self.stage.callers[cell.caller], task).result is Tried.DONE:
                        by.append(f"{cell.task} / {cell.caller}")
        except psycopg.errors.LockNotAvailable:
            raise ProjectError(f"{table} is in use, so its rules could not be taken away for a moment. Try again, or use --no-strength") from None
        except psycopg.errors.InsufficientPrivilege:
            pass  # not ours to change: counts as not noticed, which is the careful answer
        return by

    # What an old token opens ---------------------------------------------------------------------------------------------------------

    def old_tokens(self, cells: list[Cell]) -> list[Session]:
        """For the report: how long a token would live, and what one from before still opens. If it should end, the table says so too."""
        first = next(iter(self.policy.roles))
        person = self.stage.one.people[first]
        assistant = self.stage.callers.get(f"assistant_{first}")
        self.say("Trying old tokens")
        found = []
        all_of_them: list[tuple[Old, Caller | None]] = [("left", person if self.stage.before_leaving else None), ("signed_out", person), ("disconnected", assistant)]
        for what, model in all_of_them:
            if model is None or (self.stage.assistant is None and what == "disconnected"):
                continue
            good = [cell for cell in cells if cell.caller == model.id and cell.action == "read" and cell.expected and cell.verdict is Verdict.OK]
            things = [Task(cell.kind, cell.thing, cell.action) for cell in good]
            old = self.stage.before_leaving if what == "left" else self.stage.callers.get(what)
            if old is None and what == "signed_out":
                old = self.stage.again(person, what)
                self.project.sign_out(old)
            elif old is None and self.stage.assistant:
                self.project.disconnect_assistant(person, self.stage.assistant)
                old = model
            assert old is not None
            still = [task.thing for task in things if self.tries.api(old, task).result is Tried.DONE]
            lives = round((old.claims["exp"] - old.claims["iat"]) / 60)
            found.append(Session(what=what, expected=getattr(self.policy.sessions, what), still_open=still, minutes=lives, tried=len(things)))
        return found

    # What nobody has written down -------------------------------------------------------------------------------------------------------

    def unlisted(self) -> list[Open]:
        db = self.project.db
        listed = {*self.policy.tables, *self.policy.functions, *self.policy.files}
        found: list[Open] = []
        any_column = "has_any_column_privilege('{0}', c.oid, '{1}')"
        may = ", ".join(
            f"{any_column.format(role, 'select')}, {any_column.format(role, 'select, insert, update')} or has_table_privilege('{role}', c.oid, 'delete')"
            for role in ("anon", "authenticated")
        )
        tables = db.execute(
            "select n.nspname || '.' || c.relname, c.relkind in ('r', 'p') and not c.relrowsecurity, "
            "case c.relkind when 'v' then case when coalesce(c.reloptions::text ~* 'security_invoker=(true|on|1|yes)', false) then 'view_as_asker' else 'view' end "
            f"when 'm' then 'materialized_view' else '' end, {may} "
            "from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = any (%s) and c.relkind in ('r', 'v', 'm', 'f', 'p') order by 1",
            [self.policy.schemas],
        ).fetchall()
        for table, unprotected, view, anon_sees, anon, account_sees, account in tables:
            if table in listed or not (anon or account):
                continue
            query = sql.SQL("select from {} limit 1").format(name(table))
            callers = [self.stage.callers[who] for who, sees in (("stranger", anon_sees), ("newcomer", account_sees)) if sees]
            seen = [caller.id for caller in callers if self._sees(caller, query) and not self._only_their_own(caller, table)]
            readable = [who for who, one in (("stranger", anon), ("newcomer", account)) if one]
            found.append(Open(kind="view" if view else "table", thing=table, seen_by=seen, readable=readable, unprotected=unprotected, view=view))
        functions = db.execute(
            "select n.nspname || '.' || p.proname, bool_or(has_function_privilege('anon', p.oid, 'execute')), "
            "bool_or(has_function_privilege('authenticated', p.oid, 'execute')) "
            "from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = any (%s) and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype "
            "and not exists (select from pg_depend d where d.objid = p.oid and d.deptype = 'e') group by 1 order by 1",
            [self.policy.schemas],
        ).fetchall()
        for function, anon, authenticated in functions:
            if function not in listed and (anon or authenticated):
                found.append(Open(kind="function", thing=function, readable=[who for who, may in (("stranger", anon), ("newcomer", authenticated)) if may]))
        for bucket, public in db.execute("select id, public from storage.buckets order by id").fetchall():
            if bucket not in listed:
                found.append(Open(kind="bucket", thing=bucket, readable=["stranger"] if public else [], seen_by=[]))
        for one in found:
            if reason := self.policy.leave_out.get(one.thing):
                one.reason = reason.model_dump(exclude_none=True)
        return found

    def _sees(self, caller: Caller, query: sql.SQL | sql.Composed, *, if_unsure: bool = False) -> bool:
        db = self.project.db
        with self.stage.tried():
            self.stage.speak_as(caller)
            db.execute(sql.SQL("set local role {}").format(sql.Identifier(str(caller.claims.get("role", "anon")))))
            try:
                with db.transaction():
                    return db.execute(query).rowcount > 0
            except psycopg.Error:
                return if_unsure

    def _only_their_own(self, caller: Caller, table: str) -> bool:
        """Whether everything they see is about themselves, such as their own profile. That needs nobody's decision."""
        if caller.person is None:
            return False
        about = [caller.person, self.stage.address(caller.id)]
        others = sql.SQL("select from {} t where not (t::text like any ({})) limit 1").format(name(table), sql.Literal([f"%{one}%" for one in about]))
        return self._sees(caller, others, if_unsure=True) is False


def cause_of_view(view: str) -> Cause:
    return Cause(kind="view_as_asker" if view == "view_as_asker" else "materialized_view" if view == "materialized_view" else "view")


def finding_of_open(one: Open) -> Finding | None:
    """What was seen, and a table without row level security, which only looks closed as long as it is empty. All else is not judged."""
    if one.reason is not None or not (one.seen_by or one.unprotected):
        return None
    who = one.seen_by or one.readable
    return Finding(
        id=f"unlisted.{one.kind}.{one.thing}",
        direction="unlisted",
        severity=SEVERITY[who[0]][0],
        kind=one.kind,
        thing=one.thing,
        acts=[Act(action="read" if one.seen_by else "anything", who=each) for each in who],
        layers=["database"],
        cause=Cause(kind="no_rls") if one.unprotected else cause_of_view(one.view) if one.view else None,
    )
