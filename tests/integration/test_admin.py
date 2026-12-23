"""Members 4: the admin page's endpoints, the trace stats and the Ask Claude limits (spec #87)."""

import json
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from inkpad import members
from tests.conftest import App, Client

KEY_RE = re.compile(r"^[a-km-np-z2-9]{24}$")
FAKE = [sys.executable, str(Path(__file__).parent.parent / "fixtures" / "fake_agent.py")]
QUICK = ["true"]  # a run that ends at once and changes nothing
DAY = 86400
HOUR = 3600


def _at(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp()


class Clock:
    """The server's clock, moved by the test."""

    def __init__(self, stamp: str) -> None:
        self.now = _at(stamp)

    def __call__(self) -> float:
        return self.now

    def set(self, stamp: str) -> None:
        self.now = _at(stamp)


def _login(app: App, key: str) -> Client:
    reply = app.anon.post("/api/login", {"key": key})
    assert reply.status == 200, reply.body
    return Client(app.port, reply.headers["set-cookie"].split(";")[0])


def _add(app: App, name: str) -> dict[str, Any]:
    reply = app.client.post("/api/members", {"name": name})
    assert reply.status == 201, reply.body
    added: dict[str, Any] = reply.json
    return added


def _sheet(client: Client) -> str:
    reply = client.post("/api/sheets", {"name": "Test"})
    assert reply.status == 201, reply.body
    return str(reply.json["id"])


def _wait_idle(app: App, member_id: str, sheet_id: str) -> None:
    assert app.live
    agent = app.live.spaces.agent(member_id)
    end = time.monotonic() + 10
    while agent.state(sheet_id) == "working":
        if time.monotonic() > end:
            pytest.fail("the run did not end")
        time.sleep(0.01)


def _run(app: App, client: Client, member_id: str, sheet_id: str, times: int = 1) -> None:
    """Ask Claude on the sheet and wait for each run to end."""
    for _ in range(times):
        reply = client.post(f"/api/sheets/{sheet_id}/ask", {"kind": "check"})
        assert reply.status == 202, reply.body
        _wait_idle(app, member_id, sheet_id)


def _stats(app: App) -> dict[str, dict[str, Any]]:
    reply = app.client.get("/api/members")
    assert reply.status == 200, reply.body
    return {m["name"]: m for m in reply.json["members"]}


def _admin_id(app: App) -> str:
    return app.data.name


def _requests(app: App, member_id: str, sheet_id: str) -> list[Path]:
    folder = app.root / "spaces" / member_id / "sheets" / sheet_id / "requests"
    return list(folder.glob("*Z.json"))


# -- the admin's endpoints ----------------------------------------------------------------


def test_the_admin_adds_a_member_whose_key_is_shown_once_and_logs_in(app: App) -> None:
    added = _add(app, "  Ann   Lee ")
    assert added["name"] == "Ann Lee"
    assert KEY_RE.fullmatch(added["key"])
    assert _login(app, added["key"]).get("/api/me").json == {"name": "Ann Lee", "admin": False}
    listed = app.client.get("/api/members").json["members"]
    assert "key" not in json.dumps(listed).replace('"keyHash"', "")  # the key is never listed
    assert all("keyHash" not in m for m in listed)
    assert [m["name"] for m in listed] == ["Admin", "Ann Lee"]
    assert app.client.post("/api/members", {"name": "ann lee"}).status == 400  # taken
    assert app.client.post("/api/members", {"name": " "}).status == 400
    assert app.client.post("/api/members", {"name": "x" * 41}).status == 400
    assert app.client.post("/api/members", {}).status == 400


def test_replacing_a_key_ends_the_old_key_and_every_session(app: App) -> None:
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    reply = app.client.post(f"/api/members/{ann['id']}/key")
    assert reply.status == 200, reply.body
    new = reply.json["key"]
    assert KEY_RE.fullmatch(new)
    assert new != ann["key"]
    assert device.get("/api/me").status == 401
    assert app.anon.post("/api/login", {"key": ann["key"]}).status == 401
    assert _login(app, new).get("/api/me").json["name"] == "Ann"
    assert app.client.post(f"/api/members/{'0' * 12}/key").status == 404


def test_replacing_the_admins_own_key_answers_the_key_then_logs_every_admin_device_out(
    app: App,
) -> None:
    other = _login(app, app.key)  # a second admin device
    reply = app.client.post(f"/api/members/{_admin_id(app)}/key")
    assert reply.status == 200, reply.body
    assert KEY_RE.fullmatch(reply.json["key"])
    assert app.client.get("/api/me").status == 401
    assert other.get("/api/me").status == 401
    assert _login(app, reply.json["key"]).get("/api/me").json["admin"] is True


def test_removing_a_member_ends_their_sessions_and_trashes_their_space(app: App) -> None:
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    _sheet(device)
    reply = app.client.delete(f"/api/members/{ann['id']}")
    assert reply.status == 200, reply.body
    assert device.get("/api/me").status == 401
    assert not (app.root / "spaces" / ann["id"]).exists()
    (trashed,) = (app.root / "trash").glob(f"*-space-{ann['id']}")
    assert len(list((trashed / "sheets").iterdir())) == 1
    assert [m["name"] for m in app.client.get("/api/members").json["members"]] == ["Admin"]
    assert app.client.delete(f"/api/members/{_admin_id(app)}").status == 400
    assert app.client.delete(f"/api/members/{ann['id']}").status == 404


def test_renaming_a_member_changes_only_the_name(app: App) -> None:
    ann = _add(app, "Ann")
    _add(app, "Bob")
    device = _login(app, ann["key"])
    reply = app.client.patch(f"/api/members/{ann['id']}", {"name": "  Ann   Marie "})
    assert reply.status == 200, reply.body
    assert reply.json == {"id": ann["id"], "name": "Ann Marie", "admin": False}
    assert device.get("/api/me").json == {"name": "Ann Marie", "admin": False}  # still logged in
    assert _login(app, ann["key"]).get("/api/me").json["name"] == "Ann Marie"  # same key
    assert app.client.patch(f"/api/members/{ann['id']}", {"name": "ANN MARIE"}).json["name"] == (
        "ANN MARIE"  # the same member may change the case
    )
    for refused in ["bob", " ", "x" * 41, "0123456789ab", None]:
        body = {"name": refused}
        assert app.client.patch(f"/api/members/{ann['id']}", body).status == 400, refused
    assert app.client.patch(f"/api/members/{'0' * 12}", {"name": "Eve"}).status == 404
    me = app.client.patch(f"/api/members/{_admin_id(app)}", {"name": "Sajjad"})
    assert me.json == {"id": _admin_id(app), "name": "Sajjad", "admin": True}
    assert [m["name"] for m in members.registry(app.root)] == ["Sajjad", "ANN MARIE", "Bob"]


def test_the_admin_endpoints_answer_a_member_exactly_like_a_missing_route(app: App) -> None:
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    calls = [
        ("GET", "/api/members", None),
        ("POST", "/api/members", {"name": "Eve"}),
        ("PUT", "/api/members", {}),
        ("POST", f"/api/members/{ann['id']}/key", None),
        ("GET", f"/api/members/{ann['id']}/key", None),
        ("DELETE", f"/api/members/{_admin_id(app)}", None),
        ("PATCH", f"/api/members/{ann['id']}", {}),
    ]
    for method, path, body in calls:
        got = device.request(method, path, body)
        missing = device.request(method, "/api/nothing" + path[len("/api/members") :], body)
        assert (
            (got.status, got.body)
            == (missing.status, missing.body)
            == (
                404,
                b'{"error": "not found"}',
            )
        ), (method, path)
        assert app.anon.request(method, path, body).status == 401
    assert [m["name"] for m in members.registry(app.root)] == ["Admin", "Ann"]  # nothing changed


# -- stats ---------------------------------------------------------------------------------


def test_stats_count_runs_per_berlin_day_the_last_7_days_and_lifetime(
    start: Callable[..., App],
) -> None:
    clock = Clock("2026-06-01T10:00:00+00:00")
    app = start(agent_command=QUICK, clock=clock)
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    sheet = _sheet(device)
    fresh = _stats(app)["Ann"]
    assert (fresh["today"], fresh["week"], fresh["lifetime"], fresh["lastAsk"]) == (0, 0, 0, None)
    _run(app, device, ann["id"], sheet, 2)
    clock.set("2026-06-04T12:00:00+00:00")
    _run(app, device, ann["id"], sheet)
    clock.set("2026-06-08T09:30:00+00:00")  # seven days after the first: that day drops out
    _run(app, device, ann["id"], sheet)
    stats = _stats(app)["Ann"]
    assert (stats["today"], stats["week"], stats["lifetime"]) == (1, 2, 4)
    assert stats["lastAsk"] == "2026-06-08T09:30:00Z"
    clock.set("2026-06-08T22:30:00+00:00")  # 00:30 on 9 June in Berlin (summer time)
    stats = _stats(app)["Ann"]
    assert (stats["today"], stats["week"], stats["lifetime"]) == (0, 2, 4)
    admin = _stats(app)["Admin"]
    assert (admin["today"], admin["lifetime"], admin["lastAsk"]) == (0, 0, None)


def test_a_visit_is_stamped_at_login_and_then_at_most_once_an_hour(
    start: Callable[..., App],
) -> None:
    clock = Clock("2026-06-01T10:00:00+00:00")
    app = start(clock=clock)
    ann = _add(app, "Ann")
    assert _stats(app)["Ann"]["lastVisit"] is None
    device = _login(app, ann["key"])
    assert _stats(app)["Ann"]["lastVisit"] == "2026-06-01T10:00:00Z"
    registry = app.root / "members.json"
    before = registry.stat().st_mtime_ns
    clock.set("2026-06-01T10:30:00+00:00")
    for _ in range(5):
        assert device.get("/api/sheets").status == 200
    assert registry.stat().st_mtime_ns == before  # no write per request
    assert _stats(app)["Ann"]["lastVisit"] == "2026-06-01T10:00:00Z"
    clock.set("2026-06-01T11:00:01+00:00")
    assert device.get("/api/sheets").status == 200
    assert _stats(app)["Ann"]["lastVisit"] == "2026-06-01T11:00:01Z"


def test_devices_count_each_members_live_logins_the_admin_included(
    start: Callable[..., App],
) -> None:
    clock = Clock("2026-06-01T10:00:00+00:00")
    app = start(clock=clock)
    ann, ben = _add(app, "Ann"), _add(app, "Ben")
    assert _stats(app)["Ann"]["devices"] == 0
    phone = _login(app, ann["key"])
    _login(app, ann["key"])
    _login(app, ben["key"])
    devices = {name: row["devices"] for name, row in _stats(app).items()}
    assert devices == {"Admin": 1, "Ann": 2, "Ben": 1}
    _login(app, app.key)  # a second admin device
    assert _stats(app)["Admin"]["devices"] == 2
    assert phone.post("/api/logout").status == 200
    assert _stats(app)["Ann"]["devices"] == 1
    clock.set("2026-08-31T10:00:00+00:00")  # 91 days on: every session expired, still on disk
    # read without the endpoint: the admin's own session has expired too
    rows = members.stats(app.root, clock.now)
    assert {row["name"]: row["devices"] for row in rows} == {"Admin": 0, "Ann": 0, "Ben": 0}


def test_a_login_keeps_the_device_type_its_page_reports_until_it_ends(
    start: Callable[..., App],
) -> None:
    clock = Clock("2026-06-01T10:00:00+00:00")
    app = start(clock=clock)
    ann = _add(app, "Ann")
    tablet, phone, _silent = (_login(app, ann["key"]) for _ in range(3))
    assert tablet.post("/api/device", {"device": "iPad"}).status == 200
    assert phone.post("/api/device", {"device": "Android"}).status == 200
    assert _stats(app)["Ann"]["deviceTypes"] == {"Android": 1, "iPad": 1, "unknown": 1}
    sessions = app.root / "sessions.json"
    before = sessions.stat().st_mtime_ns
    assert tablet.post("/api/device", {"device": "iPad"}).status == 200
    assert sessions.stat().st_mtime_ns == before  # the same type again writes nothing
    refused: list[Any] = [{"device": "Mozilla/5.0"}, {"device": ["iPad"]}, {"device": None}, {}, []]
    for bad in refused:
        assert tablet.post("/api/device", bad).status == 400, bad
    assert app.anon.post("/api/device", {"device": "iPad"}).status == 401
    clock.set("2026-06-01T12:00:00+00:00")
    assert tablet.get("/api/sheets").status == 200  # the expiry moves on, the type stays
    assert phone.post("/api/logout").status == 200
    assert _stats(app)["Ann"]["deviceTypes"] == {"iPad": 1, "unknown": 1}
    assert _stats(app)["Ann"]["devices"] == 2


def test_the_registry_keeps_only_the_trace_stats(start: Callable[..., App]) -> None:
    clock = Clock("2026-06-01T10:00:00+00:00")
    app = start(agent_command=QUICK, clock=clock)
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    _run(app, device, ann["id"], _sheet(device))
    entries = json.loads((app.root / "members.json").read_text())["members"]
    allowed = {"id", "name", "admin", "keyHash", "lastVisit", "lastAsk", "runs", "lifetime"}
    for entry in entries:
        assert set(entry) <= allowed, entry
    saved = next(e for e in entries if e["id"] == ann["id"])
    assert saved["runs"] == {"2026-06-01": 1}
    assert saved["lifetime"] == 1
    assert "Mozilla" not in (app.root / "members.json").read_text()
    assert "127.0.0.1" not in (app.root / "members.json").read_text()


# -- the daily limit -----------------------------------------------------------------------


def _use_the_day(app: App, device: Client, member_id: str, sheet: str) -> None:
    _run(app, device, member_id, sheet, 50)
    refused = device.post(f"/api/sheets/{sheet}/ask", {"kind": "check"})
    assert refused.status == 429, refused.body
    assert "50" in refused.json["error"]
    assert "midnight" in refused.json["error"]
    assert "Berlin" in refused.json["error"]


def test_a_member_gets_50_runs_per_berlin_day_reset_at_berlin_midnight_in_winter(
    start: Callable[..., App],
) -> None:
    clock = Clock("2026-03-28T22:00:00+00:00")  # 23:00 in Berlin (winter time, UTC+1)
    app = start(agent_command=QUICK, clock=clock)
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    sheet = _sheet(device)
    _use_the_day(app, device, ann["id"], sheet)
    asked = len(_requests(app, ann["id"], sheet))
    clock.set("2026-03-28T22:59:59+00:00")
    assert device.post(f"/api/sheets/{sheet}/ask", {"kind": "check"}).status == 429
    assert len(_requests(app, ann["id"], sheet)) == asked  # a refusal records nothing
    clock.set("2026-03-28T23:00:00+00:00")  # Berlin midnight, still the 28th in UTC
    _run(app, device, ann["id"], sheet)


def test_the_berlin_day_follows_summer_time(start: Callable[..., App]) -> None:
    clock = Clock("2026-03-29T12:00:00+00:00")  # summer time began at 01:00 UTC today
    app = start(agent_command=QUICK, clock=clock)
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    sheet = _sheet(device)
    _use_the_day(app, device, ann["id"], sheet)
    clock.set("2026-03-29T21:59:59+00:00")  # 23:59:59 in Berlin
    assert device.post(f"/api/sheets/{sheet}/ask", {"kind": "check"}).status == 429
    clock.set("2026-03-29T22:00:00+00:00")  # Berlin midnight (UTC+2)
    _run(app, device, ann["id"], sheet)


def test_the_admin_has_no_daily_limit(start: Callable[..., App]) -> None:
    clock = Clock("2026-06-01T10:00:00+00:00")
    app = start(agent_command=QUICK, clock=clock)
    _run(app, app.client, _admin_id(app), app.new_sheet()["id"], 51)
    assert _stats(app)["Admin"]["today"] == 51


def test_refused_and_conflicting_asks_do_not_count(start: Callable[..., App]) -> None:
    app = start(agent_command=FAKE)
    ann = _add(app, "Ann")
    device = _login(app, ann["key"])
    sheet = _sheet(device)
    gate = app.root / "gate"
    first = device.post(f"/api/sheets/{sheet}/ask", {"kind": "check", "note": f"wait:{gate}"})
    assert first.status == 202
    assert device.post(f"/api/sheets/{sheet}/ask", {"kind": "check"}).status == 409  # unchanged
    assert device.post(f"/api/sheets/{sheet}/ask", {"kind": "nope"}).status == 400
    gate.touch()
    _wait_idle(app, ann["id"], sheet)
    assert _stats(app)["Ann"]["lifetime"] == 1


# -- runs at once ----------------------------------------------------------------------------


def test_at_most_10_runs_at_once_on_the_server_then_busy_and_nothing_queued(
    start: Callable[..., App],
) -> None:
    app = start(agent_command=FAKE)
    ann, ben = _add(app, "Ann"), _add(app, "Ben")
    ann_device, ben_device = _login(app, ann["key"]), _login(app, ben["key"])
    gate = app.root / "gate"
    held = {"kind": "check", "note": f"wait:{gate}"}
    running = []
    for i in range(10):  # five of the admin's runs and five of Ann's
        device, member = (app.client, _admin_id(app)) if i % 2 else (ann_device, ann["id"])
        sheet = _sheet(device)
        assert device.post(f"/api/sheets/{sheet}/ask", held).status == 202
        running.append((member, sheet))
    late = _sheet(ben_device)
    for device in (ben_device, app.client):  # the admin is not exempt from this one
        sheet = late if device is ben_device else app.new_sheet()["id"]
        refused = device.post(f"/api/sheets/{sheet}/ask", {"kind": "check"})
        assert refused.status == 429, refused.body
        assert "busy" in refused.json["error"]
    assert _requests(app, ben["id"], late) == []
    gate.touch()
    for member, sheet in running:
        _wait_idle(app, member, sheet)
    assert app.live
    assert app.live.spaces.agent(ben["id"]).state(late) == "idle"  # nothing was queued
    _run(app, ben_device, ben["id"], late)
    assert _stats(app)["Ben"]["lifetime"] == 1


def test_a_run_that_cannot_start_fails_and_frees_its_place(start: Callable[..., App]) -> None:
    app = start(agent_command=QUICK)
    sheet = app.new_sheet()["id"]
    folder = app.data / "sheets" / sheet
    (folder / "requests").mkdir(exist_ok=True)
    (folder / ".tmp-marks.json").write_text("{}")  # left by an earlier run: set aside first
    folder.chmod(0o555)  # so setting it aside fails
    try:
        reply = app.client.post(f"/api/sheets/{sheet}/ask", {"kind": "check"})
        assert reply.status == 202, reply.body
        _wait_idle(app, _admin_id(app), sheet)
        assert app.agent
        assert app.agent.state(sheet) == "failed"
        (result,) = (folder / "requests").glob("*.result.json")
        assert "could not start" in json.loads(result.read_text())["stderr"]
    finally:
        folder.chmod(0o755)
    _run(app, app.client, _admin_id(app), sheet)  # the sheet and its place are free again
    assert app.agent.state(sheet) == "idle"


def test_answers_with_a_member_key_are_never_kept_by_a_cache(app: App) -> None:
    added = app.client.post("/api/members", {"name": "Ann"})
    assert added.headers["cache-control"] == "no-store"
    rekeyed = app.client.post(f"/api/members/{added.json['id']}/key")
    assert rekeyed.headers["cache-control"] == "no-store"
    assert app.client.get("/api/members").headers["cache-control"] == "no-cache"  # no key in it
    assert app.client.get("/api/sheets").headers["cache-control"] == "no-cache"
