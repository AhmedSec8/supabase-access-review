"""The invoice desk on this computer: a Supabase in Docker and a small server for the page."""

from __future__ import annotations

import json
import shutil
import webbrowser
from collections.abc import Callable
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .project import ProjectError, local_keys, supabase

NOT_NEEDED = "studio,imgproxy,logflare,vector,realtime,postgres-meta,mailpit,supavisor"


def source() -> Path:
    """Inside the installed package, or beside it in the repository."""
    here = Path(__file__).resolve().parent
    return here / "invoice_desk" if (here / "invoice_desk").is_dir() else here.parent.parent / "demo"


class Page(SimpleHTTPRequestHandler):
    """The page. It gets the address and the public key of the project, and no other key."""

    # Some computers have other ideas about these, and a browser does not run a script that is called plain text.
    extensions_map = {"": "application/octet-stream", ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}  # noqa: RUF012

    def __init__(self, *arguments: object, settings: bytes, **more: object) -> None:
        self.settings = settings
        super().__init__(*arguments, **more)  # type: ignore[arg-type]

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        if path == "/settings.json":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(self.settings)))
            self.end_headers()
            self.wfile.write(self.settings)
            return
        if path == "/connect":  # where a person agrees to an assistant
            self.path = "/index.html"
        super().do_GET()

    def end_headers(self) -> None:
        project = json.loads(self.settings)["url"]
        own = "script-src 'self'; style-src 'self'; img-src 'self'; form-action 'self'"
        rules = f"default-src 'none'; {own}; connect-src 'self' {project}; frame-ancestors 'none'; base-uri 'none'"
        for name, value in (("Content-Security-Policy", rules), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), ("Cache-Control", "no-store")):
            self.send_header(name, value)
        super().end_headers()

    def log_message(self, *_: object) -> None:
        pass


def is_desk(folder: Path) -> bool:
    config = folder / "supabase" / "config.toml"
    return config.is_file() and 'project_id = "invoice-desk"' in config.read_text("utf-8")


def prepare(folder: Path) -> None:
    if not is_desk(folder):
        if folder.exists() and any(folder.iterdir()):
            raise ProjectError(f"{folder} is there already and is something else. Name a new folder with --folder")
        shutil.copytree(source(), folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".branches", ".temp", "__pycache__"))


def start(folder: Path, say: Callable[[str], None]) -> None:
    say("Starting Supabase. The first time it downloads about 2 GB, which takes some minutes")
    done = supabase(folder, "start", "-x", NOT_NEEDED, timeout=1800)
    if done.returncode != 0:
        lines = [line for line in (done.stderr + done.stdout).splitlines() if line.strip()]
        raise ProjectError("Supabase did not start. Is Docker running?\n" + "\n".join(lines[-6:]))


def server(folder: Path, port: int) -> ThreadingHTTPServer:
    keys = local_keys(folder)
    settings = json.dumps({"url": keys.url, "key": keys.publishable}).encode()
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), partial(Page, directory=str(folder / "web"), settings=settings))
    except OSError:
        raise ProjectError(f"Port {port} is in use. Name another one with --port. Connecting an assistant needs 3000") from None


def run(folder: Path, port: int, *, stop: bool, show: bool, say: Callable[[str], None]) -> int:
    if stop and not is_desk(folder):
        raise ProjectError(f"There is no invoice desk in {folder}. Name its folder with --folder")
    if stop:
        done = supabase(folder, "stop", "--no-backup")
        say("Stopped, and its data is gone. The page ends with Ctrl+C in its own window." if done.returncode == 0 else "Nothing was running there.")
        return 0
    prepare(folder)
    start(folder, say)
    page = server(folder, port)
    address = f"http://127.0.0.1:{port}"
    print(f"\nThe invoice desk: {address}")
    print("To review it, start the same program in another window, with this at the end:")
    print(f"  review --project {folder} --policy {folder / 'access.yaml'} --open")
    print(f"An assistant can be connected at: {local_keys(folder).url}/functions/v1/assistant")
    print(f"Ctrl+C ends the page. Supabase goes on until: demo --folder {folder} --stop", flush=True)
    if show:
        webbrowser.open(address)
    try:
        page.serve_forever()
    except KeyboardInterrupt:
        page.server_close()
    return 0
