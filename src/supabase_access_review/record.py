"""What was tried and what came of it, in no language at all. The report is written from this and from nothing else."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from .policy import Policy

Kind = Literal["table", "file", "function", "tool"]
Direction = Literal["too_much", "too_little", "unlisted", "secret"]
RulePart = Literal["on", "rule"]
Half = Literal["using", "check"]
Old = Literal["left", "signed_out", "disconnected"]


class Verdict(str, Enum):
    OK = "ok"
    TOO_MUCH = "too_much"  # done, and should have been refused
    TOO_LITTLE = "too_little"  # refused, and should have been done
    UNCLEAR = "unclear"  # nothing proven either way


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Layer(Entry):
    result: str
    told: str
    same: bool = False
    """Whether only the value that was there already was written again."""


class Cell(Entry):
    """One thing, tried by one caller."""

    kind: Kind
    thing: str
    action: str
    column: str | None = None
    caller: str
    caller_kind: str
    role: str | None = None
    expected: bool
    api: Layer | None = None
    database: Layer | None = None
    verdict: Verdict = Verdict.UNCLEAR
    why: str = ""
    """If unclear: a key of the report's texts."""

    @property
    def task(self) -> str:
        return ".".join(part for part in (self.kind, self.thing, self.action, self.column) if part)


class Cause(Entry):
    """What lets it through. Found by taking one rule away and trying again."""

    kind: Literal["policy", "no_rls", "function", "api_only", "public_bucket", "view", "view_as_asker", "materialized_view", "candidates", "unknown"]
    policies: list[str] = []


class Act(Entry):
    """Who did what, although it is not in the table, or could not, although it is."""

    action: str
    columns: list[str] = []
    who: str
    """The kind of caller."""
    roles: list[str] = []


class Finding(Entry):
    """One thing to repair. Whatever has the same cause is one finding, however many people and actions it opens."""

    id: str
    """Stays the same from one review to the next, so that two can be compared."""
    direction: Direction
    severity: Severity
    kind: str
    thing: str
    acts: list[Act] = []
    layers: list[str] = []
    cause: Cause | None = None
    evidence: list[str] = []
    gives_rights: bool = False
    """About the table that says who has which role."""

    @property
    def before_launch(self) -> bool:
        return self.severity is not Severity.LOW


class Rule(Entry):
    """One protection that was taken away for a moment, to see whether the review notices."""

    table: str
    name: str
    part: RulePart
    noticed: bool
    by: list[str] = []
    no_difference: list[Half] = []
    """Halves of the rule that let nothing through when only they were opened, because something else held it."""


class Session(Entry):
    """What an old token still opens."""

    what: Old
    expected: Literal["ends", "expires"]
    still_open: list[str] = []
    minutes: int = 0
    """How long a token lives from the moment it is given out."""
    tried: int = 0


class Open(Entry):
    """Something that the project offers over its API and that is not in the table of permissions."""

    kind: Literal["table", "view", "function", "bucket"]
    thing: str
    seen_by: list[str] = []
    """Who could see something in it: stranger, newcomer."""
    readable: list[str] = []
    """Who may ask at all."""
    unprotected: bool = False
    """A table without row level security."""
    view: str = ""
    reason: dict[str, str] | None = None
    """If it is left out on purpose: why."""


class Result(Entry):
    format: Literal[1] = 1
    id: str
    started_at: str
    seconds: float
    tool: str
    target: str
    local: bool
    database: str
    policy: Policy
    policy_sha256: str
    cells: list[Cell]
    findings: list[Finding]
    rules: list[Rule] | None = None
    """None if the strength was not measured."""
    sessions: list[Session] = []
    open: list[Open] = []
    site: dict[str, Any] | None = None
    left_behind: list[str] = []

    def text(self) -> str:
        return self.model_dump_json(by_alias=True, exclude_none=True, indent=1) + "\n"

    @property
    def unclear(self) -> list[Cell]:
        return [cell for cell in self.cells if cell.verdict is Verdict.UNCLEAR]

    @property
    def not_judged(self) -> list[Open]:
        """Open, not in the table of permissions, and not left out with a reason."""
        judged = {finding.thing for finding in self.findings if finding.direction == "unlisted"}
        return [one for one in self.open if one.reason is None and one.thing not in judged]

    @property
    def verdict(self) -> Literal["hold", "unclear", "ready"]:
        if any(finding.before_launch for finding in self.findings):
            return "hold"
        return "unclear" if self.unclear or self.not_judged or not self.cells else "ready"
