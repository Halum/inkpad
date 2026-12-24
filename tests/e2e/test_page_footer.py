"""Each page and its footer read as one card, with a clear gap to the next page."""

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.conftest import App
from tests.e2e.conftest import Ink

BOXES_JS = """
[...document.querySelectorAll('.slot')].map((s) => {
  const rect = (e) => {
    const r = e.getBoundingClientRect();
    return { top: r.top, bottom: r.bottom, left: r.left, width: r.width };
  };
  const page = rect(s.querySelector('.page'));
  return { slot: rect(s), page, footer: rect(s.querySelector('.caption')) };
})
"""


def _two_pages(app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    sheet = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    ink.open_sheet(sheet)


def _refuse_confirms(page: Page) -> None:
    """Note each question of the page and answer Cancel; before the sheet opens."""
    page.add_init_script(
        "window.asked = []; window.confirm = (text) => { window.asked.push(text); return false; };"
    )


def _asked(page: Page) -> list[str]:
    asked: list[str] = page.evaluate("window.asked")
    return asked


def _says(button: Locator, text: str) -> None:
    expect(button).to_have_accessible_name(text)


def test_footer_is_joined_to_its_page_and_far_from_the_next(page: Page, app: App, ink: Ink) -> None:
    _two_pages(app, ink)
    first, second = page.evaluate(BOXES_JS)
    assert abs(first["footer"]["top"] - first["page"]["bottom"]) < 0.5, first
    assert abs(first["footer"]["width"] - first["page"]["width"]) < 0.5, first
    assert abs(first["footer"]["left"] - first["page"]["left"]) < 0.5, first
    assert first["slot"]["top"] <= first["page"]["top"] + 0.5
    assert first["slot"]["bottom"] >= first["footer"]["bottom"] - 0.5
    page_footer_gap = first["footer"]["top"] - first["page"]["bottom"]
    next_gap = second["page"]["top"] - first["footer"]["bottom"]
    assert next_gap >= 24, next_gap
    assert next_gap >= 3 * page_footer_gap, (next_gap, page_footer_gap)


def test_footer_buttons_say_which_page_they_act_on(page: Page, app: App, ink: Ink) -> None:
    _two_pages(app, ink)
    footers = page.locator(".caption")
    _says(footers.nth(0).locator("button").nth(0), "Add page below page 1")
    _says(footers.nth(0).locator("button").nth(1), "Delete page 1")
    _says(footers.nth(1).locator("button").nth(1), "Delete page 2")
    page.get_by_role("button", name="Add page below page 1").click()
    expect(footers).to_have_count(3)
    _says(footers.nth(2).locator("button").nth(1), "Delete page 3")


def test_the_page_label_is_on_the_left_and_the_buttons_on_the_right(
    page: Page, app: App, ink: Ink
) -> None:
    _two_pages(app, ink)
    footer = page.locator(".caption").first
    card = footer.bounding_box()
    ask = footer.get_by_role("button", name="Ask AI").bounding_box()
    label = footer.get_by_text("Page 1 of 2", exact=True).bounding_box()
    assert card
    assert ask
    assert label
    assert label["x"] - card["x"] < 20, (label, card)
    assert card["x"] + card["width"] - ask["x"] - ask["width"] < 20, (ask, card)


def test_narrow_footer_stays_inside_the_card(page: Page, app: App, ink: Ink) -> None:
    page.set_viewport_size({"width": 400, "height": 800})
    _two_pages(app, ink)
    footer = page.locator(".caption").nth(1)
    _says(footer.locator("button").nth(0), "Add page below page 2")
    _says(footer.locator("button").nth(1), "Delete page 2")
    fits = "[...document.querySelectorAll('.caption')].every((c) => c.scrollWidth <= c.clientWidth)"
    assert page.evaluate(fits)
    card = footer.bounding_box()
    ask = footer.get_by_role("button", name="Ask AI").bounding_box()
    assert card
    assert ask
    assert card["x"] + card["width"] - ask["x"] - ask["width"] < 20, (ask, card)


PEN_PRESS_JS = """
(b) => {
  const init = { bubbles: true, cancelable: true, pointerId: 7, pointerType: 'pen' };
  b.dispatchEvent(new PointerEvent('pointerdown', init));
  b.dispatchEvent(new PointerEvent('pointerup', init));
  b.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }));
}
"""


# A palm's click on a button may come with its pointerdown elsewhere, and after a pen press.
STRAY_CLICK_JS = """
(button, [pen, palm]) => {
  const down = (el, pointerType) =>
    el.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerType }));
  const at = { button, caption: button.closest('.caption'), page: document.querySelector('.page') };
  for (const [where, kind] of [pen, palm]) down(at[where], kind);
  button.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }));
}
"""


def _touch(page: Page, button: Locator) -> None:
    button.scroll_into_view_if_needed()
    box = button.bounding_box()
    assert box
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def test_locked_page_buttons_take_the_pen_and_never_a_touch(page: Page, app: App, ink: Ink) -> None:
    _refuse_confirms(page)
    _two_pages(app, ink)
    lock = page.get_by_role("button", name="Lock page buttons")
    expect(lock).to_have_attribute("aria-pressed", "false")
    buttons = page.locator(".caption button")
    dialog = page.get_by_role("dialog", name="Request to Claude")
    before = page.evaluate(BOXES_JS)

    def nothing_takes_a_touch() -> None:
        for i in range(buttons.count()):
            _touch(page, buttons.nth(i))
        page.wait_for_timeout(500)  # a click may follow its touch late
        expect(dialog).to_have_count(0)
        assert _asked(page) == []

    lock.click()
    expect(lock).to_have_attribute("aria-pressed", "true")
    for button in buttons.all():
        expect(button).to_have_css("background-color", "rgb(238, 241, 244)")  # they look disabled
    page.evaluate("window.scrollTo(0, 0)")
    assert page.evaluate(BOXES_JS) == before
    nothing_takes_a_touch()

    page.reload()  # saved on this device
    page.wait_for_selector(".caption")
    expect(lock).to_have_attribute("aria-pressed", "true")
    nothing_takes_a_touch()

    ask = page.get_by_role("button", name="Ask AI about page 1")
    ask.evaluate(PEN_PRESS_JS)
    expect(dialog).to_be_visible()
    expect(ask).to_be_enabled()  # disabled in the middle of its press, it can stay lit on an iPad
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    page.get_by_role("button", name="Add page below page 1").evaluate(PEN_PRESS_JS)
    page.get_by_role("button", name="Delete page 1").evaluate(PEN_PRESS_JS)
    add_and_delete = [
        "Add a blank page below page 1?",
        "Delete page 1? It moves to the trash folder.",
    ]
    assert _asked(page) == add_and_delete
    page.evaluate("window.asked = []")
    _touch(page, ask)  # the pen press before it does not let a palm in
    page.wait_for_timeout(500)
    expect(dialog).to_have_count(0)
    ask.press("Enter")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Cancel").click()

    lock.click()
    expect(lock).to_have_attribute("aria-pressed", "false")
    _touch(page, page.get_by_role("button", name="Delete page 1"))
    page.wait_for_timeout(500)
    assert _asked(page) == ["Delete page 1? It moves to the trash folder."]
    _touch(page, ask)
    expect(dialog).to_be_visible()


@pytest.mark.parametrize(
    "presses",
    [
        [["button", "pen"], ["caption", "touch"]],  # iOS moves a near tap's click to the button
        [["button", "touch"], ["page", "pen"]],  # the palm was first and lifts while the pen writes
        [["caption", "touch"], ["page", "pen"]],
    ],
)
def test_a_stray_palm_click_presses_nothing_while_locked(
    page: Page, app: App, ink: Ink, presses: list[list[str]]
) -> None:
    _refuse_confirms(page)
    _two_pages(app, ink)
    page.get_by_role("button", name="Lock page buttons").click()
    for button in page.locator(".caption").first.locator("button").all():
        button.evaluate(STRAY_CLICK_JS, presses)
    page.wait_for_timeout(300)
    assert _asked(page) == []
    expect(page.get_by_role("dialog", name="Request to Claude")).to_have_count(0)


def test_a_page_that_arrives_while_locked_is_locked_too(page: Page, app: App, ink: Ink) -> None:
    _refuse_confirms(page)
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    page.get_by_role("button", name="Lock page buttons").click()
    app.client.post(f"/api/sheets/{sheet['id']}/pages")
    expect(page.locator(".caption")).to_have_count(2)
    _touch(page, page.get_by_role("button", name="Delete page 2"))
    page.wait_for_timeout(500)
    assert _asked(page) == []
