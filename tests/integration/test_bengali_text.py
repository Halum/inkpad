"""Bengali text (issue 83): drawn shaped in its own font, in the page PNG and in layouts."""

from collections.abc import Callable

from PIL import Image, ImageChops

from inkpad.render import draw_layout
from tests.conftest import App
from tests.integration.test_ops import ack, open_ws, send
from tests.integration.test_render import wait_png
from tests.integration.test_text_items import text_item

BENGALI_URL = "/fonts/NotoSansBengali-Regular.ttf"


def layout(text: str) -> Image.Image:
    return draw_layout((900, 200), [{"kind": "text", "x": 20, "y": 130, "text": text, "size": 60}])


def ink_width(im: Image.Image) -> int:
    box = ImageChops.invert(im.convert("L")).point(lambda v: 255 if v > 100 else 0).getbbox()
    assert box is not None
    return box[2] - box[0]


def test_bengali_letters_in_a_layout_are_glyphs_not_boxes() -> None:
    # every glyph a font lacks is drawn as the same .notdef box, so two letters would look alike
    assert layout("ক").tobytes() != layout("খ").tobytes()
    assert layout("Gut, schön = ক").tobytes() != layout("Gut, schön = খ").tobytes()


def test_a_bengali_conjunct_is_shaped_into_one_glyph() -> None:
    # unshaped, ক্ষ is three glyphs (ক, hasant, ষ); shaped it is one, narrower than ক and ষ in a row
    assert ink_width(layout("ক্ষ")) < ink_width(layout("ক")) + ink_width(layout("ষ"))


def test_latin_and_german_in_a_mixed_line_keep_their_font() -> None:
    mixed, alone = layout("Gut, schön = ভালো"), layout("Gut, schön =")
    edge = 20 + ink_width(alone) + 4  # the Latin part ends here, the Bengali starts after a space
    assert mixed.crop((0, 0, edge, 200)).tobytes() == alone.crop((0, 0, edge, 200)).tobytes()


def test_a_line_of_many_script_runs_is_drawn_in_one_font() -> None:
    # each run is its own layout; past 64 runs the whole line is one DejaVu layout, Bengali as boxes
    many = "{}a" * 33  # 66 runs
    assert layout(many.format(*"ক" * 33)).tobytes() == layout(many.format(*"খ" * 33)).tobytes()
    few = "{}a" * 32  # 64 runs: each in its own font
    assert layout(few.format(*"ক" * 32)).tobytes() != layout(few.format(*"খ" * 32)).tobytes()
    commas = ", ".join(["{}ল"] * 9)  # a plain sentence of 9 words and 8 commas: 17 runs
    assert layout(commas.format(*"ক" * 9)).tobytes() != layout(commas.format(*"খ" * 9)).tobytes()
    glossary = "; ".join(["Wort{} = {}ল"] * 9)  # 9 glossary pairs in one line: 18 runs
    assert (
        layout(glossary.format(*[c for i in range(9) for c in (i, "ক")])).tobytes()
        != layout(glossary.format(*[c for i in range(9) for c in (i, "খ")])).tobytes()
    )
    words = "Gut = " + "{}ল " * 20 + "(gut)"  # 20 Bengali words are one run with their spaces
    assert layout(words.format(*"ক" * 20)).tobytes() != layout(words.format(*"খ" * 20)).tobytes()


def test_typed_bengali_in_the_page_png_is_glyphs_not_boxes(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    with open_ws(app, sheet) as ws:
        for text, x in (("ক", 200), ("খ", 600)):
            item = text_item(text=text, color="black", size=44, x=x, y=500)
            ack(ws, send(ws, {"type": "add", "page": page, "stroke": item}))
    im = wait_png(app, sheet, 2)
    assert im.crop((150, 400, 450, 560)).tobytes() != im.crop((550, 400, 850, 560)).tobytes()


def test_the_bengali_font_is_served_as_font_ttf(app: App) -> None:
    got = app.client.get(BENGALI_URL)
    assert got.status == 200
    assert got.headers["content-type"] == "font/ttf"
    assert got.body[:4] == b"\x00\x01\x00\x00"  # a TrueType file
    assert app.client.get("/fonts/LICENSE_NOTO_BENGALI").status == 404


def test_the_agent_prompt_says_bengali_draws(start: Callable[..., App]) -> None:
    app = start(agent_key="k" * 16)
    assert app.agent
    sheet = app.new_sheet()
    for kind in ("check", "make", "update"):
        assert "Bengali" in app.agent.prompt(sheet["id"], {"kind": kind, "note": "n"})
