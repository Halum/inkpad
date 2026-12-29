"""Sheet states in the list (#251): the circle, the small text and the folder counts."""

import re
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from tests.conftest import App
from tests.e2e.conftest import AXE, Ink
from tests.e2e.test_drag_order import hover, lift, make, names
from tests.e2e.test_nested_folders import make_folder
from tests.integration.test_sheet_states import two_pages, write

LINE = [[200, 300], [400, 320], [600, 300]]


def li(page: Page, item: dict[str, Any]) -> Locator:
    return page.locator(f"li[data-id='{item['id']}']")


def circle(page: Page, item: dict[str, Any]) -> Locator:
    return li(page, item).locator("button.state")


def expect_row(page: Page, item: dict[str, Any], label: str, text: str) -> None:
    expect(circle(page, item)).to_have_accessible_name(f"{item['name']}: {label}")
    expect(li(page, item).locator(".meta")).to_have_text(re.compile(f"^{text}, changed "))


def back(page: Page) -> None:
    page.locator("#bar a.back").click()


def file_in(app: App, sheet: dict[str, Any], folder: dict[str, Any]) -> None:
    path = f"/api/sheets/{sheet['id']}/folder"
    assert app.client.put(path, {"folder": folder["id"]}).status == 200


def mark_done(app: App, sheet: dict[str, Any]) -> None:
    assert app.client.put(f"/api/sheets/{sheet['id']}/done", {"done": True}).status == 200


def test_writing_on_a_sheet_shows_in_its_row_on_the_way_back(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = two_pages(app)
    page.goto("/")
    expect_row(page, sheet, "not started, mark as done", "Not started, 2 pages")
    ink.open_sheet(sheet)
    ink.draw(LINE)
    back(page)  # at once: the stroke may still be on its way to the server
    expect_row(page, sheet, "in progress, mark as done", "Worked on 1 of 2 pages")


# The sheet's own socket never sends an op, so the stroke is still queued when the list loads; the
# socket that sends the queue afterwards waits until the test sets window.release.
HOLD_OPS_JS = """
() => {
  const send = WebSocket.prototype.send;
  WebSocket.prototype.send = function (data) {
    if (location.hash.startsWith('#/sheet/')) return;
    const wait = () => (window.release ? send.call(this, data) : setTimeout(wait, 20));
    wait();
  };
}
"""


def leave_with_queued_ink(page: Page, ink: Ink, sheet: dict[str, Any]) -> None:
    ink.open_sheet(sheet)
    page.evaluate(HOLD_OPS_JS)
    ink.draw(LINE)
    back(page)
    expect_row(page, sheet, "not started, mark as done", "Not started, 1 page")


def test_an_answer_that_reaches_the_server_after_the_list_still_shows(
    page: Page, app: App, ink: Ink
) -> None:
    folder = make_folder(app, "A1")
    sheet, inside = app.new_sheet(), app.new_sheet("Inside")
    file_in(app, inside, folder)
    leave_with_queued_ink(page, ink, sheet)
    write(app, inside)
    page.get_by_role("button", name="Rename Test").focus()
    page.evaluate("window.release = true")
    expect_row(page, sheet, "in progress, mark as done", "Worked on 1 of 1 page")
    expect(li(page, folder).locator(".standing")).to_have_text("1 in progress")
    expect(page.get_by_role("button", name="Rename Test")).to_be_focused()


def test_late_ink_keeps_the_focus_on_the_circle(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    leave_with_queued_ink(page, ink, sheet)
    circle(page, sheet).focus()
    page.evaluate("window.release = true")
    expect_row(page, sheet, "in progress, mark as done", "Worked on 1 of 1 page")
    expect(circle(page, sheet)).to_be_focused()


def test_late_ink_leaves_a_drag_alone_that_began_meanwhile(page: Page, app: App, ink: Ink) -> None:
    sheet = make(app, "Alpha")
    make(app, "Beta")
    leave_with_queued_ink(page, ink, sheet)
    held: list[Route] = []

    def hold(route: Route) -> None:
        held.append(route)
        if len(held) > 1:  # only the first one waits
            route.continue_()

    page.route("**/api/sheets*", hold)
    page.evaluate("window.release = true")
    ink.wait_for(lambda: len(held) == 1)  # the list is being read again
    lift(page, "Beta")
    hover(page, "Alpha", "bottom")
    held[0].continue_()
    expect_row(page, sheet, "in progress, mark as done", "Worked on 1 of 1 page")
    page.mouse.up()
    expect(names(page)).to_have_text(["Alpha", "Beta"])
    order = app.client.get("/api/sheets").json["order"]["main"]
    assert order[0] == sheet["id"]


def test_a_server_that_does_not_know_states_yet_gets_plain_rows(page: Page, app: App) -> None:
    sheet = app.new_sheet()

    def older(route: Route) -> None:
        reply = route.fetch()
        body = reply.json()
        for row in body["sheets"]:
            del row["state"], row["answeredPages"]
        route.fulfill(response=reply, json=body)

    page.route("**/api/sheets", older)
    page.goto("/")
    expect(li(page, sheet).locator(".meta")).to_have_text(re.compile("^1 page, changed "))
    expect(circle(page, sheet)).to_have_count(0)


def test_the_circle_marks_done_and_takes_it_away_and_writing_does_too(
    page: Page, app: App, ink: Ink
) -> None:
    sheet = app.new_sheet()
    page.goto("/")
    circle(page, sheet).click()
    expect_row(page, sheet, "done, mark as not done", "Done, 1 page")
    expect(page).to_have_url(re.compile("/$"))  # the sheet did not open
    circle(page, sheet).click()
    expect_row(page, sheet, "not started, mark as done", "Not started, 1 page")
    circle(page, sheet).click()
    expect_row(page, sheet, "done, mark as not done", "Done, 1 page")
    ink.open_sheet(sheet)
    ink.draw(LINE)
    back(page)
    expect_row(page, sheet, "in progress, mark as done", "Worked on 1 of 1 page")


def test_a_folder_row_counts_every_sheet_below_it(page: Page, app: App) -> None:
    top = make_folder(app, "A1")
    unit = make_folder(app, "Unit 1", top["id"])
    deep = make_folder(app, "Übungen", unit["id"])
    empty = make_folder(app, "Empty")
    sheets = [app.new_sheet(f"S{n}") for n in range(5)]
    for sheet, folder in zip(sheets, [top, unit, unit, deep, deep], strict=True):
        file_in(app, sheet, folder)
    write(app, sheets[1])
    write(app, sheets[3])
    mark_done(app, sheets[4])
    app.new_sheet("Outside")
    page.goto("/")
    expect(li(page, top).locator(".standing")).to_have_text("1 done, 2 in progress, 2 fresh")
    expect(li(page, top).locator(".meta")).to_have_text("1 folder, 1 sheet")
    expect(li(page, empty).locator(".standing")).to_have_count(0)
    page.goto("/#/folder/" + unit["id"])
    expect(li(page, deep).locator(".standing")).to_have_text("1 done, 1 in progress")
    circle(page, sheets[2]).click()
    expect_row(page, sheets[2], "done, mark as not done", "Done, 1 page")
    page.goto("/#/folder/" + top["id"])
    expect(li(page, unit).locator(".standing")).to_have_text("2 done, 2 in progress")


def test_the_circle_works_by_keyboard_and_keeps_the_focus(page: Page, app: App) -> None:
    sheet = app.new_sheet()
    app.new_sheet("Other")
    page.goto("/")
    circle(page, sheet).focus()
    page.keyboard.press("Enter")
    expect_row(page, sheet, "done, mark as not done", "Done, 1 page")
    expect(circle(page, sheet)).to_be_focused()
    page.keyboard.press("Space")
    expect_row(page, sheet, "not started, mark as done", "Not started, 1 page")
    expect(circle(page, sheet)).to_be_focused()


@pytest.mark.parametrize("width", [390, 820])
def test_the_circle_is_a_full_touch_target_and_the_list_is_accessible(
    page: Page, app: App, width: int
) -> None:
    fresh, started, finished = two_pages(app), two_pages(app), app.new_sheet("Hören")
    write(app, started)
    mark_done(app, finished)
    page.set_viewport_size({"width": width, "height": 1000})
    page.goto("/")
    shapes = set()
    for sheet in (fresh, started, finished):
        box = circle(page, sheet).bounding_box()
        name = li(page, sheet).get_by_role("link").bounding_box()
        assert box
        assert name
        assert min(box["width"], box["height"]) >= 44
        assert box["x"] + box["width"] <= name["x"]  # beside the name, never over it
        assert abs(box["y"] + box["height"] / 2 - name["y"] - name["height"] / 2) < 12
        shapes.add(circle(page, sheet).locator("svg").inner_html())
    assert len(shapes) == 3  # told apart by shape, not by colour alone
    page.add_script_tag(path=str(AXE))
    found = page.evaluate("async () => (await axe.run('#screen')).violations.map((v) => v.id)")
    assert found == []
