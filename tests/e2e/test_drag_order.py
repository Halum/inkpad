"""Seam 4: drag a handle to file a sheet in a folder or to set the list order (agent ADR 0028)."""

from typing import Any

from playwright.sync_api import Page, expect

from tests.conftest import App, wait_past

AT = {"top": 0.1, "middle": 0.5, "bottom": 0.9}

# True once scrollY has held for 5 animation frames in a row (polled every frame).
STEADY_JS = """
() => {
  const y = window.scrollY;
  window.__steady = window.__lastY === y ? (window.__steady || 0) + 1 : 0;
  window.__lastY = y;
  return window.__steady >= 5;
}
"""


def make(app: App, name: str) -> dict[str, Any]:
    sheet = app.new_sheet(name)
    wait_past(sheet["updated"])  # distinct timestamps: unordered rows sort newest first
    return sheet


def make_folder(app: App, name: str) -> dict[str, Any]:
    folder: dict[str, Any] = app.client.post("/api/folders", {"name": name}).json
    wait_past(folder["created"])
    return folder


def row(page: Page, name: str) -> Any:
    return page.locator("li.sheet").filter(has=page.get_by_text(name, exact=True))


def grip(page: Page, name: str) -> Any:
    return page.get_by_role("button", name=f"Move {name}", exact=True)


def names(page: Page) -> Any:
    return page.locator("li.sheet .name")


def center(box: dict[str, float]) -> tuple[float, float]:
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def lift(page: Page, name: str) -> None:
    """Mouse down on a row's handle and move a little, so the drag has started."""
    box = grip(page, name).bounding_box()
    assert box
    x, y = center(box)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 4, y + 12, steps=3)


def hover(page: Page, name: str, at: str = "middle") -> None:
    box = row(page, name).bounding_box()
    assert box
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] * AT[at], steps=8)


def drag(page: Page, src: str, dst: str, at: str = "middle") -> None:
    lift(page, src)
    hover(page, dst, at)
    page.mouse.up()


def ids_of(app: App, *items: dict[str, Any]) -> list[str]:
    return [i["id"] for i in items]


def test_handle_is_a_44px_labelled_control_that_keeps_native_scroll_elsewhere(
    page: Page, app: App
) -> None:
    make(app, "Alpha")
    make_folder(app, "Fold")
    page.goto("/")
    for name in ("Alpha", "Fold"):
        handle = grip(page, name)
        expect(handle).to_be_visible()
        box = handle.bounding_box()
        assert box
        assert box["width"] >= 44
        assert box["height"] >= 44
        assert handle.evaluate("e => getComputedStyle(e).touchAction") == "none"
    assert row(page, "Alpha").evaluate("e => getComputedStyle(e).touchAction") != "none"


def test_reorder_two_sheets_and_reload_keeps_it(page: Page, app: App) -> None:
    make(app, "Alpha")
    make(app, "Beta")
    page.goto("/")
    expect(names(page)).to_have_text(["Beta", "Alpha"])  # nothing saved: newest first
    drag(page, "Beta", "Alpha", "bottom")
    expect(names(page)).to_have_text(["Alpha", "Beta"])
    page.reload()
    expect(names(page)).to_have_text(["Alpha", "Beta"])
    sheets = {s["name"]: s["id"] for s in app.client.get("/api/sheets").json["sheets"]}
    assert app.client.get("/api/sheets").json["order"]["main"] == [sheets["Alpha"], sheets["Beta"]]


def test_a_folder_goes_below_a_sheet_and_the_list_mixes(page: Page, app: App) -> None:
    make(app, "Alpha")
    make(app, "Beta")
    make_folder(app, "Fold")
    page.goto("/")
    expect(names(page)).to_have_text(["Fold", "Beta", "Alpha"])
    drag(page, "Fold", "Beta", "bottom")
    expect(names(page)).to_have_text(["Beta", "Fold", "Alpha"])
    page.reload()
    expect(names(page)).to_have_text(["Beta", "Fold", "Alpha"])
    expect(page.locator("li.sheet").nth(1)).to_have_class("sheet folder")


def test_drop_on_a_folders_middle_files_the_sheet_at_the_top(page: Page, app: App) -> None:
    folder = make_folder(app, "Fold")
    old = make(app, "Old")
    app.client.put(f"/api/sheets/{old['id']}/folder", {"folder": folder["id"]})
    make(app, "Alpha")
    page.goto("/")
    lift(page, "Alpha")
    hover(page, "Fold", "middle")
    expect(row(page, "Fold")).to_have_class("sheet folder drop-into")
    page.mouse.up()
    expect(row(page, "Alpha")).to_have_count(0)
    rows = {s["name"]: s for s in app.client.get("/api/sheets").json["sheets"]}
    assert rows["Alpha"]["folder"] == folder["id"]
    page.goto("/#/folder/" + folder["id"])
    expect(names(page)).to_have_text(["Alpha", "Old"])


def test_a_sheet_over_a_folders_edge_gets_an_insertion_line_not_a_highlight(
    page: Page, app: App
) -> None:
    make_folder(app, "Fold")
    make(app, "Alpha")
    page.goto("/")
    lift(page, "Alpha")
    hover(page, "Fold", "top")
    expect(row(page, "Fold")).to_have_class("sheet folder drop-before")
    hover(page, "Fold", "bottom")
    expect(row(page, "Fold")).to_have_class("sheet folder drop-after")
    page.mouse.up()
    assert [s["folder"] for s in app.client.get("/api/sheets").json["sheets"]] == [None]


def test_reorder_inside_a_folder(page: Page, app: App) -> None:
    folder = make_folder(app, "Fold")
    for name in ("One", "Two", "Three"):
        sheet = make(app, name)
        app.client.put(f"/api/sheets/{sheet['id']}/folder", {"folder": folder["id"]})
    page.goto("/#/folder/" + folder["id"])
    expect(names(page)).to_have_text(["Three", "Two", "One"])
    drag(page, "Three", "One", "bottom")
    expect(names(page)).to_have_text(["Two", "One", "Three"])
    page.reload()
    expect(names(page)).to_have_text(["Two", "One", "Three"])
    assert len(app.client.get("/api/sheets").json["order"]["folders"][folder["id"]]) == 3


def test_a_new_sheet_appears_above_the_ordered_ones(page: Page, app: App) -> None:
    make(app, "Alpha")
    make(app, "Beta")
    page.goto("/")
    drag(page, "Beta", "Alpha", "bottom")
    expect(names(page)).to_have_text(["Alpha", "Beta"])
    make(app, "Fresh")
    page.reload()
    expect(names(page)).to_have_text(["Fresh", "Alpha", "Beta"])


def test_escape_cancels_and_nothing_changes(page: Page, app: App) -> None:
    make(app, "Alpha")
    make(app, "Beta")
    page.goto("/")
    lift(page, "Beta")
    hover(page, "Alpha", "bottom")
    expect(page.locator(".drop-after")).to_have_count(1)
    page.keyboard.press("Escape")
    expect(page.locator(".drop-after, .dragging, .drag-ghost")).to_have_count(0)
    page.mouse.up()
    expect(names(page)).to_have_text(["Beta", "Alpha"])
    assert not (app.data / "order.json").exists()


def test_a_drag_that_starts_off_the_handle_moves_nothing(page: Page, app: App) -> None:
    make(app, "Alpha")
    make(app, "Beta")
    page.goto("/")
    box = row(page, "Beta").locator(".meta").bounding_box()
    assert box
    page.mouse.move(*center(box))
    page.mouse.down()
    hover(page, "Alpha", "bottom")
    expect(page.locator(".drop-after, .dragging, .drag-ghost")).to_have_count(0)
    page.mouse.up()
    expect(names(page)).to_have_text(["Beta", "Alpha"])
    assert not (app.data / "order.json").exists()


def test_releasing_outside_the_list_changes_nothing(page: Page, app: App) -> None:
    make(app, "Alpha")
    make(app, "Beta")
    page.goto("/")
    lift(page, "Beta")
    page.mouse.move(5, 700, steps=5)  # left of the list column, below its rows
    page.mouse.up()
    expect(page.locator(".drop-after, .drop-before, .dragging, .drag-ghost")).to_have_count(0)
    expect(names(page)).to_have_text(["Beta", "Alpha"])
    assert not (app.data / "order.json").exists()


def test_a_folder_cannot_go_into_a_folder(page: Page, app: App) -> None:
    make_folder(app, "One")
    make_folder(app, "Two")
    page.goto("/")
    lift(page, "Two")
    hover(page, "One", "middle")
    expect(page.locator(".drop-into")).to_have_count(0)
    expect(page.locator(".drop-before, .drop-after")).to_have_count(1)
    page.mouse.up()
    expect(page.locator("li.folder")).to_have_count(2)
    expect(page.locator("li.sheet:not(.folder)")).to_have_count(0)


def test_auto_scroll_reaches_a_row_above_the_fold(page: Page, app: App) -> None:
    for n in range(12):
        make(app, f"Sheet {n:02d}")
    page.set_viewport_size({"width": 820, "height": 420})
    page.goto("/")
    top = page.evaluate("window.scrollY")
    lift(page, "Sheet 11")
    page.mouse.move(410, 410, steps=5)  # the viewport's bottom edge
    page.wait_for_function(
        "window.scrollY + innerHeight >= document.documentElement.scrollHeight - 2", timeout=8000
    )  # held at the edge until the last row is on screen
    assert page.evaluate("window.scrollY") > top
    page.mouse.move(410, 210, steps=3)  # away from the edge: the page stops scrolling
    page.wait_for_function(STEADY_JS, polling="raf", timeout=3000)
    hover(page, "Sheet 00", "bottom")
    page.mouse.up()
    expect(names(page).last).to_have_text("Sheet 11")
    page.reload()
    expect(names(page).last).to_have_text("Sheet 11")


def test_a_touch_drag_on_the_handle_reorders(page: Page, app: App) -> None:
    if page.context.browser.browser_type.name != "chromium":  # type: ignore[union-attr]
        return  # WebKit cannot synthesise touch input
    make(app, "Alpha")
    make(app, "Beta")
    page.goto("/")
    cdp = page.context.new_cdp_session(page)
    start = center(grip(page, "Beta").bounding_box())
    box = row(page, "Alpha").bounding_box()
    assert box
    end = (start[0], box["y"] + box["height"] * 0.9)

    def touch(kind: str, x: float, y: float) -> None:
        points = [] if kind == "touchEnd" else [{"x": x, "y": y, "id": 1}]
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", *start)
    for step in range(1, 9):
        touch("touchMove", start[0], start[1] + (end[1] - start[1]) * step / 8)
    touch("touchEnd", *end)
    expect(names(page)).to_have_text(["Alpha", "Beta"])
