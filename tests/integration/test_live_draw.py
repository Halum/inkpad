"""Draw, count and pages messages: live while writing, never saved."""

import json
import time
from typing import Any

import pytest
from websockets.sync.client import ClientConnection

from tests.conftest import App
from tests.integration.test_ops import new_id, open_ws, recv, recv_any, send, stroke


def _draw(page_id: str, sid: str, first: int = 0, n: int = 2, **over: Any) -> dict[str, Any]:
    points = [[100 + 10 * (first + i), 200, 0.5] for i in range(n)]
    msg = {
        "type": "draw", "page": page_id, "id": sid, "color": "blue", "width": 3,
        "first": first, "points": points,
    }  # fmt: skip
    return {**msg, **over}


def _drain(ws: ClientConnection, wait: float = 0.5) -> list[Any]:
    out: list[Any] = []
    end = time.monotonic() + wait
    while (left := end - time.monotonic()) > 0:
        try:
            out.append(recv_any(ws, left))
        except TimeoutError:
            break
    return out


def test_draw_is_forwarded_to_the_other_device_and_never_saved(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    sid = new_id()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        msg = _draw(page, sid)
        a.send(json.dumps({**msg, "junk": "x"}))
        assert recv(b) == msg  # rebuilt from its own fields only
        assert [m for m in _drain(a) if m["type"] != "count"] == []  # no ack, no echo
    assert not app.page_path(sheet["id"], page, ".ink.json").exists()


@pytest.mark.parametrize(
    "over",
    [
        {"color": "green"}, {"width": 99}, {"first": -1}, {"first": 5000}, {"first": True},
        {"id": "nothex"}, {"page": "nothex"}, {"points": [[1, 2]]}, {"points": [[9999, 0, 0.5]]},
        {"points": [[1, 2, 0.5]] * 33}, {"points": "x"},
    ],
)  # fmt: skip
def test_a_malformed_draw_gets_an_error_and_nothing_is_forwarded(
    app: App, over: dict[str, Any]
) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        send(a, _draw(page, new_id(), **over))
        reply = recv(a)
        assert reply["type"] == "error"
        assert "junk" not in str(reply)
        assert [m for m in _drain(b) if m["type"] != "count"] == []
        send(a, {"type": "add", "op": new_id(), "page": page, "stroke": stroke()})  # still alive
        assert recv(a)["type"] == "ack"


def test_a_draw_flood_beyond_the_rate_is_dropped(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    sid = new_id()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        for i in range(400):
            a.send(json.dumps(_draw(page, sid, first=i % 100, n=1)))
        got = [m for m in _drain(b, 1.5) if m["type"] == "draw"]
        assert 1 <= len(got) < 200
        send(a, {"type": "add", "op": new_id(), "page": page, "stroke": stroke()})
        assert recv(a)["type"] == "ack"  # the flood is not an error and not a disconnect


def test_count_goes_to_everyone_on_join_and_leave(app: App) -> None:
    sheet = app.new_sheet()
    with open_ws(app, sheet) as a:
        assert recv_any(a) == {"type": "count", "count": 1}
        with open_ws(app, sheet) as b:
            assert recv_any(a) == {"type": "count", "count": 2}
            assert recv_any(b) == {"type": "count", "count": 2}
        assert recv_any(a) == {"type": "count", "count": 1}


def test_pages_follow_add_and_delete_page(app: App) -> None:
    sheet = app.new_sheet()
    first = sheet["pages"][0]["id"]
    with open_ws(app, sheet) as a:
        added = app.client.post(f"/api/sheets/{sheet['id']}/pages", {"after": first}).json
        want = [{"id": p["id"], "background": p["background"]} for p in added["pages"]]
        while (msg := recv(a, 5))["type"] != "pages":
            pass
        assert msg == {"type": "pages", "pages": want}
        assert len(want) == 2
        assert app.client.delete(f"/api/sheets/{sheet['id']}/pages/{want[1]['id']}").status == 200
        while (msg := recv(a, 5))["type"] != "pages":
            pass
        assert msg["pages"] == want[:1]
