"""Writes the report. It knows only what was recorded, and leaves nothing out that would make it look better."""

from __future__ import annotations

import base64
import hashlib
import re
from collections import Counter
from collections.abc import Iterable
from importlib.resources import files
from typing import Any, Literal

import jinja2
import yaml
from markupsafe import Markup, escape

from .policy import Bucket, PlainLoader, Policy, Table, Words
from .record import Act, Cause, Cell, Finding, Result, Severity, Verdict

Language = Literal["en", "ar"]
LANGUAGES: tuple[Language, ...] = ("en", "ar")
MAIN = ("role", "colleague")
Thing = tuple[str, str]


class Speaker:
    """The texts of one language, filled in."""

    def __init__(self, language: Language, policy: Policy) -> None:
        self.language = language
        self.policy = policy
        self.texts: dict[str, Any] = yaml.load(files(__package__).joinpath(f"texts/{language}.yaml").read_text("utf-8"), PlainLoader)  # noqa: S506
        self.direction: str = self.texts["direction"]

    def get(self, key: str) -> Any:
        value: Any = self.texts
        for part in key.split("."):
            value = value[part]
        return value

    def has(self, key: str) -> bool:
        part, _, name = key.partition(".")
        return name in self.texts[part]

    def __call__(self, key: str, **values: Any) -> Markup:
        """Values are set apart, so that a name in one direction does not turn a sentence in the other around."""
        parts = re.split(r"\{(\w+)\}", str(self.get(key)))
        return Markup("").join(escape(part) if index % 2 == 0 else self.apart(values[part]) for index, part in enumerate(parts))

    def apart(self, value: Any) -> Markup:
        if isinstance(value, Markup):
            return value
        return Markup("<bdi>{}</bdi>").format(value) if isinstance(value, str) and value else escape(value)

    def words(self, text: Words | dict[str, str]) -> str:
        """In this language, or in the other one if nobody has written it. Better a foreign word than a missing one."""
        both = text.model_dump(exclude_none=True) if isinstance(text, Words) else text
        return str(both.get(self.language) or next(iter(both.values())))

    def join(self, values: Iterable[Any]) -> Markup:
        return Markup(escape(self.get("comma"))).join(self.apart(value) for value in values)

    def date(self, iso: str) -> Markup:
        year, month, day = iso[:10].split("-")
        return Markup("{}").format(str(self.get("date")).format(day=int(day), month=self.get("months")[int(month) - 1], year=year))

    # Names ----------------------------------------------------------------------------------------------------------------------

    def thing(self, thing: Thing) -> str:
        kind, name = thing
        tools = self.policy.assistant.tools if self.policy.assistant else {}
        every: dict[str, Any] = {"table": self.policy.tables, "file": self.policy.files, "function": self.policy.functions, "tool": tools}
        known = every.get(kind, {})
        title = known[name].title if name in known else None
        return self.words(title) if title else name.rpartition(".")[2].replace("_", " ").capitalize()

    def place(self, name: str) -> Markup:
        """With the name in the database, for whoever has to repair it."""
        return Markup('<bdi dir="ltr">{}</bdi>').format(name if "." in name else f"storage.objects ({name})")

    def role(self, role: str) -> str:
        return str(self.get(f"allowed.{role}")) if role in ("self", "signed_in", "anyone") else self.words(self.policy.roles[role])

    def action(self, action: str) -> Markup:
        name, _, columns = action.partition(":")
        if columns == "*":
            return self("table.other_columns")
        return self("action.change_columns", columns=self.join(columns.split(","))) if columns else self(f"action.{name}")

    def who(self, kind: str, roles: list[str]) -> Markup:
        """In an app without companies some kinds of people have another name."""
        alone = f"who_alone.{kind}"
        return self(alone if self.policy.single_people and self.has(alone) else f"who.{kind}", roles=self.join(self.role(role) for role in roles))

    def kinds(self, kinds: Iterable[str]) -> Markup:
        return self.join(self.who(kind, []) if kind not in ("role", "assistant") else self("table.assistant") if kind == "assistant" else "" for kind in kinds)

    # A finding ---------------------------------------------------------------------------------------------------------------------

    def headline(self, finding: Finding) -> Markup:
        thing = self.thing((finding.kind, finding.thing))
        if finding.direction in ("too_little", "secret"):
            return self(f"finding.{finding.direction}", thing=thing)
        order = ["stranger", "newcomer", "other", "other_assistant", "former", "both", "role", "colleague", "assistant", "disconnected", "signed_out"]
        acts = sorted({act.who: act for act in finding.acts}.values(), key=lambda act: order.index(act.who))
        who = self.who(acts[0].who, acts[0].roles)
        return self(f"finding.{finding.direction}", thing=thing, who=self("and_others", some=who) if len(acts) > 1 else who)

    def people(self, finding: Finding) -> list[tuple[Markup, Markup]]:
        """Each kind of person once, with everything it can do."""
        found: dict[Markup, list[Markup]] = {}
        for act in finding.acts:
            found.setdefault(self.who(act.who, act.roles), []).append(self.act(act))
        return [(who, self.join(dict.fromkeys(actions))) for who, actions in found.items()]

    def act(self, act: Act) -> Markup:
        return self.action(f"{act.action}:{','.join(act.columns)}" if act.action == "change" else act.action)

    def cause(self, finding: Finding) -> Markup:
        if finding.direction == "too_little":
            return self("cause.too_little")
        if finding.direction == "unlisted":
            who = self.kinds(act.who for act in finding.acts)
            if finding.cause and finding.cause.kind == "no_rls":
                return self("cause.unlisted_no_rls", who=who)
            return Markup(" ").join([self("cause.unlisted", who=who), *([self(f"cause.{finding.cause.kind}")] if finding.cause else [])])
        if finding.cause is None:
            return self("site.found", file=self.join(finding.evidence))
        kind = "tool" if finding.kind == "tool" else finding.cause.kind
        return self(f"cause.{kind}", policies=self.policies(finding.cause))

    def todo(self, finding: Finding) -> Markup:
        place = self.place(finding.thing) if finding.kind in ("table", "file") else Markup('<bdi dir="ltr">{}</bdi>').format(finding.thing)
        if finding.direction == "secret":
            return self("site.found", file=self.join(finding.evidence))
        if finding.direction == "unlisted":
            return self("todo.unlisted_no_rls" if finding.cause and finding.cause.kind == "no_rls" else "todo.unlisted", place=place)
        kind = "too_little" if finding.direction == "too_little" else "tool" if finding.kind == "tool" else finding.cause.kind if finding.cause else "unknown"
        policies = self.policies(finding.cause) if finding.cause else ""
        return self(f"todo.{kind}", place=place, policies=policies, allowed=self.allowed(finding))

    def policies(self, cause: Cause) -> Markup:
        """In quotes that belong to the name, because most names of rules are whole sentences."""
        return Markup(escape(self.get("comma"))).join(Markup('<bdi dir="ltr">"{}"</bdi>').format(policy) for policy in cause.policies)

    def allowed(self, finding: Finding) -> Markup:
        """What the table of permissions says about everything that this finding is about."""
        said: list[Markup] = []
        part: Table | Bucket | None = self.policy.tables.get(finding.thing) or self.policy.files.get(finding.thing)
        for act in finding.acts:
            who: list[str]
            if act.action == "move":
                who = []
            elif act.action == "add_for" and isinstance(part, Table):
                who = [role for role in part.add if role in self.policy.roles]
            elif act.action == "call":
                tools = self.policy.assistant.tools if self.policy.assistant else {}
                who = (self.policy.functions.get(finding.thing) or tools[finding.thing]).call
            elif act.action == "change" and isinstance(part, Table) and isinstance(part.change, dict):
                who = list(dict.fromkeys(role for column in act.columns for role in part.change.get(column, [])))
            else:
                who = getattr(part, act.action)
            line = self("allowed.line", action=self.act(act), who=self.join(self.role(one) for one in who)) if who else self("allowed.nobody", action=self.act(act))
            if line not in said:
                said.append(line)
        if isinstance(part, Table) and part.company and not self.policy.single_people:
            said.append(self("allowed.company", column=part.company))
        if part is not None and self.policy.assistant is not None:
            allowed = [self.action(action) for action in part.assistant]
            said.append(self("allowed.assistants", actions=self.join(allowed)) if allowed else self("allowed.no_assistants"))
        return Markup(" ").join(said)

    def sql(self, finding: Finding) -> str:
        """Only where one statement is right whatever the app is like."""
        kind = finding.cause.kind if finding.cause else ""
        thing = ".".join(part if re.fullmatch("[a-z_][a-z0-9_]*", part) else '"' + part.replace('"', '""') + '"' for part in finding.thing.split(".", 1))
        return {
            "no_rls": f"alter table {thing} enable row level security;",
            "view": f"alter view {thing} set (security_invoker = on);",
            "public_bucket": "update storage.buckets set public = false where id = '{}';".format(finding.thing.replace("'", "''")),
        }.get(kind, "")


def render(result: Result, languages: tuple[Language, ...] = LANGUAGES, before: Result | None = None) -> str:
    environment = jinja2.Environment(loader=jinja2.PackageLoader(__package__), autoescape=True, undefined=jinja2.StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    script = files(__package__).joinpath("templates/language.js").read_text("utf-8").strip()
    policy = result.policy
    roles = list(policy.roles)
    has_assistant = any(cell.caller_kind == "assistant" for cell in result.cells)
    rows = [cell for cell in result.cells if cell.kind != "tool"]
    counts = {kind: [cell.verdict for cell in result.cells if cell.kind == kind] for kind in ("table", "function", "file", "tool")}
    unclear: dict[tuple[Thing, str, str], list[str]] = {}
    for cell in result.unclear:
        where = ((cell.kind, cell.thing), f"change:{cell.column}" if cell.action == "change" else cell.action, cell.why)
        unclear.setdefault(where, []).append(cell.caller_kind if cell.caller_kind != "role" else "colleague")
    assistants = [cell for cell in result.cells if cell.caller_kind in ("assistant", "other_assistant")]
    return environment.get_template("report.html.j2").render(
        result=result,
        policy=policy,
        speakers=[Speaker(language, policy) for language in languages],
        fonts=fonts(languages),
        style=Markup(files(__package__).joinpath("templates/report.css").read_text("utf-8")),
        script=Markup(script),
        script_hash=base64.b64encode(hashlib.sha256(script.encode()).digest()).decode(),
        things=len({cell.task for cell in result.cells}),
        callers=len({cell.caller for cell in result.cells}),
        ways="both" if any(cell.api for cell in result.cells) else "database",
        noticed=sum(rule.noticed for rule in result.rules or []),
        missed=[rule for rule in result.rules or [] if not rule.noticed],
        halves=[rule for rule in result.rules or [] if rule.no_difference],
        since=compared(result, before) if before else None,
        table=matrix(rows, roles, has_assistant),
        tools=[(thing[1], row) for thing, lines in matrix([cell for cell in result.cells if cell.kind == "tool"], roles, False) for _, row in lines],
        columns=len(roles) + 2 + has_assistant,
        others=sorted({cell.caller_kind for cell in rows if cell.caller_kind not in (*MAIN, "assistant")}),
        has_assistant=has_assistant,
        assistant_checks=len(assistants),
        assistant_open=any(cell.verdict is Verdict.TOO_MUCH for cell in assistants),
        unjudged=result.not_judged,
        left_out=[one for one in result.open if one.reason is not None],
        counts=[
            (kind, (told[Verdict.OK], told[Verdict.TOO_MUCH] + told[Verdict.TOO_LITTLE], told[Verdict.UNCLEAR])) for kind, told in ((k, Counter(v)) for k, v in counts.items() if v)
        ],
        unclear=[(where, list(dict.fromkeys(who))) for where, who in unclear.items()],
    )


Box = tuple[str, str]
"""What the table of permissions says, as a key of the texts, and whether that is so."""


def matrix(cells: list[Cell], roles: list[str], has_assistant: bool) -> list[tuple[Thing, list[tuple[str, list[Box]]]]]:
    """For each thing its actions, and in each line what each role, everybody else and assistants may, and whether that is so."""
    things: dict[Thing, dict[str, list[Cell]]] = {}
    for cell in cells:
        things.setdefault((cell.kind, cell.thing), {}).setdefault(cell.action, []).append(cell)
    found = []
    for thing, actions in things.items():
        lines: list[tuple[str, list[Cell]]] = []
        for action in ("read", "add", "add_for", "change", "move", "remove", "call"):
            group = actions.get(action, [])
            if action == "change" and group and thing[0] == "table":
                # Columns that the same people may change share a line. All that nobody may change share the last one.
                shared: dict[tuple[str, ...], list[str]] = {}
                for column in dict.fromkeys(str(cell.column) for cell in group):
                    who = tuple(sorted(cell.caller for cell in group if cell.column == column and cell.expected))
                    shared.setdefault(who, []).append(column)
                for who, columns in sorted(shared.items(), key=lambda one: not one[0]):
                    named = [*columns[:3], *(["…"] if len(columns) > 3 else [])]
                    lines.append(("change:" + (",".join(named) if who else "*"), [cell for cell in group if cell.column in columns]))
                if len(shared) == 1:  # the same for all columns
                    lines[-1] = ("change", lines[-1][1])
            elif group:
                lines.append((action, group))
        boxes = []
        for action, group in lines:
            row = [box([cell for cell in group if cell.role == role and cell.caller_kind in MAIN]) for role in roles]
            row.append(box([cell for cell in group if cell.caller_kind not in (*MAIN, "assistant")]))
            if has_assistant:
                row.append(box([cell for cell in group if cell.caller_kind == "assistant"]))
            boxes.append((action, row))
        if thing[0] == "tool":  # tried by assistants only, so the assistant of a role stands in the column of the role
            boxes = [
                (
                    action,
                    [box([cell for cell in group if cell.caller == f"assistant_{role}"]) for role in roles]
                    + [box([cell for cell in group if cell.caller not in {f"assistant_{role}" for role in roles}])],
                )
                for action, group in lines
            ]
        found.append((thing, boxes))
    return found


def box(cells: list[Cell]) -> Box:
    if not cells:
        return "", ""
    verdicts = {cell.verdict for cell in cells}
    state = "bad" if verdicts & {Verdict.TOO_MUCH, Verdict.TOO_LITTLE} else "open" if Verdict.UNCLEAR in verdicts else "can" if any(cell.expected for cell in cells) else "cannot"
    if all(cell.expected for cell in cells):
        return "yes", state
    if not any(cell.expected for cell in cells):
        return "no", state
    # A role may do it with what belongs to oneself. Others may do it if they have an account.
    return "own" if any(cell.caller_kind == "colleague" for cell in cells) else "account" if any(cell.caller_kind == "stranger" for cell in cells) else "yes", state


def compared(now: Result, before: Result) -> dict[str, Any]:
    """By what has to be repaired. The rule that lets somebody in may have a new name, and it is still the same thing."""

    def names(result: Result) -> dict[str, Finding]:
        return {f"{one.direction}.{one.kind}.{one.thing}.{one.severity is Severity.LOW}": one for one in result.findings}

    old, new = names(before), names(now)
    return {
        "date": before.started_at,
        "fixed": [one for name, one in old.items() if name not in new and proven(one, now)],
        "untried": [one for name, one in old.items() if name not in new and not proven(one, now)],
        "still": [one for name, one in new.items() if name in old],
        "new": [one for name, one in new.items() if name not in old],
        "before": len({cell.task for cell in before.cells}),
    }


def proven(old: Finding, now: Result) -> bool:
    """Whether what was found before was tried again. If not, nobody can say that it has been repaired."""
    if old.direction == "secret":
        return now.site is not None
    if old.direction == "unlisted":  # taken away, or written into the table of permissions since
        return all(one.thing != old.thing or one.reason is not None for one in now.open)
    actions = {act.action for act in old.acts}
    again = [cell for cell in now.cells if (cell.kind, cell.thing) == (old.kind, old.thing) and cell.action in actions]
    return {cell.action for cell in again} == actions and all(cell.verdict is not Verdict.UNCLEAR for cell in again)


def fonts(languages: tuple[Language, ...]) -> Markup:
    """Ordinary fonts, inside the file, so that the report looks the same everywhere and asks nobody on the internet."""
    wanted = [("Arimo", 400, "Arimo-Regular"), ("Arimo", 700, "Arimo-Bold")]
    if "ar" in languages:
        wanted += [("Noto Naskh Arabic", 400, "NotoNaskhArabic-Regular"), ("Noto Naskh Arabic", 700, "NotoNaskhArabic-Bold")]
    rules = []
    for family, weight, name in wanted:
        data = base64.b64encode(files(__package__).joinpath(f"fonts/{name}.woff2").read_bytes()).decode()
        rules.append(f'@font-face{{font-family:"{family}";font-weight:{weight};src:url(data:font/woff2;base64,{data}) format("woff2")}}')
    return Markup("".join(rules))
