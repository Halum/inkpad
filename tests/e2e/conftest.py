"""E2E fixtures: the real server driven by Playwright on WebKit and Chromium."""

import base64
import json
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

from inkpad.members import COOKIE
from tests.conftest import App

ROOT = Path(__file__).resolve().parents[2]
AXE = ROOT / "node_modules" / "axe-core" / "axe.min.js"

DRAW_JS = """
([pts, kind, nth]) => {
  const pages = [...document.querySelectorAll('.page')];
  const el = pages[nth].querySelector('canvas');
  if (!el) throw new Error('no live canvas on page ' + nth);
  const rect = el.getBoundingClientRect();
  const make = (type, [x, y], buttons) =>
    new PointerEvent(type, {
      pointerId: 7, pointerType: kind, isPrimary: true, pressure: 0.6, buttons, button: 0,
      clientX: rect.left + (x * rect.width) / 1240, clientY: rect.top + (y * rect.height) / 1754,
      bubbles: true, cancelable: true,
    });
  el.dispatchEvent(make('pointerdown', pts[0], 1));
  for (const p of pts.slice(1)) el.dispatchEvent(make('pointermove', p, 1));
  el.dispatchEvent(make('pointerup', pts[pts.length - 1], 0));
}
"""

# The suite never sounds on the machine running it: every context mutes a media element before it
# plays, whatever file a test gives it (the audio fixture is silent too).
MUTE_JS = """
(() => {
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    this.muted = true;
    return play.call(this);
  };
})();
"""

PIXELS_JS = """
async ([b64, kind]) => {
  const img = new Image();
  img.src = 'data:image/png;base64,' + b64;
  await img.decode();
  const c = document.createElement('canvas');
  c.width = img.width; c.height = img.height;
  const ctx = c.getContext('2d');
  ctx.drawImage(img, 0, 0);
  return count(ctx.getImageData(0, 0, c.width, c.height).data, kind);
  function count(d, k) {
    let n = 0;
    for (let i = 0; i < d.length; i += 4) {
      const [r, g, b, a] = [d[i], d[i + 1], d[i + 2], d[i + 3]];
      const hit = k === 'red' ? r > 230 && g < 80 && a > 100
        : k === 'nonwhite' ? a > 200 && (r < 235 || g < 235 || b < 235)
        : r < 60 && g < 60 && b < 60 && a > 200;
      if (hit) n++;
    }
    return n;
  }
}
"""

# Canvas probes count in page units (1240 x 1754), whatever backing store the canvas has.
CANVAS_RED_JS = """
() => Math.round([...document.querySelectorAll('.page canvas')].reduce((n, c) => {
  if (!c.width) return n;
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let m = 0;
  for (let i = 0; i < d.length; i += 4) if (d[i] > 230 && d[i + 1] < 80 && d[i + 3] > 100) m++;
  return n + m * (1240 / c.width) ** 2;
}, 0))
"""

CANVAS_INK_JS = """
() => Math.round([...document.querySelectorAll('.page canvas')].reduce((n, c) => {
  if (!c.width) return n;
  const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let m = 0;
  for (let i = 3; i < d.length; i += 4) if (d[i] > 0) m++;
  return n + m * (1240 / c.width) ** 2;
}, 0))
"""


def log_in(context: BrowserContext, app: App) -> None:
    """Give a browser context the admin's session cookie, as a logged-in device has."""
    context.add_cookies(
        [
            {
                "name": COOKIE,
                "value": app.token,
                "url": f"http://127.0.0.1:{app.port}",
                "httpOnly": True,
                "sameSite": "Strict",
            }
        ]
    )


@pytest.fixture(scope="session")
def playwright_session() -> Iterator[Playwright]:
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session", params=["webkit", "chromium"])
def browser(request: pytest.FixtureRequest, playwright_session: Playwright) -> Iterator[Browser]:
    browser = getattr(playwright_session, request.param).launch()
    new_context = browser.new_context

    def muted_context(**kwargs: Any) -> BrowserContext:
        context: BrowserContext = new_context(**kwargs)
        context.add_init_script(MUTE_JS)
        return context

    setattr(browser, "new_context", muted_context)  # noqa: B010 - every test file's contexts
    yield browser
    browser.close()


@pytest.fixture
def page(browser: Browser, app: App) -> Iterator[Page]:
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    log_in(context, app)
    page = context.new_page()
    page.on("dialog", lambda dialog: dialog.accept(getattr(page, "prompt_answer", None)))
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield page
    context.close()
    assert errors == []


class Ink:
    """Test helpers bound to one page and one app."""

    def __init__(self, page: Page, app: App) -> None:
        self.page = page
        self.app = app

    def open_sheet(self, sheet: dict[str, Any]) -> None:
        self.page.goto(f"/#/sheet/{sheet['id']}")
        self.page.wait_for_selector(".page[data-ink='loaded'] canvas")

    def draw(self, pts: Sequence[Sequence[float]], kind: str = "pen", nth: int = 0) -> None:
        # Only pages near the viewport get a live canvas: scroll to the page and wait for it.
        target = self.page.locator(".page").nth(nth)
        target.scroll_into_view_if_needed()
        target.locator("canvas").first.wait_for(state="attached")
        self.page.evaluate(DRAW_JS, [pts, kind, nth])

    def wait_for(self, check: Callable[[], bool], timeout: float = 12.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return
            self.page.wait_for_timeout(100)
        pytest.fail("condition not met in time")

    def strokes(self, sheet: dict[str, Any], nth: int = 0) -> list[Any]:
        path = self.app.page_path(sheet["id"], sheet["pages"][nth]["id"], ".ink.json")
        return list(json.loads(path.read_text())["strokes"]) if path.exists() else []

    def wait_strokes(self, sheet: dict[str, Any], count: int, nth: int = 0) -> None:
        self.wait_for(lambda: len(self.strokes(sheet, nth)) == count)

    def png(self, sheet: dict[str, Any], nth: int = 0) -> Path:
        return self.app.page_path(sheet["id"], sheet["pages"][nth]["id"], ".png")

    def fresh_png(self, sheet: dict[str, Any], nth: int = 0) -> bytes:
        """The page PNG once the server has drawn the current ink (its rev matches ink.json)."""
        ink_path = self.app.page_path(sheet["id"], sheet["pages"][nth]["id"], ".ink.json")

        def rev(path: Path) -> object:
            try:
                if path.suffix == ".json":
                    return str(json.loads(path.read_text())["rev"])
                with Image.open(path) as im:
                    return im.info.get("inkpad-rev")
            except (FileNotFoundError, ValueError, KeyError):
                return None

        self.wait_for(lambda: rev(self.png(sheet, nth)) == (rev(ink_path) or "0"))
        return self.png(sheet, nth).read_bytes()

    def pixels(self, png: bytes, kind: str) -> int:
        probe = self.page.context.new_page()
        try:
            return int(probe.evaluate(PIXELS_JS, [base64.b64encode(png).decode(), kind]))
        finally:
            probe.close()

    def status(self) -> str:
        return str(self.page.get_by_role("status").get_attribute("data-state"))


@pytest.fixture
def other(browser: Browser, app: App) -> Iterator[Ink]:
    """A second device: its own browser context on the same server."""
    context = browser.new_context(
        viewport={"width": 820, "height": 1180},
        has_touch=True,
        base_url=f"http://127.0.0.1:{app.port}",
    )
    log_in(context, app)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield Ink(page, app)
    context.close()
    assert errors == []


@pytest.fixture
def ink(page: Page, app: App) -> Ink:
    return Ink(page, app)


def local_keys(page: Page) -> list[str]:
    return list(page.evaluate("Object.keys(localStorage)"))
