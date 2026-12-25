"""The connection to a Supabase project: its API as anybody on the internet has it, and its database as the owner has it."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx
import psycopg
from psycopg import sql

PROTOCOL = "2026-07-28"
BACK = "http://127.0.0.1:3999/access-review"


class ProjectError(Exception):
    """The project cannot be used as it is. The message says why, for whoever started the review."""


@dataclass(frozen=True)
class Keys:
    url: str
    publishable: str
    secret: str
    database: str

    @property
    def local(self) -> bool:
        return is_local(self.url) and is_local(self.database)


def is_local(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def supabase(folder: Path, *arguments: str, timeout: float = 600) -> subprocess.CompletedProcess[str]:
    """The Supabase CLI, installed or through npx."""
    program = shutil.which("supabase")
    runner = shutil.which("npx")
    if program is None and runner is None:
        raise ProjectError("The Supabase CLI is needed for this. Install it, or Node.js for npx: https://supabase.com/docs/guides/local-development")
    command = [program] if program else [str(runner), "--yes", "supabase@3"]
    try:
        return subprocess.run([*command, *arguments], cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ProjectError(f"supabase {arguments[0]} did not finish within {timeout:.0f} seconds") from None


def local_keys(folder: Path) -> Keys:
    """The project that runs on this computer for a folder with a supabase/ directory."""
    if not (folder / "supabase").is_dir():
        raise ProjectError(f"{folder} has no supabase/ directory. Name the folder of your project with --project")
    done = supabase(folder, "status", "-o", "json", timeout=60)
    try:
        told = json.loads(done.stdout[done.stdout.index("{") :])
        return Keys(told["API_URL"], told["ANON_KEY"], told["SERVICE_ROLE_KEY"], told["DB_URL"])
    except (ValueError, KeyError):
        raise ProjectError(f"No Supabase is running for {folder}. Start it with: supabase start") from None


def keys_from_environment() -> Keys | None:
    names = ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SECRET_KEY", "SUPABASE_DB_URL")
    values = [os.environ.get(name, "").strip() for name in names]
    if not any(values):
        return None
    missing = [name for name, value in zip(names, values, strict=True) if not value]
    if missing:
        raise ProjectError(f"The environment has no {', '.join(missing)}")
    if urlsplit(values[0]).scheme != "https" and not is_local(values[0]):
        raise ProjectError("SUPABASE_URL has to start with https://, or the keys can be read on the way")
    return Keys(values[0].rstrip("/"), *values[1:])


def claims_of(token: str) -> dict[str, Any]:
    """What a token says. It is only read here. Whether it is genuine is for the project to check."""
    body = token.split(".")[1]
    claims: dict[str, Any] = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return claims


@contextmanager
def undisturbed(say: Callable[[str], None]) -> Iterator[None]:
    """While something is removed, Ctrl+C has to wait."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = {which: signal.signal(which, lambda *_: say("One moment, still removing what was added")) for which in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield
    finally:
        for which, handler in before.items():
            signal.signal(which, handler)


def why_not_connected(address: str, problem: psycopg.Error) -> str:
    """The driver repeats an address that it does not understand, with the password in it. So its words are only used if they are clean."""
    try:
        parts = urlsplit(address)
        password, host = unquote(parts.password or ""), parts.hostname
    except ValueError:
        password, host = "", None
    if host is None or address.count("@") > 1 or not address.startswith(("postgresql://", "postgres://")) or not isinstance(problem, psycopg.OperationalError):
        return "The address of the database is not valid. It looks like postgresql://user:password@host:5432/postgres, with special characters in the password written as %40"
    said = " ".join(str(problem).split())
    clean = password and password not in said and (parts.password or "") not in said and "://" not in said
    return f"The database at {host} does not answer" + (f": {said[:300]}" if clean else "")


def proof_key() -> tuple[str, str]:
    """A secret of the assistant, and what it shows of it when it asks (PKCE)."""
    proof = secrets.token_urlsafe(48)
    return proof, base64.urlsafe_b64encode(hashlib.sha256(proof.encode()).digest()).rstrip(b"=").decode()


@dataclass(frozen=True)
class Caller:
    """Somebody who asks: a person, an assistant for a person, or a stranger without a token."""

    id: str
    kind: str
    """role, colleague, other, newcomer, stranger, former, assistant, other_assistant, signed_out or disconnected"""
    role: str | None = None
    token: str | None = field(default=None, repr=False)
    person: str | None = None

    @property
    def claims(self) -> dict[str, Any]:
        return claims_of(self.token) if self.token else {"role": "anon"}


class Project:
    def __init__(self, keys: Keys) -> None:
        self.keys = keys
        self.http = httpx.Client(base_url=keys.url, timeout=30, trust_env=not keys.local, follow_redirects=False)
        try:
            self.db = self.connect()
        except ProjectError:
            self.http.close()
            raise

    def connect(self) -> psycopg.Connection[Any]:
        try:
            return psycopg.connect(self.keys.database, autocommit=True, connect_timeout=15, application_name="supabase-access-review")
        except psycopg.Error as problem:
            raise ProjectError(why_not_connected(self.keys.database, problem)) from None

    def close(self) -> None:
        self.http.close()
        self.db.close()

    # The API, as a caller ------------------------------------------------------------------------------------------

    def ask(self, caller: Caller, method: str, path: str, **more: Any) -> httpx.Response:
        headers = {"apikey": self.keys.publishable, **more.pop("headers", {})}
        if caller.token:
            headers["Authorization"] = f"Bearer {caller.token}"
        return self.http.request(method, path, headers=headers, **more)

    def as_owner(self, method: str, path: str, **more: Any) -> httpx.Response:
        """With the secret key. Only to prepare and to clean up, never for something that is judged."""
        key = self.keys.secret
        headers = {"apikey": key, **more.pop("headers", {})}
        if not key.startswith("sb_"):
            headers["Authorization"] = f"Bearer {key}"
        return self.http.request(method, path, headers=headers, **more)

    def add_person(self, email: str, password: str, marks: dict[str, str]) -> str:
        """[marks] are told to nobody but the project. They are how an account of a review is known, and not its address."""
        answer = self.as_owner("POST", "/auth/v1/admin/users", json={"email": email, "password": password, "email_confirm": True, "app_metadata": marks})
        if answer.status_code >= 300:
            raise ProjectError(f"No account could be added for the review: {told(answer)}")
        person: str = answer.json()["id"]
        return person

    def mark_person(self, person: Caller, marks: dict[str, str]) -> None:
        answer = self.as_owner("PUT", f"/auth/v1/admin/users/{person.person}", json={"app_metadata": marks})
        if answer.status_code >= 300:
            raise ProjectError(f"An account of the review could not be marked: {told(answer)}")

    def remove_person(self, person: str) -> bool:
        return self.as_owner("DELETE", f"/auth/v1/admin/users/{person}").status_code < 300

    def sign_in(self, email: str, password: str) -> str:
        answer = self.http.post("/auth/v1/token?grant_type=password", headers={"apikey": self.keys.publishable}, json={"email": email, "password": password})
        if answer.status_code >= 300:
            raise ProjectError(f"The review cannot sign in with a password: {told(answer)}. It needs sign-in by e-mail and password to be on")
        token: str = answer.json()["access_token"]
        return token

    # Assistants, through the project's own OAuth server ---------------------------------------------------------------

    def has_assistants(self) -> bool:
        return self.http.get("/auth/v1/.well-known/oauth-authorization-server", headers={"apikey": self.keys.publishable}).status_code == 200

    def add_assistant(self, name: str) -> str:
        answer = self.as_owner(
            "POST",
            "/auth/v1/admin/oauth/clients",
            json={"client_name": name, "redirect_uris": [BACK], "client_type": "public", "token_endpoint_auth_method": "none"},
        )
        if answer.status_code >= 300:
            raise ProjectError(f"No assistant could be registered: {told(answer)}")
        client: str = answer.json()["client_id"]
        return client

    def remove_assistant(self, client: str) -> bool:
        return self.as_owner("DELETE", f"/auth/v1/admin/oauth/clients/{client}").status_code < 300

    def connect_assistant(self, person: Caller, client: str) -> str:
        """The whole way that Claude or any other assistant goes: ask, let the person agree, exchange the code for a token."""
        proof, challenge = proof_key()
        asked = self.http.get("/auth/v1/oauth/authorize", headers={"apikey": self.keys.publishable}, params=self.asking(client, challenge))
        ticket = parse_qs(urlsplit(asked.headers.get("location", "")).query).get("authorization_id", [""])[0]
        if not ticket:
            raise ProjectError(f"The project does not start the sign-in of an assistant: {told(asked)}")
        page = f"/auth/v1/oauth/authorizations/{quote(ticket, safe='')}"
        opened = self.ask(person, "GET", page)
        back = opened.json().get("redirect_url") if opened.status_code < 300 else None
        if back is None:
            agreed = self.ask(person, "POST", f"{page}/consent", json={"action": "approve"})
            if agreed.status_code >= 300:
                raise ProjectError(f"Agreeing to an assistant failed: {told(agreed)}")
            back = agreed.json()["redirect_url"]
        return self.exchange(client, parse_qs(urlsplit(back).query).get("code", [""])[0], proof)

    def asking(self, client: str, challenge: str) -> dict[str, str]:
        """What an assistant sends when it asks a person to let it in."""
        return {
            "response_type": "code",
            "client_id": client,
            "redirect_uri": BACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": secrets.token_hex(8),
            "scope": "email",
        }

    def exchange(self, client: str, code: str, proof: str) -> str:
        given = self.http.post(
            "/auth/v1/oauth/token",
            headers={"apikey": self.keys.publishable},
            data={"grant_type": "authorization_code", "code": code, "redirect_uri": BACK, "client_id": client, "code_verifier": proof},
        )
        if given.status_code >= 300:
            raise ProjectError(f"The assistant got no token: {told(given)}")
        token: str = given.json()["access_token"]
        return token

    def disconnect_assistant(self, person: Caller, client: str) -> None:
        answer = self.ask(person, "DELETE", "/auth/v1/user/oauth/grants", params={"client_id": client})
        if answer.status_code >= 300:
            raise ProjectError(f"Disconnecting an assistant failed: {told(answer)}")

    def sign_out(self, person: Caller) -> None:
        answer = self.ask(person, "POST", "/auth/v1/logout?scope=local")
        if answer.status_code >= 300:
            raise ProjectError(f"Signing out failed: {told(answer)}")


def told(answer: httpx.Response) -> str:
    """What an answer says, short enough for one line."""
    try:
        body = answer.json()
        text = str(body.get("msg") or body.get("message") or body.get("error_description") or body.get("error") or "")
    except (ValueError, AttributeError):
        text = ""
    return f"HTTP {answer.status_code}" + (f", {' '.join(text.split())[:160]}" if text else "")


def name(table: str) -> sql.Composable:
    return sql.Identifier(*table.split(".", 1))


def warn(text: str) -> None:
    print(text, file=sys.stderr)
