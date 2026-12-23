"""Members 4 in the browser: the admin page (add, replace key, remove) and Ask Claude's refusals."""

import json
import re
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from inkpad.members import COOKIE, add_member, registry
from tests.conftest import App, Client
from tests.e2e.conftest import AXE, log_in

FAKE = [sys.executable, str(Path(__file__).parent.parent / "fixtures" / "fake_agent.py")]
KEY_RE = re.compile(r"^[a-km-np-z2-9]{24}$")


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    return start(agent_command=FAKE)


def _logs_in(app: App, key: str) -> Client | None:
    reply = app.anon.post("/api/login", {"key": key})
    return (
        Client(app.port, reply.headers["set-cookie"].split(";")[0]) if reply.status == 200 else None
    )


@pytest.fixture
def member(browser: Browser, app: App) -> Iterator[tuple[Page, Client]]:
    """Ann, a member who is not the admin, logged in on her own device."""
    client = _logs_in(app, add_member(app.root, "Ann"))
    assert client
    assert client.cookie
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    context.add_cookies(
        [
            {
                "name": COOKIE,
                "value": client.cookie.partition("=")[2],
                "url": f"http://127.0.0.1:{app.port}",
                "httpOnly": True,
                "sameSite": "Strict",
            }
        ]
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield page, client
    context.close()
    assert errors == []


def _members_page(page: Page) -> None:
    page.goto("/")
    page.get_by_role("link", name="Members, logged in as Admin").click()
    expect(page.get_by_role("heading", name="Members")).to_be_visible()


def _shown_key(page: Page, title: str) -> str:
    dialog = page.get_by_role("dialog", name=title)
    expect(dialog).to_be_visible()
    key = dialog.locator(".key").inner_text().strip()
    assert KEY_RE.fullmatch(key), key
    dialog.get_by_role("button", name="Done").click()
    expect(dialog).to_have_count(0)
    return key


def test_the_admin_adds_a_member_replaces_the_key_and_removes_the_member(
    page: Page, app: App
) -> None:
    _members_page(page)
    admin_row = page.get_by_role("row", name=re.compile("^Admin"))
    expect(admin_row).to_be_visible()
    expect(admin_row.get_by_role("button", name="Remove Admin")).to_have_count(0)
    page.prompt_answer = "Ann"  # type: ignore[attr-defined]
    page.get_by_role("button", name="Add member").click()
    first = _shown_key(page, "Ann's key")
    row = page.get_by_role("row", name=re.compile("^Ann"))
    expect(row).to_be_visible()
    expect(row.get_by_role("cell")).to_contain_text(["never", "never", "0", "0", "0"])
    assert _logs_in(app, first)

    row.get_by_role("button", name="Replace key of Ann").click()
    second = _shown_key(page, "Ann's new key")
    assert second != first
    assert _logs_in(app, first) is None
    assert _logs_in(app, second)

    row.get_by_role("button", name="Remove Ann").click()
    expect(page.get_by_role("row", name=re.compile("^Ann"))).to_have_count(0)
    assert [m["name"] for m in registry(app.root)] == ["Admin"]
    assert _logs_in(app, second) is None


def test_the_admin_renames_a_member_who_keeps_their_key(page: Page, app: App) -> None:
    key = add_member(app.root, "Ann")
    asked: list[tuple[str, str]] = []
    page.on("dialog", lambda dialog: asked.append((dialog.type, dialog.default_value)))
    _members_page(page)
    expect(page.get_by_role("button", name="Rename Admin")).to_be_visible()  # his own row too
    page.prompt_answer = "  Ann   Marie "  # type: ignore[attr-defined]
    page.get_by_role("button", name="Rename Ann").click()
    expect(page.get_by_role("row", name=re.compile("^Ann Marie"))).to_be_visible()
    assert asked == [("prompt", "Ann")]  # prefilled with the current name
    assert [m["name"] for m in registry(app.root)] == ["Admin", "Ann Marie"]
    device = _logs_in(app, key)
    assert device
    assert device.get("/api/me").json["name"] == "Ann Marie"
    page.prompt_answer = "Sajjad"  # type: ignore[attr-defined]
    page.get_by_role("button", name="Rename Admin").click()
    expect(page.get_by_role("row", name=re.compile("^Sajjad \\(admin\\)"))).to_be_visible()
    page.get_by_role("link", name="Back to all sheets").click()
    expect(page.get_by_role("link", name="Members, logged in as Sajjad")).to_be_visible()


def test_the_members_page_shows_how_many_devices_each_member_is_logged_in_on(
    page: Page, app: App
) -> None:
    key = add_member(app.root, "Ann")
    assert _logs_in(app, key)
    assert _logs_in(app, key)
    _members_page(page)
    headers = page.get_by_role("columnheader").all_inner_texts()
    assert headers[headers.index("Last visit") + 1] == "Devices"
    row = page.get_by_role("row", name=re.compile("^Ann"))
    expect(row.get_by_role("cell").nth(1)).to_have_text(
        "2 (unknown \N{MULTIPLICATION SIGN}2)"
    )  # after Last visit


MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15"


@pytest.mark.parametrize(
    ("ua", "touch_points", "shown"),
    [
        (MAC, 5, "iPad"),  # an iPad's Safari calls itself a Mac
        (MAC, 0, "Mac"),
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1", 5, "iPhone"),
        ("Mozilla/5.0 (Linux; Android 10; K) Chrome/140.0.0.0 Mobile Safari/537.36", 5, "Android"),
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0.0.0", 10, "Windows"),
        ("Mozilla/5.0 (X11; Linux x86_64) Chrome/140.0.0.0", 0, "Linux"),
        ("Something else", 0, "Other"),
    ],
)
def test_the_members_page_shows_the_type_of_a_device(
    browser: Browser, app: App, ua: str, touch_points: int, shown: str
) -> None:
    context = browser.new_context(user_agent=ua, base_url=f"http://127.0.0.1:{app.port}")
    context.add_init_script(
        "Object.defineProperty(Navigator.prototype, 'maxTouchPoints',"
        f" {{ get: () => {touch_points} }})"
    )
    log_in(context, app)
    page = context.new_page()
    page.goto("/#/members")  # opened directly: its own type is already in the first table
    row = page.get_by_role("row", name=re.compile("^Admin"))
    expect(row.get_by_role("cell").nth(1)).to_have_text(re.compile(rf"\b{shown}\b"))
    context.close()


def test_replacing_the_admins_own_key_shows_it_before_logging_out(page: Page, app: App) -> None:
    _members_page(page)
    page.get_by_role("button", name="Replace key of Admin").click()
    key = _shown_key(page, "Your new key")
    expect(page.get_by_label("Member key")).to_be_visible()  # this device is logged out too
    assert _logs_in(app, app.key) is None
    assert _logs_in(app, key)


BAR_JS = """
els => els.map(e => [e.classList.contains('who') ? 'who' : e.tagName,
  Math.round(e.getBoundingClientRect().top), Math.round(e.getBoundingClientRect().height)])
"""


def test_the_admin_control_is_the_name_and_never_shifts_the_toolbar(
    page: Page, member: tuple[Page, Client]
) -> None:
    ann, _ = member
    bars = []
    for device in (page, ann):
        device.goto("/")
        expect(device.get_by_role("button", name="New sheet")).to_be_visible()
        bars.append(device.locator("#bar > *").evaluate_all(BAR_JS))
    assert bars[0] == bars[1]  # the admin's bar has no extra control and the same layout
    expect(page.locator("#bar").get_by_role("button")).to_have_count(4)  # with the notebook
    expect(page.locator("#bar .who")).to_have_text("Admin")
    expect(ann.locator("#bar .who")).to_have_text("Ann")
    expect(ann.get_by_role("link", name=re.compile("Members"))).to_have_count(0)


def test_a_member_has_no_admin_page(member: tuple[Page, Client]) -> None:
    ann, _ = member
    ann.goto("/#/members")
    expect(ann.get_by_role("button", name="New sheet")).to_be_visible()  # back on the list
    expect(ann.get_by_role("heading", name="Members")).to_have_count(0)
    expect(ann.get_by_role("button", name="Add member")).to_have_count(0)


def _ask_on_page(page: Page, sheet_id: str) -> None:
    page.goto(f"/#/sheet/{sheet_id}")
    page.wait_for_selector(".page[data-ink='loaded'] canvas")
    page.locator("#bar").get_by_role("button", name="Ask AI about this sheet").click()
    dialog = page.get_by_role("dialog", name="Request to Claude")
    dialog.get_by_role("button", name="Send").click()


def _wait_idle(app: App, member_id: str, sheet_id: str) -> None:
    assert app.live
    agent = app.live.spaces.agent(member_id)
    for _ in range(500):
        if agent.state(sheet_id) != "working":
            return
        time.sleep(0.02)
    pytest.fail("the run did not end")


def test_a_member_past_the_daily_limit_is_told_when_it_resets(
    member: tuple[Page, Client], app: App
) -> None:
    ann, client = member
    ann_id = next(m["id"] for m in registry(app.root) if m["name"] == "Ann")
    sheet = client.post("/api/sheets", {"name": "Test"}).json["id"]
    for _ in range(50):
        assert (
            client.post(f"/api/sheets/{sheet}/ask", {"kind": "check", "note": "quiet"}).status
            == 202
        )
        _wait_idle(app, ann_id, sheet)
    _ask_on_page(ann, sheet)
    note = ann.get_by_role("alert")
    expect(note).to_contain_text("You have used your 50 Ask Claude runs for today")
    expect(note).to_contain_text("midnight, Berlin time")
    expect(ann.locator("body")).not_to_have_attribute("data-agent", "working")


def test_ask_claude_says_claude_is_busy_when_10_runs_are_going_on(page: Page, app: App) -> None:
    gate = app.root / "gate"
    held = []
    for _ in range(10):
        sheet = app.new_sheet()["id"]
        reply = app.client.post(
            f"/api/sheets/{sheet}/ask", {"kind": "check", "note": f"wait:{gate}"}
        )
        assert reply.status == 202
        held.append(sheet)
    try:
        _ask_on_page(page, app.new_sheet()["id"])
        note = page.get_by_role("alert")
        expect(note).to_contain_text("Claude is busy")
        expect(note).to_contain_text("Try again in a minute")
    finally:
        gate.touch()
        for sheet in held:
            _wait_idle(app, app.data.name, sheet)


def test_axe_finds_no_serious_violations_on_the_members_page(page: Page, app: App) -> None:
    add_member(app.root, "Ann")
    _members_page(page)
    expect(page.get_by_role("row", name=re.compile("^Ann"))).to_be_visible()
    page.add_script_tag(path=str(AXE))
    result = page.evaluate("axe.run().then(r => r.violations)")
    bad = [v for v in result if v["impact"] in ("serious", "critical")]
    assert bad == [], json.dumps(bad, indent=1)[:2000]


def test_the_refusal_note_stays_through_an_idle_message_until_claude_works(
    page: Page, app: App
) -> None:
    sockets: list[Any] = []

    def through(ws: Any) -> None:
        server = ws.connect_to_server()
        server.on_message(ws.send)
        sockets.append(ws)

    page.route_web_socket(re.compile(r"/ws\?sheet="), through)
    gate = app.root / "gate"
    held = []
    for _ in range(10):
        sheet = app.new_sheet()["id"]
        reply = app.client.post(
            f"/api/sheets/{sheet}/ask", {"kind": "check", "note": f"wait:{gate}"}
        )
        assert reply.status == 202
        held.append(sheet)
    try:
        _ask_on_page(page, app.new_sheet()["id"])
        note = page.get_by_role("alert")
        expect(note).to_contain_text("Claude is busy")
        sockets[-1].send(json.dumps({"type": "agent", "state": "idle"}))  # as on every reconnect
        page.wait_for_timeout(300)
        expect(note).to_contain_text("Claude is busy")
        sockets[-1].send(json.dumps({"type": "agent", "state": "working"}))
        expect(note).to_be_hidden()
    finally:
        gate.touch()
        for sheet in held:
            _wait_idle(app, app.data.name, sheet)
