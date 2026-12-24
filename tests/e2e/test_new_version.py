"""An open device says when the server serves a newer app.js or app.css (issue #221)."""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect

import tests.conftest
from tests.conftest import App
from tests.e2e.conftest import AXE, Ink
from tests.e2e.test_camera_panel import C1, LEAVE_TEXT, _pick, _png
from tests.e2e.test_camera_panel import _sheet as _camera_sheet
from tests.e2e.test_offline_queue import OP_KEYS_JS, STROKE_A, Socket, wait_pill
from tests.e2e.test_recorder_panel import R1, _open, _record, _sheet

BACK_IN_FRONT_JS = "document.dispatchEvent(new Event('visibilitychange'))"
# Where everything in the bar but the title sits, and the first page.
PLACES_JS = """
() => [...document.querySelectorAll('#bar button, #bar a, #status, #here, .page')]
  .filter((e) => !e.closest('#new-version'))
  .map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })
"""


@pytest.fixture
def web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of web/ the test may change while the server runs."""
    copy = tmp_path / "web"
    shutil.copytree(tests.conftest.WEB, copy)
    monkeypatch.setattr(tests.conftest, "WEB", copy)
    return copy


@pytest.fixture
def app(web: Path, start: Callable[..., App]) -> App:
    return start()


@pytest.fixture
def sock(page: Page) -> Socket:
    return Socket(page)


def release(web: Path, name: str = "app.js") -> None:
    """A newer file, as a sync puts it there: no server restart."""
    more = "\nwindow.newCode = true;\n" if name == "app.js" else "\n#bar { --new-style: 1; }\n"
    path = web / name
    path.write_text(path.read_text() + more)


def notice(page: Page) -> Locator:
    return page.locator("#new-version")


def check(page: Page) -> None:
    """The app comes back to the front; returns once the page has its answer."""
    with page.expect_response(lambda r: r.url.endswith("/")) as reply:
        page.evaluate(BACK_IN_FRONT_JS)
    reply.value.finished()
    page.wait_for_timeout(100)


def test_a_reopened_socket_shows_the_notice_and_reload_runs_the_new_code_with_queued_ink_saved(
    page: Page, app: App, ink: Ink, sock: Socket, web: Path
) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    wait_pill(ink, "Saved")
    sock.cut()
    release(web)
    sock.hold_acks = True
    sock.allow = True
    expect(notice(page).get_by_text("New version")).to_be_visible(timeout=12_000)
    sock.cut()
    ink.draw(STROKE_A)  # the Pencil still writes, and the stroke waits
    wait_pill(ink, "Offline (1 waiting)")
    assert page.evaluate("window.newCode") is None  # never by itself
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function("window.newCode === true")
    page.wait_for_selector(".page canvas")
    assert page.evaluate(OP_KEYS_JS) == 1
    sock.hold_acks = False
    sock.allow = True
    wait_pill(ink, "Saved")
    ink.wait_strokes(sheet, 1)
    check(page)
    expect(notice(page)).to_be_empty()


def test_no_notice_while_the_versions_are_equal(page: Page, app: App, ink: Ink) -> None:
    ink.open_sheet(app.new_sheet())
    check(page)
    expect(notice(page)).to_be_empty()


def test_a_half_synced_release_shows_again_only_when_the_rest_arrives(
    page: Page, app: App, web: Path
) -> None:
    page.goto("/")
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    release(web, "app.js")
    check(page)
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function("window.newCode === true")
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    check(page)
    expect(notice(page)).to_be_empty()  # app.css is still the old one, and it is what runs
    release(web, "app.css")
    check(page)
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function(
        "getComputedStyle(document.getElementById('bar')).getPropertyValue('--new-style') === '1'"
    )
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    check(page)
    expect(notice(page)).to_be_empty()


def test_closed_it_comes_back_at_the_next_check(page: Page, app: App, ink: Ink, web: Path) -> None:
    ink.open_sheet(app.new_sheet())
    release(web)
    check(page)
    notice(page).get_by_role("button", name="Close").click()
    expect(notice(page)).to_be_empty()
    check(page)
    expect(notice(page).get_by_text("New version")).to_be_visible()


@pytest.mark.parametrize("size", [(820, 1180), (1180, 820), (390, 844)])
def test_the_notice_moves_nothing_and_stays_off_the_page(
    page: Page, app: App, ink: Ink, web: Path, size: tuple[int, int]
) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    ink.open_sheet(app.new_sheet("A fairly long sheet name for the toolbar"))
    wait_pill(ink, "Saved")
    before = page.evaluate(PLACES_JS)
    release(web)
    check(page)
    expect(notice(page).get_by_text("New version")).to_be_visible()
    assert page.evaluate(PLACES_JS) == before
    box = notice(page).bounding_box()
    bar = page.locator("#bar").bounding_box()
    assert box
    assert bar
    assert box["y"] + box["height"] <= bar["y"] + bar["height"]  # in the bar, not over the page
    assert box["x"] >= 0
    assert box["x"] + box["width"] <= size[0]
    row = page.locator("#bar .row").first
    assert row.evaluate("(r) => r.scrollWidth <= r.clientWidth")
    for button in notice(page).get_by_role("button").all():
        target = button.bounding_box()
        assert target
        assert min(target["width"], target["height"]) >= 44


@pytest.mark.parametrize("font", ["system", "wide"])
@pytest.mark.parametrize("width", [500, 561, 600, 743, 744, 820])
def test_in_the_list_the_notebook_button_keeps_its_place(
    page: Page, app: App, web: Path, width: int, font: str
) -> None:
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto("/")
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    if font == "wide":  # DejaVu Sans, what a Linux browser without the page's fonts uses
        page.add_style_tag(content='body { font-family: "Ink Pad Text" !important; }')
        page.evaluate("async () => { await document.fonts.load('15px \"Ink Pad Text\"'); }")
        page.wait_for_timeout(100)
    title = page.locator("#bar h1")
    others = PLACES_JS.replace("#new-version", "#new-version, h1")
    before = page.evaluate(others)
    release(web)
    check(page)
    expect(notice(page).get_by_role("button", name="Reload")).to_be_visible()
    if width >= 600:  # narrower, the bar scrolls sideways
        assert page.evaluate(others) == before
    assert (title.bounding_box() or {"width": 0})["width"] >= 44  # still there to tap


def test_the_notice_is_announced_and_axe_finds_nothing(
    page: Page, app: App, ink: Ink, web: Path
) -> None:
    ink.open_sheet(app.new_sheet())
    expect(notice(page)).to_have_attribute("aria-live", "polite")  # there before it has words
    release(web)
    check(page)
    notice(page).get_by_role("button", name="Reload").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("window.newCode === true")
    page.wait_for_selector(".page canvas")
    release(web)
    check(page)
    page.add_script_tag(path=str(AXE))
    found = page.evaluate("axe.run(document.querySelector('#new-version')).then(r => r.violations)")
    assert found == []


def test_the_notice_follows_to_another_view(page: Page, app: App, ink: Ink, web: Path) -> None:
    ink.open_sheet(app.new_sheet())
    release(web)
    check(page)
    page.get_by_role("link", name="Sheets").click()
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    expect(notice(page).get_by_text("New version")).to_be_visible()


@pytest.mark.parametrize("answer", ["login", "unstamped", "error", "offline"])
def test_an_answer_that_names_no_version_stays_quiet(
    page: Page, app: App, ink: Ink, web: Path, answer: str
) -> None:
    """The login page, another server's index.html, a proxy's error page and no connection."""
    ink.open_sheet(app.new_sheet())
    release(web)
    release(web, "app.css")  # the login page names this one too

    def reply(route: Route) -> None:
        if answer == "offline":
            route.abort()
        elif answer == "login":
            route.fulfill(body=app.anon.get("/").body, content_type="text/html")
        elif answer == "error":
            route.fulfill(status=502, body=app.client.get("/").body, content_type="text/html")
        else:
            route.fulfill(body=(web / "index.html").read_text(), content_type="text/html")

    base = f"http://127.0.0.1:{app.port}/"
    page.route(base, reply)
    with page.expect_request(base):
        page.evaluate(BACK_IN_FRONT_JS)
    page.wait_for_timeout(300)
    expect(notice(page)).to_be_empty()
    page.unroute(base)


def test_reload_with_an_unsent_recording_asks_once(
    page: Page, app: App, ink: Ink, web: Path
) -> None:
    """The iPad shell shows no beforeunload question, so the page asks its own."""
    sheet = _sheet(app, [{"id": R1, "x": 100, "y": 200}])
    _open(page, ink, sheet)
    _record(page)
    release(web)
    check(page)
    page.evaluate(
        "() => { window.ask = window.confirm;"
        " window.confirm = () => { window.asked = true; return false; }; }"  # Cancel
    )
    assert page.evaluate("window.asked") is None
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function("window.asked === true")
    expect(page.locator(".recorder").get_by_role("button", name="Submit")).to_be_visible()
    page.evaluate("() => { window.confirm = window.ask; }")
    asked: list[str] = []
    page.on("dialog", lambda d: asked.append(d.type))  # the page fixture accepts it
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function("window.newCode === true")
    assert asked == ["confirm"]


def test_reload_asks_when_ink_is_only_in_memory(
    page: Page, app: App, ink: Ink, sock: Socket, web: Path
) -> None:
    """Storage full or refused: a reload would lose the stroke."""
    page.add_init_script(
        "const set = Storage.prototype.setItem;"
        "Storage.prototype.setItem = function (k, v) {"
        "  if (k.startsWith('inkpad:op:')) throw new Error('quota');"
        "  return set.call(this, k, v);"
        "};"
    )
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    wait_pill(ink, "Saved")
    release(web)
    check(page)
    sock.cut()
    ink.draw(STROKE_A)
    wait_pill(ink, "Not saved on this device")
    page.evaluate(
        "() => { window.asked = [];"
        " window.confirm = (t) => { window.asked.push(t); return false; }; }"  # Cancel
    )
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function("window.asked.length > 0")
    asked = page.evaluate("window.asked")
    assert asked == ["Some ink could not be stored on this device and will be lost. Reload anyway?"]
    sock.allow = True
    wait_pill(ink, "Saved")
    ink.wait_strokes(sheet, 1)


def test_a_second_tap_on_reload_starts_no_second_check(
    page: Page, app: App, ink: Ink, web: Path
) -> None:
    ink.open_sheet(app.new_sheet())
    release(web)
    check(page)
    held: list[Route] = []

    def hold(route: Route) -> None:
        held.append(route)

    base = f"http://127.0.0.1:{app.port}/"
    page.route(base, hold)
    reload = notice(page).get_by_role("button", name="Reload")
    reload.click()
    reload.click()
    ink.wait_for(lambda: len(held) > 0)
    page.wait_for_timeout(300)
    assert len(held) == 1
    held[0].abort()
    expect(page.locator("#notice")).to_have_text("No answer from the server. Try again later.")
    reload.click()  # and it can be tried again
    ink.wait_for(lambda: len(held) == 2)
    held[1].abort()


@pytest.mark.parametrize("answer", ["offline", "error"])
def test_reload_without_an_answer_leaves_everything_as_it_is(
    page: Page, app: App, ink: Ink, web: Path, answer: str
) -> None:
    """An installed web app has no way back from the browser's error page."""
    sheet = _camera_sheet(app, [{"id": C1, "x": 100, "y": 200}])
    ink.open_sheet(sheet)
    held: list[Route] = []

    def hold(route: Route) -> None:
        held.append(route)

    page.route("**/cameras/*/photos", hold)
    _pick(page, "a.png", _png(200, 100))
    ink.wait_for(lambda: len(held) == 1)
    release(web)
    check(page)
    asked: list[str] = []
    page.on("dialog", lambda d: asked.append(d.type))
    page.evaluate("window.samePage = true")

    def down(route: Route) -> None:
        if answer == "offline":
            route.abort()
        else:
            route.fulfill(status=502, body="Bad gateway")

    base = f"http://127.0.0.1:{app.port}/"
    page.route(base, down)
    notice(page).get_by_role("button", name="Reload").click()
    expect(page.locator("#notice")).to_have_text("No answer from the server. Try again later.")
    assert page.evaluate("window.samePage") is True
    assert asked == []
    unload = "window.dispatchEvent(new Event('beforeunload', { cancelable: true }))"
    assert page.evaluate(unload) is False  # the photo still has its leave warning
    page.unroute(base)
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function("window.newCode === true")
    assert asked == ["confirm"]


def test_reload_with_a_photo_on_its_way_asks_once(
    page: Page, app: App, ink: Ink, web: Path
) -> None:
    ink.open_sheet(_camera_sheet(app, [{"id": C1, "x": 100, "y": 200}]))
    held: list[Route] = []

    def hold(route: Route) -> None:
        held.append(route)

    page.route("**/cameras/*/photos", hold)
    _pick(page, "a.png", _png(200, 100))
    ink.wait_for(lambda: len(held) == 1)
    release(web)
    check(page)
    asked: list[tuple[str, str]] = []
    page.on("dialog", lambda d: asked.append((d.type, d.message)))  # the page fixture accepts it
    notice(page).get_by_role("button", name="Reload").click()
    page.wait_for_function("window.newCode === true")
    assert asked == [("confirm", LEAVE_TEXT)]


def test_the_login_page_has_no_notice(browser: Browser, app: App, web: Path) -> None:
    context = browser.new_context(base_url=f"http://127.0.0.1:{app.port}")
    page = context.new_page()
    page.goto("/")
    expect(page.get_by_label("Member key")).to_be_visible()
    release(web)
    release(web, "app.css")
    page.evaluate(BACK_IN_FRONT_JS)
    page.wait_for_timeout(300)
    expect(page.get_by_text("New version")).to_have_count(0)
    context.close()
