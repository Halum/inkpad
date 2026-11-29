"""Seam 1: inbox import of PDFs and images."""

import os
import re
import stat
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import FIXTURES, App, make_png, png_size

TWO_PAGE = (FIXTURES / "two-page.pdf").read_bytes()
PHOTO = (FIXTURES / "photo.jpg").read_bytes()


def sheets(app: App) -> list[dict[str, Any]]:
    reply = app.client.get("/api/sheets")
    assert reply.status == 200
    rows: list[dict[str, Any]] = reply.json["sheets"]
    return rows


def backgrounds(app: App, sheet_id: str) -> list[bytes]:
    sheet = app.client.get(f"/api/sheets/{sheet_id}").json
    out = []
    for page in sheet["pages"]:
        reply = app.client.get(f"/files/{sheet_id}/{page['background']}")
        assert reply.status == 200
        out.append(reply.body)
    return out


def failed(app: App) -> list[str]:
    return sorted(p.name for p in (app.data / "inbox" / "failed").iterdir())


def fake_pdftoppm(folder: Path, script: str) -> str:
    path = folder / "fake-pdftoppm"
    path.write_text("#!/bin/sh\nfor a; do last=$a; done\n" + script)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def test_pdf_becomes_one_sheet_with_a_page_per_pdf_page(app: App) -> None:
    app.drop("Lektion 3.pdf", TWO_PAGE)
    (sheet,) = sheets(app)
    assert sheet["name"] == "Lektion 3"
    assert sheet["pageCount"] == 2
    full = app.client.get(f"/api/sheets/{sheet['id']}").json
    assert all(re.fullmatch(r"bg-[0-9a-f]{12}\.png", p["background"]) for p in full["pages"])
    assert all("pngStale" not in p for p in full["pages"])
    assert [png_size(b) for b in backgrounds(app, sheet["id"])] == [(1240, 1754), (1754, 1240)]
    assert (app.data / "sheets" / sheet["id"] / "source.pdf").read_bytes() == TWO_PAGE
    assert not (app.data / "inbox" / "Lektion 3.pdf").exists()
    assert list((app.data / "inbox" / ".processing").iterdir()) == []
    assert len(sheets(app)) == 1


def test_pages_keep_pdf_order_beyond_nine_pages(app: App) -> None:
    app.drop("big.pdf", (FIXTURES / "forty-one-page.pdf").read_bytes())
    (sheet,) = sheets(app)
    assert sheet["pageCount"] == 41
    widths = [png_size(b)[0] for b in backgrounds(app, sheet["id"])]
    assert widths == sorted(widths)
    assert len(set(widths)) == 41


def test_page_order_is_numeric_not_lexical(start: Callable[..., App], tmp_path: Path) -> None:
    for n in (10, 20, 30):
        (tmp_path / f"s{n}.png").write_bytes(make_png(n, n))
    script = (
        f'cp {tmp_path}/s20.png "$last-2.png"; cp {tmp_path}/s30.png "$last-10.png"; '
        f'cp {tmp_path}/s10.png "$last-1.png"\n'
    )
    app = start(pdftoppm=fake_pdftoppm(tmp_path, script))
    app.drop("x.pdf", TWO_PAGE)
    (sheet,) = sheets(app)
    assert [png_size(b)[0] for b in backgrounds(app, sheet["id"])] == [10, 20, 30]


@pytest.mark.parametrize(
    ("name", "content", "ext", "mime"),
    [
        ("shot.png", make_png(300, 200), "png", "image/png"),
        ("SHOT.PNG", make_png(300, 200), "png", "image/png"),
        ("photo.jpg", PHOTO, "jpg", "image/jpeg"),
        ("Photo.JPEG", PHOTO, "jpg", "image/jpeg"),
    ],
)
def test_image_becomes_a_one_page_sheet(
    app: App, name: str, content: bytes, ext: str, mime: str
) -> None:
    app.drop(name, content)
    (sheet,) = sheets(app)
    assert sheet["name"] == Path(name).stem
    assert sheet["pageCount"] == 1
    page = app.client.get(f"/api/sheets/{sheet['id']}").json["pages"][0]
    assert page["background"] == f"bg-{page['id']}.{ext}"
    reply = app.client.get(f"/files/{sheet['id']}/{page['background']}")
    assert reply.headers["content-type"] == mime
    assert reply.body == content
    source = app.data / "sheets" / sheet["id"] / f"source{Path(name).suffix.lower()}"
    assert source.read_bytes() == content
    assert not (app.data / "inbox" / name).exists()


def test_upper_case_pdf_extension_is_imported(app: App) -> None:
    app.drop("UPPER.PDF", TWO_PAGE)
    assert [s["name"] for s in sheets(app)] == ["UPPER"]


def test_skip_rules(app: App) -> None:
    inbox = app.data / "inbox"
    app.drop(".hidden.pdf", TWO_PAGE)
    app.drop("notes.txt", b"hello")
    (inbox / "folder.pdf").mkdir()
    fresh = app.drop("fresh.pdf", TWO_PAGE, age=0)
    assert sheets(app) == []
    assert sorted(p.name for p in inbox.iterdir()) == [
        ".hidden.pdf",
        ".processing",
        "failed",
        "folder.pdf",
        "fresh.pdf",
        "notes.txt",
    ]
    assert failed(app) == []
    old = time.time() - 10
    os.utime(fresh, (old, old))
    assert [s["name"] for s in sheets(app)] == ["fresh"]


def test_symlinks_in_the_inbox_are_skipped(app: App, tmp_path: Path) -> None:
    target = tmp_path / "outside.pdf"
    target.write_bytes(TWO_PAGE)
    link = app.data / "inbox" / "link.pdf"
    link.symlink_to(target)
    assert sheets(app) == []
    assert link.is_symlink()


def test_broken_pdf_goes_to_failed_and_listing_still_works(app: App) -> None:
    app.drop("garbage.pdf", b"this is not a pdf")
    assert sheets(app) == []
    assert failed(app) == ["garbage.pdf"]
    assert not (app.data / "inbox" / "garbage.pdf").exists()
    app.drop("garbage.pdf", b"still not a pdf")
    assert sheets(app) == []
    assert len(failed(app)) == 2


@pytest.mark.parametrize(
    "content",
    [
        make_png(6000, 5000),
        b"\x89PNG\r\n\x1a\n" + b"\x00" * (20 * 1024 * 1024),
        b"hello",
        b"\xff\xd8\xff\xe0\x00\x04ab",
        make_png(0, 10),
    ],
    ids=["over-25-megapixels", "over-20-mb", "not-an-image", "jpeg-without-size", "zero-size"],
)
def test_bad_images_go_to_failed(app: App, content: bytes) -> None:
    app.drop("bad.png", content)
    assert sheets(app) == []
    assert failed(app) == ["bad.png"]


def test_image_of_exactly_25_megapixels_is_accepted(app: App) -> None:
    app.drop("edge.png", make_png(5000, 5000))
    assert [s["name"] for s in sheets(app)] == ["edge"]


@pytest.mark.parametrize(
    "script",
    [
        "exit 3\n",
        "exit 0\n",
        "exec sleep 30\n",
        'for i in $(seq 1 201); do : > "$last-$i.png"; done\n',
    ],
    ids=["non-zero-exit", "no-output", "timeout", "over-200-pages"],
)
def test_failing_pdftoppm_sends_the_pdf_to_failed(
    start: Callable[..., App], tmp_path: Path, script: str
) -> None:
    app = start(pdftoppm=fake_pdftoppm(tmp_path, script), pdf_timeout=0.5)
    app.drop("x.pdf", TWO_PAGE)
    assert sheets(app) == []
    assert failed(app) == ["x.pdf"]


def test_exactly_200_pages_is_accepted(start: Callable[..., App], tmp_path: Path) -> None:
    (tmp_path / "p.png").write_bytes(make_png(10, 10))
    script = f'for i in $(seq 1 200); do cp {tmp_path}/p.png "$last-$i.png"; done\n'
    app = start(pdftoppm=fake_pdftoppm(tmp_path, script))
    app.drop("x.pdf", TWO_PAGE)
    assert [s["pageCount"] for s in sheets(app)] == [200]


def test_missing_pdftoppm_fails_the_pdf_but_not_the_listing(start: Callable[..., App]) -> None:
    app = start(pdftoppm="/nonexistent/pdftoppm")
    app.drop("x.pdf", TWO_PAGE)
    assert sheets(app) == []
    assert failed(app) == ["x.pdf"]


def test_sheet_name_is_the_source_stem_cut_to_120_chars(app: App) -> None:
    app.drop("a" * 130 + ".png", make_png(10, 10))
    assert [s["name"] for s in sheets(app)] == ["a" * 120]


def test_imported_sheet_can_be_edited_like_any_other(app: App) -> None:
    app.drop("w.pdf", TWO_PAGE)
    (sheet,) = sheets(app)
    first = app.client.get(f"/api/sheets/{sheet['id']}").json["pages"][0]
    reply = app.client.delete(f"/api/sheets/{sheet['id']}/pages/{first['id']}")
    assert reply.status == 200
    assert reply.json["pages"][0]["background"] != first["background"]
    (trashed,) = (app.data / "trash").iterdir()
    assert (trashed / first["background"]).is_file()
    assert app.client.get(f"/files/{sheet['id']}/{first['background']}").status == 404


def test_leftovers_from_a_crash_are_recovered_or_cleaned_at_start(
    start: Callable[..., App], tmp_path: Path
) -> None:
    data = tmp_path / "crashed"
    for folder in ("inbox/.processing", "sheets/.tmp-half", "inbox/failed"):
        (data / folder).mkdir(parents=True)
    (data / "sheets/.tmp-half/sheet.json").write_text("{")
    (data / "inbox/.tmp-x").write_text("x")
    stuck = data / "inbox/.processing/old.pdf"
    stuck.write_bytes(TWO_PAGE)
    old = time.time() - 10
    os.utime(stuck, (old, old))
    app = start(data)
    assert not (data / "sheets/.tmp-half").exists()
    assert not (data / "inbox/.tmp-x").exists()
    assert [s["name"] for s in sheets(app)] == ["old"]


def test_files_route_serves_backgrounds_only(app: App) -> None:
    app.drop("f.pdf", TWO_PAGE)
    (sheet,) = sheets(app)
    sid = sheet["id"]
    page = app.client.get(f"/api/sheets/{sid}").json["pages"][0]
    bg = page["background"]
    assert app.client.get(f"/files/{sid}/{bg}").status == 200
    other = app.new_sheet()["id"]
    for path in (
        f"/files/{sid}/source.pdf",
        f"/files/{sid}/sheet.json",
        f"/files/{sid}/{page['id']}.ink.json",
        f"/files/{sid}/bg-{page['id']}.gif",
        f"/files/{sid}/bg-ZZZZZZZZZZZZ.png",
        f"/files/{sid}/bg-000000000000.png",
        f"/files/{other}/{bg}",
        f"/files/{sid}/../{other}/sheet.json",
        f"/files/{sid}/%2e%2e/{other}/sheet.json",
        f"/files/{sid}",
        "/files/",
        f"/files/XYZ/{bg}",
    ):
        assert app.client.get(path).status == 404, path
