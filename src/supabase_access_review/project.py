"""The connection to a Supabase project: its API as anybody on the internet has it, and its database as the owner has it."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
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
SESSION = "Take the one of the session pooler (port 5432): in the dashboard under Connect, Session pooler"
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


def supabase(folder: Path, *arguments: str, timeout: float = 600, version: str = "3") -> subprocess.CompletedProcess[str]:
    """The Supabase CLI: the one that the project itself brings along, an installed one, or through npx."""
    own = [shutil.which("supabase", path=str(above / "node_modules" / ".bin")) for above in (folder.resolve(), *folder.resolve().parents)]
    program = next((one for one in own if one), None) or shutil.which("supabase")
    runner = shutil.which("npx")
    if program is None and runner is None:
        raise ProjectError("The Supabase CLI is needed for this. Install it, or Node.js for npx: https://supabase.com/docs/guides/local-development")
    command = [program] if program and version == "3" else [str(runner or "npx"), "--yes", f"supabase@{version}"]
    try:
        return subprocess.run([*command, *arguments], cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ProjectError(f"supabase {arguments[0]} did not finish within {timeout:.0f} seconds") from None


def local_keys(folder: Path) -> Keys:
    """The project that runs on this computer for a folder with a supabase/ directory."""
    if not (folder / "supabase").is_dir():
        raise ProjectError(f"{folder} has no supabase/ directory. Name the folder of your project with --project")
    done = supabase(folder, "status", "-o", "json", timeout=120)
    if "no longer supported" in done.stdout + done.stderr and shutil.which("npx"):  # a config.toml from before version 3
        done = supabase(folder, "status", "-o", "json", timeout=120, version="2")
    try:
        told = json.loads(done.stdout[done.stdout.index("{") :])
        return Keys(told["API_URL"], told.get("ANON_KEY") or told["PUBLISHABLE_KEY"], told.get("SERVICE_ROLE_KEY") or told["SECRET_KEY"], told["DB_URL"])
    except (ValueError, KeyError):
        if not any((folder / "supabase" / name).is_file() for name in ("config.toml", "config.jsonc")):  # only migrations, as some apps keep them
            raise ProjectError(f"{folder / 'supabase'} has no config.toml, so Supabase cannot start it. Create one there with: supabase init") from None
        said = re.search(r'"message": ?"([^"]+)"', done.stdout + done.stderr)
        raise ProjectError(f"No Supabase is running for {folder}. Start it with: supabase start" + (f"\nThe Supabase CLI says: {said[1]}" if said else "")) from None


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


STOPS = [int(getattr(signal, one)) for one in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, one)]


@contextmanager
def undisturbed(say: Callable[[str], None]) -> Iterator[None]:
    """While something is removed, Ctrl+C has to wait."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = {which: signal.signal(which, lambda *_: say("One moment, still removing what was added")) for which in map(signal.Signals, STOPS)}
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
    direct = f". This address works over IPv6 only. {SESSION}" if re.fullmatch(r"db\.\w+\.supabase\.co", host) else ""
    return f"The database at {host} does not answer" + (f": {said[:300]}" if clean else "") + direct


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
    since: float = field(default_factory=time.monotonic, repr=False, compare=False)

    @property
    def claims(self) -> dict[str, Any]:
        if self.token:
            return claims_of(self.token)
        return {"role": "authenticated", "sub": self.person} if self.person else {"role": "anon"}

    @property
    def is_old(self) -> bool:
        """Its token has not much time left."""
        return self.token is not None and time.monotonic() - self.since > 0.7 * (self.claims["exp"] - self.claims["iat"])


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
        if ":6543/" in self.keys.database:
            raise ProjectError(f"SUPABASE_DB_URL is the address of the transaction pooler (port 6543), which gives a new connection every time. {SESSION}")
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

    def add_person(self, email: str, password: str, marks: dict[str, str], says: dict[str, Any]) -> str:
        """
        [marks] are told to nobody but the project. They are how an account of a review is known, and not its address. [says] is
        what the person tells at sign-up, such as a name, because many apps make a profile of it.
        """
        body = {"email": email, "password": password, "email_confirm": True, "app_metadata": marks, "user_metadata": says}
        answer = self.as_owner("POST", "/auth/v1/admin/users", json=body)
        if answer.status_code >= 300:
            wants = (
                ". The app does something of its own for a new account. Write what it wants to know under setup.account, or an address that it accepts under setup.email"
                if answer.status_code >= 500
                else ""
            )
            raise ProjectError(f"No account could be added for the review: {told(answer)}{wants}")
        person: str = answer.json()["id"]
        return person

    def remove_person(self, person: str) -> bool:
        return self._remove(f"/auth/v1/admin/users/{person}")

    def _remove(self, path: str) -> bool:
        """Once more if the service has a moment of trouble, such as after its database was started again. What is not there is removed."""
        for wait in (1, 3, 0):
            status = self.as_owner("DELETE", path).status_code
            if status < 500 or not wait:
                break
            time.sleep(wait)
        return status < 300 or status == 404

    def sign_in(self, email: str, password: str) -> str:
        """With the password, or with a link as in an e-mail where the app has no passwords or asks for a captcha first."""
        answer = self._calmly("/auth/v1/token?grant_type=password", {"email": email, "password": password})
        if answer.status_code >= 300:
            link = self.as_owner("POST", "/auth/v1/admin/generate_link", json={"type": "magiclink", "email": email})
            if link.status_code < 300:
                opened = self._calmly("/auth/v1/verify", {"type": "magiclink", "token_hash": link.json()["hashed_token"]})
                if opened.status_code < 300 and opened.json().get("access_token"):
                    return str(opened.json()["access_token"])
            raise ProjectError(f"The review cannot sign in as one of its people: {told(answer)}")
        return str(answer.json()["access_token"])

    def _calmly(self, path: str, body: dict[str, str]) -> httpx.Response:
        """A project lets nobody sign in too often, usually 30 times in five minutes. Then it helps to wait."""
        for wait in (2, 5, 15, 30, 60, 90, 120, 0):
            answer = self.http.post(path, headers={"apikey": self.keys.publishable}, json=body)
            if answer.status_code != 429 or not wait:
                break
            if wait == 15:
                warn("The project limits how often people may sign in. Waiting until it lets the review in, which can take five minutes")
            time.sleep(wait)
        return answer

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
        return self._remove(f"/auth/v1/admin/oauth/clients/{client}")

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
