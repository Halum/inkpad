"""Stroke ops over the socket: add, erase, restore are saved, acked and forwarded."""

import contextlib
import hashlib
import json
import secrets
import socket
import time
from collections.abc import Iterator
from typing import Any

from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin

from tests.conftest import App


def new_id() -> str:
    return secrets.token_hex(6)


def stroke(sid: str | None = None, color: str = "black") -> dict[str, Any]:
    return {
        "id": sid or new_id(),
        "color": color,
        "width": 3,
        "points": [[100, 100, 0.5], [300, 120, 0.5], [500, 100, 0.5]],
    }


@contextlib.contextmanager
def open_ws(app: App, sheet: dict[str, Any]) -> Iterator[ClientConnection]:
    with connect(
        f"ws://127.0.0.1:{app.ws_port}/ws?sheet={sheet['id']}",
        origin=Origin(f"http://127.0.0.1:{app.port}"),
        additional_headers={"Cookie": app.cookie},
        open_timeout=5,
    ) as ws:
        assert recv(ws)["type"] == "marks"  # the first message: registered on the hub
        yield ws


def recv_any(ws: ClientConnection, timeout: float = 3) -> Any:
    return json.loads(ws.recv(timeout=timeout))


def recv(ws: ClientConnection, timeout: float = 3) -> Any:
    """The next message that is not a device count or a page list (sent on join and on change)."""
    while (msg := recv_any(ws, timeout))["type"] in ("count", "pages", "agent"):
        pass
    return msg


def ack(ws: ClientConnection, op: str) -> None:
    """Read until the ack of op, skipping ops forwarded from other devices."""
    while (reply := recv(ws))["type"] != "ack":
        assert reply["type"] in ("add", "erase", "restore"), reply
    assert reply == {"type": "ack", "op": op}


def send(ws: ClientConnection, msg: dict[str, Any]) -> str:
    op = msg.setdefault("op", new_id())
    ws.send(json.dumps(msg))
    return str(op)


def ink_file(app: App, sheet: dict[str, Any], n: int = 0) -> Any:
    return json.loads(app.page_path(sheet["id"], sheet["pages"][n]["id"], ".ink.json").read_text())


def test_add_is_saved_acked_and_forwarded(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    s = stroke()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        op = send(a, {"type": "add", "page": page, "stroke": s})
        assert recv(a) == {"type": "ack", "op": op}
        assert recv(b) == {"type": "add", "page": page, "stroke": s}
    assert ink_file(app, sheet)["strokes"] == [s]
    assert app.client.get(f"/api/sheets/{sheet['id']}/pages/{page}/ink").json["strokes"] == [s]


def test_erase_and_restore_reach_the_other_device(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    s = stroke()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        send(a, {"type": "add", "page": page, "stroke": s})
        recv(a), recv(b)
        op = send(b, {"type": "erase", "page": page, "id": s["id"]})
        assert recv(b) == {"type": "ack", "op": op}
        assert recv(a) == {"type": "erase", "page": page, "id": s["id"]}
        on_disk = ink_file(app, sheet)
        assert (on_disk["strokes"], on_disk["erased"]) == ([], [s["id"]])
        op = send(b, {"type": "restore", "page": page, "stroke": s})
        assert recv(b) == {"type": "ack", "op": op}
        assert recv(a) == {"type": "restore", "page": page, "stroke": s}
    on_disk = ink_file(app, sheet)
    assert (on_disk["strokes"], on_disk["erased"]) == ([s], [])


def test_restored_stroke_is_drawn_last(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    first, second = stroke(), stroke(color="blue")
    with open_ws(app, sheet) as a:
        for msg in (
            {"type": "add", "page": page, "stroke": first},
            {"type": "add", "page": page, "stroke": second},
            {"type": "erase", "page": page, "id": first["id"]},
            {"type": "restore", "page": page, "stroke": first},
        ):
            send(a, msg)
            assert recv(a)["type"] == "ack"
    assert [s["id"] for s in ink_file(app, sheet)["strokes"]] == [second["id"], first["id"]]


def test_resent_add_add_of_erased_id_and_known_op_change_nothing(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    s, gone = stroke(), stroke()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        add = {"type": "add", "page": page, "stroke": s}
        op = send(a, dict(add))
        recv(a), recv(b)
        assert send(a, dict(add, op=op)) == op  # same op id: acked again, not applied again
        assert recv(a) == {"type": "ack", "op": op}
        send(a, dict(add))  # new op id, same stroke id
        assert recv(a)["type"] == "ack"
        for msg in (
            {"type": "add", "page": page, "stroke": gone},
            {"type": "erase", "page": page, "id": gone["id"]},
            {"type": "erase", "page": page, "id": gone["id"]},
            {"type": "add", "page": page, "stroke": gone},
            {"type": "restore", "page": page, "stroke": s},  # not erased: ignored
            {"type": "erase", "page": page, "id": new_id()},  # unknown: ignored
        ):
            send(a, msg)
            assert recv(a)["type"] == "ack"
        assert recv(b)["type"] == "add"
        assert recv(b)["type"] == "erase"  # only the two ops that changed the page
        with contextlib.suppress(TimeoutError):
            raise AssertionError(recv(b, timeout=1))
        assert ink_file(app, sheet)["strokes"] == [s]
        assert ink_file(app, sheet)["rev"] == 3


def test_a_restore_resent_after_a_lost_ack_does_not_undo_a_later_erase(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    s = stroke()
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        for msg in (
            {"type": "add", "page": page, "stroke": s},
            {"type": "erase", "page": page, "id": s["id"]},
        ):
            send(a, msg)
            recv(a)
        restore = {"type": "restore", "page": page, "stroke": s}
        op = send(a, dict(restore))
        ack(a, op)
        ack(b, send(b, {"type": "erase", "page": page, "id": s["id"]}))
        send(a, dict(restore, op=op))  # the device never saw the ack and resends
        ack(a, op)
    assert ink_file(app, sheet)["strokes"] == []


def _bad_ops(page: str) -> list[object]:
    good = stroke()
    pts = good["points"]
    return [
        "not json",
        "[]",
        {"type": "paint", "page": page, "stroke": good},
        {"type": "add", "page": "XYZ", "stroke": good},
        {"type": "add", "page": page, "op": "short", "stroke": good},
        {"type": "add", "page": page, "stroke": {**good, "id": "NOTHEX123456"}},
        {"type": "add", "page": page, "stroke": {**good, "color": "green"}},
        {"type": "add", "page": page, "stroke": {**good, "width": 21}},
        {"type": "add", "page": page, "stroke": {**good, "points": []}},
        {"type": "add", "page": page, "stroke": {**good, "points": [[1, 2]]}},
        {"type": "add", "page": page, "stroke": {**good, "points": [[1e300, 2, 0.5]]}},
        {"type": "add", "page": page, "stroke": {**good, "points": [[1, -1755, 0.5]]}},
        {"type": "add", "page": page, "stroke": {**good, "points": [[2481, 2, 0.5]]}},
        {"type": "add", "page": page, "stroke": {**good, "points": [[1, 2, 1.5]]}},
        {"type": "add", "page": page, "stroke": {**good, "points": [*pts, [1, 2, True]]}},
        {"type": "add", "page": page, "stroke": {**good, "points": [[1, 2, 0.5]] * 5001}},
        {"type": "erase", "page": page, "id": 5},
        {"type": "add", "page": new_id(), "stroke": good},  # not a page of this sheet
    ]


def test_bad_ops_get_an_error_and_nobody_is_disconnected(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        for bad in _bad_ops(page):
            op = new_id()
            msg = {"op": op, **bad} if isinstance(bad, dict) else bad
            a.send(msg if isinstance(msg, str) else json.dumps(msg))
            reply = recv(a)
            assert reply["type"] == "error", msg
            assert set(reply) <= {"type", "error", "op"}  # never echoes the message
            if isinstance(msg, dict) and msg["op"] == op:
                assert reply["op"] == op
        a.send(b'{"type":"add","points":[[NaN,1,1]]}')
        assert recv(a)["type"] == "error"
        s = stroke()
        send(b, {"type": "add", "page": page, "stroke": s})
        assert recv(b)["type"] == "ack"
        assert recv(a)["type"] == "add"
    assert not (app.data / "sheets" / sheet["id"] / f"{new_id()}.ink.json").exists()
    assert ink_file(app, sheet)["strokes"] == [s]


def test_an_oversized_message_closes_only_that_socket(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        a.send("x" * (256 * 1024 + 1))
        with contextlib.suppress(Exception):
            recv(a)
        send(b, {"type": "add", "page": page, "stroke": stroke()})
        assert recv(b)["type"] == "ack"


def _write_ink(app: App, sheet: dict[str, Any], ink: dict[str, Any]) -> None:
    app.page_path(sheet["id"], sheet["pages"][0]["id"], ".ink.json").write_text(json.dumps(ink))


def test_a_full_page_refuses_another_stroke(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    tiny = {"color": "black", "width": 1, "points": [[1, 2, 0.5]]}
    _write_ink(app, sheet, {"strokes": [{**tiny, "id": f"{i:012x}"} for i in range(20000)]})
    with open_ws(app, sheet) as a:
        send(a, {"type": "add", "page": page, "stroke": stroke()})
        assert recv(a)["type"] == "error"
    long = {**tiny, "points": [[1, 2, 0.5]] * 5000}
    _write_ink(app, sheet, {"strokes": [{**long, "id": f"{i:012x}"} for i in range(200)]})
    with open_ws(app, sheet) as a:
        send(a, {"type": "add", "page": page, "stroke": stroke()})
        assert recv(a)["type"] == "error"
    assert len(ink_file(app, sheet)["strokes"]) == 200


def test_concurrent_adds_from_two_devices_are_all_saved(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    ids: list[str] = []
    with open_ws(app, sheet) as a, open_ws(app, sheet) as b:
        for _ in range(25):
            for ws in (a, b):
                s = stroke()
                ids.append(s["id"])
                send(ws, {"type": "add", "page": page, "stroke": s})
        acks = {"a": 0, "b": 0}
        for name, ws in (("a", a), ("b", b)):
            while acks[name] < 25:
                if recv(ws)["type"] == "ack":
                    acks[name] += 1
    assert sorted(s["id"] for s in ink_file(app, sheet)["strokes"]) == sorted(ids)


def test_an_op_on_a_large_page_is_acked_within_a_few_seconds(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    pts = [[float(i % 1240), float(i % 1754), 0.5] for i in range(5000)]
    big = [{"id": f"{i:012x}", "color": "black", "width": 3, "points": pts} for i in range(100)]
    _write_ink(app, sheet, {"strokes": big})
    with open_ws(app, sheet) as a:
        start = time.monotonic()
        send(a, {"type": "add", "page": page, "stroke": stroke()})
        assert recv(a, timeout=10)["type"] == "ack"
        assert time.monotonic() - start < 5


def test_old_ink_gets_deterministic_ids_once(app: App) -> None:
    sheet = app.new_sheet()
    path = f"/api/sheets/{sheet['id']}/pages/{sheet['pages'][0]['id']}/ink"
    old = {"color": "blue", "width": 3, "points": [[10, 20, 0.5], [11.5, 21.2, 0.12]]}
    other = {"color": "black", "width": 6, "points": [[1, 2, 0]]}
    _write_ink(app, sheet, {"strokes": [old, other, old]})
    # The documented formula, worked out by hand for these strokes:
    # sha256('["blue",3,[[10,20,0.5],[11.5,21.2,0.12]]]#0') and '#1' for the duplicate.
    key = '["blue",3,[[10,20,0.5],[11.5,21.2,0.12]]]'
    want = [hashlib.sha256(f"{key}#{n}".encode()).hexdigest()[:12] for n in (0, 1)]
    got = app.client.get(path).json
    ids = [s["id"] for s in got["strokes"]]
    assert [ids[0], ids[2]] == want
    other_key = '["black",6,[[1,2,0]]]#0'
    assert ids[1] == hashlib.sha256(other_key.encode()).hexdigest()[:12]
    assert (got["erased"], got["rev"]) == ([], 0)
    assert [s["id"] for s in ink_file(app, sheet)["strokes"]] == ids  # rewritten with ids
    assert [s["id"] for s in app.client.get(path).json["strokes"]] == ids


def _late_ops(app: App, pattern: str) -> Any:
    (folder,) = (app.data / "trash").glob(pattern)
    return json.loads((folder / "late-ops.json").read_text())


def test_an_add_on_a_deleted_page_is_kept_in_its_trash_folder(app: App) -> None:
    sheet = app.new_sheet()
    two = app.client.post(f"/api/sheets/{sheet['id']}/pages").json
    gone = two["pages"][0]["id"]
    with open_ws(app, sheet) as a:
        assert app.client.delete(f"/api/sheets/{sheet['id']}/pages/{gone}").status == 200
        s = stroke()
        op = send(a, {"type": "add", "page": gone, "stroke": s})
        ack(a, op)  # acked, so the device's queue drains
        op2 = send(a, {"type": "erase", "page": gone, "id": s["id"]})
        assert recv(a) == {"type": "error", "op": op2, "error": "not found"}
    late = _late_ops(app, f"*-{sheet['id']}-{gone}")
    assert late == [{"type": "add", "page": gone, "stroke": s}]
    assert not app.page_path(sheet["id"], gone, ".ink.json").exists()


def test_an_add_on_a_deleted_sheet_is_kept_in_its_trash_folder(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    s = stroke()
    assert app.live is not None
    app.client.delete(f"/api/sheets/{sheet['id']}")
    # The socket of a deleted sheet is closed, so this is the race: an op already on its way.
    sid = app.live.spaces.store(app.data.name).apply_op(
        sheet["id"], {"type": "restore", "op": new_id(), "page": page, "stroke": s}, lambda op: None
    )
    assert len(sid) == 12
    assert _late_ops(app, f"*-{sheet['id']}") == [{"type": "restore", "page": page, "stroke": s}]


def test_marks_still_arrive_while_a_device_sends_ops(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    folder = app.data / "sheets" / sheet["id"]
    with open_ws(app, sheet) as a:
        end = time.monotonic() + 3
        marks_seen = False
        written = False
        while time.monotonic() < end and not marks_seen:
            if not written and time.monotonic() > end - 2.5:
                (folder / ".tmp-m").write_text(json.dumps({"pages": {page: []}}))
                (folder / ".tmp-m").rename(folder / "marks.json")
                written = True
            a.send(json.dumps({"type": "erase", "op": new_id(), "page": page, "id": new_id()}))
            while (reply := recv(a))["type"] != "ack":
                marks_seen = marks_seen or reply["type"] == "marks"
            time.sleep(0.05)  # an op every 50 ms, faster than the 0.5 s watch
        assert marks_seen


def test_a_stalled_device_never_holds_up_ops(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    big = {**stroke(), "points": [[float(i), 100.0, 0.5] for i in range(1000)]}
    raw = socket.create_connection(("127.0.0.1", app.ws_port), timeout=5)
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    raw.sendall(
        (
            f"GET /ws?sheet={sheet['id']} HTTP/1.1\r\nHost: 127.0.0.1:{app.ws_port}\r\n"
            f"Origin: http://127.0.0.1:{app.port}\r\nCookie: {app.cookie}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
    )
    assert raw.recv(12).endswith(b"101")
    with raw, open_ws(app, sheet) as a:
        start = time.monotonic()
        for _ in range(100):  # about 2.5 MB forwarded to a device that reads nothing
            ack(a, send(a, {"type": "add", "page": page, "stroke": {**big, "id": new_id()}}))
        # A held-up op waits for a socket timeout each, so minutes in all; slow CI took 23 s.
        assert time.monotonic() - start < 60


def test_a_server_failure_says_retry_and_a_refusal_does_not(app: App) -> None:
    sheet = app.new_sheet()
    page = sheet["pages"][0]["id"]
    sheet_json = app.data / "sheets" / sheet["id"] / "sheet.json"
    good = sheet_json.read_bytes()
    with open_ws(app, sheet) as a:
        sheet_json.write_text("{damaged")
        op = send(a, {"type": "add", "page": page, "stroke": stroke()})
        assert recv(a) == {"type": "error", "op": op, "error": "not saved", "retry": True}
        sheet_json.write_bytes(good)
        op = send(a, {"type": "add", "page": page, "stroke": {**stroke(), "color": "green"}})
        reply = recv(a)
        assert (reply["type"], reply["op"], "retry" in reply) == ("error", op, False)
