"""Without an agent key the page offers no Ask Claude control."""

from playwright.sync_api import Page, expect

from tests.conftest import App
from tests.e2e.conftest import Ink


def test_no_key_no_control(page: Page, app: App, ink: Ink) -> None:
    sheet = app.new_sheet()
    ink.open_sheet(sheet)
    expect(page.locator(".caption")).to_have_count(1)
    expect(page.get_by_role("button", name="Ask Claude")).to_have_count(0)
    expect(page.locator("#glow")).to_be_hidden()
