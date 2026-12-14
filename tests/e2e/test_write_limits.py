"""Members 6 in the browser: a cap's refusal reads as a sentence, and the Members page shows each
space's size against its cap, on WebKit and Chromium (issue #97)."""

import re
from collections.abc import Callable, Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from inkpad.members import add_member
from inkpad.store import Limits
from tests.conftest import App


@pytest.fixture
def app(start: Callable[..., App]) -> App:
    return start(limits=Limits(space_mb=1))


@pytest.fixture
def member(browser: Browser, app: App) -> Iterator[Page]:
    """Ann's device, logged in through the login page."""
    key = add_member(app.root, "Ann")
    context = browser.new_context(base_url=f"http://127.0.0.1:{app.port}")
    page = context.new_page()
    page.goto("/")
    page.get_by_label("Member key").fill(key)
    page.get_by_role("button", name="Log in").click()
    expect(page.get_by_role("button", name="New sheet")).to_be_visible()
    yield page
    context.close()


def test_a_member_with_a_full_space_is_told_why_no_sheet_was_made(member: Page, app: App) -> None:
    member.get_by_role("button", name="New sheet").click()
    expect(member).to_have_url(re.compile(r"#/sheet/[0-9a-f]{12}$"))
    member.get_by_role("link", name="Sheets").click()
    (space,) = [
        s for s in (app.root / "spaces").iterdir() if (s / "trash").is_dir() and s != app.data
    ]
    (space / "trash" / "big.bin").write_bytes(b"\0" * (1024 * 1024 + 1))
    with member.expect_event("dialog") as said:
        member.get_by_role("button", name="New sheet").click()
    assert said.value.message == (
        "Your space is full: it can hold 1 MB, the trash included. Ask the admin to make room."
    )
    said.value.accept()
    expect(member).not_to_have_url(re.compile("#/sheet/"))
    expect(member.locator("ul.sheets li")).to_have_count(1)


def test_the_members_page_shows_each_space_against_its_cap(page: Page, app: App) -> None:
    add_member(app.root, "Ann")
    page.goto(f"http://127.0.0.1:{app.port}/#/members")
    expect(page.get_by_role("columnheader", name="Space")).to_be_visible()
    ann = page.get_by_role("row").filter(has=page.get_by_role("rowheader", name="Ann"))
    expect(ann.get_by_role("cell", name="0.0 MB of 1 MB")).to_be_visible()
    admin = page.get_by_role("row").filter(has=page.get_by_role("rowheader", name="(admin)"))
    expect(admin.get_by_role("cell", name=re.compile(r"^\d+\.\d MB$"))).to_be_visible()
