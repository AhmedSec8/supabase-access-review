"""The page of the invoice desk in a browser, from signing in to an assistant that is connected and disconnected again."""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterator
from pathlib import Path
from threading import Thread
from typing import Any

import httpx
import psycopg
import pytest

from supabase_access_review.demo import server
from supabase_access_review.policy import load
from supabase_access_review.project import BACK, PROTOCOL, Caller, Project, local_keys, proof_key

pytestmark = pytest.mark.supabase
sync_api = pytest.importorskip("playwright.sync_api")

DEMO = Path(__file__).parent.parent / "demo"
PAGE = "http://127.0.0.1:3000"


@pytest.fixture(scope="module")
def desk() -> Iterator[Project]:
    page = server(DEMO, 3000)
    Thread(target=page.serve_forever, daemon=True).start()
    project = Project(local_keys(DEMO))
    yield project
    project.close()
    page.shutdown()
    page.server_close()


@pytest.fixture
def tab(desk: Project, browser_path: str | None) -> Iterator[Any]:
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path)
        tab = browser.new_context(locale="en-GB", viewport={"width": 390, "height": 800}).new_page()
        tab.set_default_timeout(8000)
        problems: list[str] = []
        tab.on("pageerror", lambda problem: problems.append(str(problem)))
        tab.on("console", lambda message: problems.append(message.text) if "Content Security Policy" in message.text else None)
        tab.on("dialog", lambda dialog: dialog.accept())
        yield tab
        browser.close()
        assert not problems


def enter(tab: Any, who: str, at: str = "/") -> None:
    tab.goto(PAGE + at)
    tab.get_by_role("button", name=who).click()


def leave(tab: Any) -> None:
    tab.get_by_role("button", name="Sign out").click()
    tab.get_by_role("heading", name="Sign in").wait_for()


def open_part(tab: Any, name: str) -> None:
    tab.get_by_role("link", name=name).click()
    tab.locator("nav [aria-current]", has_text=name).wait_for()


def told(tab: Any, text: str) -> None:
    tab.get_by_role("status").get_by_text(text).wait_for()


def test_from_asking_to_deciding(tab: Any, desk: Project) -> None:
    mark = f"note {secrets.token_hex(4)}"
    enter(tab, "Sami, staff")
    row = tab.locator("main li", has_text="Invoice 1042")
    row.get_by_role("button", name="Change the note").click()
    row.get_by_label("Note").fill(mark)
    row.get_by_role("button", name="Save").click()
    told(tab, "Saved.")
    assert row.get_by_text(mark).is_visible()
    row.get_by_role("button", name="Ask for a refund").click()
    row.get_by_label("Amount").fill("1.50")
    row.get_by_label("Reason").fill(mark)
    row.get_by_role("button", name="Send").click()
    told(tab, "A manager decides")
    assert tab.get_by_role("button", name="Add an invoice").count() == 0
    assert tab.get_by_role("link", name="Activity").count() == 0
    open_part(tab, "Refunds")
    asked = tab.locator("main li", has_text=mark)
    assert asked.get_by_text("Waiting").is_visible()
    assert asked.get_by_role("button").count() == 0
    leave(tab)

    enter(tab, "Huda, manager")
    open_part(tab, "Refunds")
    asked = tab.locator("main li", has_text=mark)
    asked.get_by_role("button", name="Approve").click()
    told(tab, "Approved")
    asked.get_by_text("Approved").wait_for()
    open_part(tab, "Activity")
    assert "Huda · approved a refund on invoice 1042" in tab.locator("main li").first.inner_text()
    desk.db.execute("delete from public.refunds where reason = %s", [mark])
    desk.db.execute("update public.invoices set refunded_cents = 0, note = 'Reading lamps' where number = 1042")


def test_documents_and_the_team(tab: Any, tmp_path: Path) -> None:
    file = tmp_path / "price list.txt"
    file.write_text("A lamp costs 40")
    enter(tab, "Huda, manager")
    open_part(tab, "Documents")
    tab.locator("input[type=file]").set_input_files(file)
    told(tab, "Added.")
    row = tab.locator("main li", has_text="price list.txt")
    with tab.expect_download() as download:
        row.get_by_role("button", name="Open").click()
    assert Path(download.value.path()).read_text() == "A lamp costs 40"
    row.get_by_role("button", name="Remove").click()
    told(tab, "Removed.")
    assert row.count() == 0

    open_part(tab, "Team")
    me = tab.locator("main li", has_text="(you)")
    me.get_by_role("button", name="Make staff").click()
    told(tab, "at least one manager")
    sami = tab.locator("main li", has_text="Sami")
    sami.get_by_role("button", name="Make a manager").click()
    told(tab, "Saved.")
    sami.get_by_role("button", name="Make staff").click()
    sami.get_by_role("button", name="Make a manager").wait_for()


def test_text_from_people_stays_text(tab: Any, desk: Project) -> None:
    text = "<img src=x onerror=alert(1)><b>bold</b>"
    desk.db.execute("update public.invoices set note = %s where number = 1043", [text])
    try:
        enter(tab, "Huda, manager")
        tab.get_by_text(text).wait_for()
        assert tab.locator("main img, main b").count() == 0
    finally:
        desk.db.execute("update public.invoices set note = '' where number = 1043")


def test_language(tab: Any) -> None:
    enter(tab, "Yusuf, staff")
    tab.get_by_role("button", name="العربية").click()
    tab.get_by_role("link", name="الفواتير").wait_for()
    assert tab.evaluate("document.documentElement.dir") == "rtl"
    tab.get_by_label("الشركة").select_option(label="Palm Clinic")
    tab.get_by_text("Garden School").wait_for()
    assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("agree", [True, False])
def test_connecting_an_assistant(tab: Any, desk: Project, agree: bool) -> None:
    client = desk.add_assistant("Test assistant")
    proof, challenge = proof_key()
    try:
        tab.route(f"{BACK}*", lambda route: route.fulfill(body="back at the assistant"))
        tab.goto(str(httpx.URL(desk.keys.url + "/auth/v1/oauth/authorize", params=desk.asking(client, challenge))))
        tab.get_by_role("button", name="Sami, staff").click()
        tab.get_by_role("heading", name="Test assistant wants to work for you").wait_for()
        assert BACK in tab.locator("main").inner_text()
        tab.get_by_role("button", name="Agree" if agree else "Refuse").click()
        tab.wait_for_url(re.compile(re.escape(BACK)))
        given = httpx.URL(tab.url).params
        if not agree:
            assert given["error"] == "access_denied"
            assert "code" not in given
            return
        assistant = Caller("assistant", "assistant", "staff", desk.exchange(client, given["code"], proof), "")
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_companies", "arguments": {}}}
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL}
        assert "Cedar Interiors" in desk.ask(assistant, "GET", "/rest/v1/companies").text

        tab.goto(PAGE + "/#assistants")
        row = tab.locator("main li", has_text="Test assistant")
        row.get_by_role("button", name="Disconnect").click()
        told(tab, "no access any more")
        assert desk.ask(assistant, "GET", "/rest/v1/companies").json() == []
        assert "Cedar Interiors" not in desk.ask(assistant, "POST", "/functions/v1/assistant", json=ask, headers=headers).text
    finally:
        desk.remove_assistant(client)


def test_an_old_request_of_an_assistant(tab: Any) -> None:
    enter(tab, "Sami, staff", "/connect?authorization_id=not-there")
    tab.get_by_text("not valid any more").wait_for()


def test_the_page_gets_no_secret(desk: Project) -> None:
    given = httpx.get(PAGE + "/settings.json").json()
    assert given == {"url": desk.keys.url, "key": desk.keys.publishable}
    assert desk.keys.secret not in str(given)
    assert httpx.get(PAGE + "/../access.yaml").status_code == 404


def test_only_the_rules_decide(desk: Project) -> None:
    """The page hides buttons. What counts is that the policy of the demo is a real one, with the people of the page."""
    policy, _ = load(DEMO / "access.yaml")
    assert set(policy.roles) == {"manager", "staff"}
    with pytest.raises(psycopg.errors.CheckViolation):
        desk.db.execute("delete from public.members where role = 'manager'")
