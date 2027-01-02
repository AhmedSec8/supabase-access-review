"""
The comment on a pull request: what the change opens, what it closes, and what could not be decided, against the review of the base branch.

Only names of tables, rules and kinds of people go in. Never a key, a token or an address, also if one has slipped into a name.
"""

from __future__ import annotations

import html
import re

from .record import Finding, Result
from .report import Language, Speaker, compared

MARK = "<!-- supabase-access-review -->"
SECRETS = re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*|sb_(?:secret|publishable)_[\w-]+|(?:postgres(?:ql)?|https?)://\S+", re.IGNORECASE)
MOST = 20


def plain(text: object) -> str:
    """The texts of the report are HTML. A comment is Markdown, with no tags and nothing that could be taken for a link."""
    words = html.unescape(re.sub(r"<[^>]+>", "", str(text)))
    return SECRETS.sub("[removed]", words).replace("|", "\\|").replace("`", "'").replace("@", "@\u200b")


def line(say: Speaker, finding: Finding) -> str:
    people = ("؛ " if say.language == "ar" else "; ").join(f"{plain(who)}: {plain(actions)}" for who, actions in say.people(finding))
    if finding.cause and finding.cause.kind == "no_rls":
        rule = plain(say("comment.no_rls"))
    elif finding.cause and finding.cause.policies:
        rule = plain(say("comment.rule", policies=say.policies(finding.cause)))
    else:
        rule = ""
    parts = [f"**{plain(say.headline(finding))}**", people, rule]
    return "- " + " · ".join(part for part in parts if part)


def section(say: Speaker, title: str, lines: list[str]) -> str:
    shown = lines[:MOST] + ([f"- … {len(lines) - MOST}"] if len(lines) > MOST else [])
    return f"#### {plain(say(title))} ({len(lines)})\n\n" + ("\n".join(shown) if shown else plain(say("comment.nothing"))) + "\n"


def text(now: Result, before: Result | None, language: Language) -> str:
    say = Speaker(language, now.policy)
    verdict = plain(say.get(f"verdict.{now.verdict}.label"))
    out = [f"### {plain(say('comment.title', verdict=verdict))}", ""]
    if before is None:
        out += [plain(say("comment.no_base")), ""]
        opened, closed = now.findings, []
    else:
        changes = compared(now, before)
        out += [plain(say("comment.compared", date=say.date(before.started_at))), ""]
        opened, closed = changes["new"], changes["fixed"]
    tasks = list(dict.fromkeys((cell.kind, cell.thing, cell.action, cell.caller_kind, tuple((cell.role and [cell.role]) or [])) for cell in now.unclear))
    undecided = [
        "- " + plain(say("comment.tried", thing=say.thing((kind, thing)), action=say.action(action), who=say.who(who, list(roles)))) for kind, thing, action, who, roles in tasks
    ]
    out += [section(say, "comment.opened" if before else "comment.open_now", [line(say, one) for one in opened])]
    if before:
        out += [section(say, "comment.closed", [line(say, one) for one in closed])]
    out += [section(say, "comment.undecided", undecided)]
    out += [plain(say("comment.report"))]
    return "\n".join(out)


def written(now: Result, before: Result | None, languages: tuple[Language, ...]) -> str:
    """The first language in full, the other one folded away under it."""
    first, *others = languages
    body = [MARK, text(now, before, first)]
    for language in others:
        body += ["", f"<details><summary>{'العربية' if language == 'ar' else 'English'}</summary>", "", f'<div dir="{"rtl" if language == "ar" else "ltr"}">', ""]
        body += [text(now, before, language), "", "</div>", "</details>"]
    return "\n".join(body) + "\n"
