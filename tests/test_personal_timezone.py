"""An account whose own timezone differs from the workspace's (Chicago in tests): a date with no
time stays the day it names, a time sent with no zone is workspace time, and the one text field
that carries spoken times (AI add) can say which zone they are in."""

from datetime import UTC, datetime

import pytest

from slate import dates
from slate.service import aiadd, recurrences, today
from slate.settings import settings

API = "/api/v1"


def _zone(client, headers, name):
    r = client.put(f"{API}/me/timezone", json={"timezone": name}, headers=headers)
    assert r.status_code == 200, r.text


def _item(client, headers, todo, **fields):
    r = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "Card", **fields}, headers=headers
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("zone", ["Asia/Tokyo", "America/Los_Angeles"])
def test_a_time_with_no_zone_is_workspace_time_whoever_sends_it(client, alex, todo, zone):
    _zone(client, alex, zone)
    timed = _item(client, alex, todo, due_at="2026-10-28T09:00", start_at="2026-10-28T08:00")
    assert timed["due_at"] == "2026-10-28T14:00:00Z"
    assert timed["start_at"] == "2026-10-28T13:00:00Z"
    bare = _item(client, alex, todo, due_at="2026-10-28")
    assert bare["due_at"] == "2026-10-28T22:00:00Z" and bare["due_date_only"] is True


def test_me_names_both_zones(client, alex):
    me = client.get(f"{API}/me", headers=alex).json()
    assert (me["timezone"], me["workspace_timezone"]) == ("America/Chicago", "America/Chicago")
    _zone(client, alex, "Asia/Tokyo")
    me = client.get(f"{API}/me", headers=alex).json()
    assert (me["timezone"], me["workspace_timezone"]) == ("Asia/Tokyo", "America/Chicago")


def test_today_and_later_go_by_the_day_a_bare_date_names(client, alex, todo, db):
    _zone(client, alex, "Asia/Tokyo")
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    due = _item(client, alex, todo, due_at="2026-10-28")["id"]
    timed = _item(client, alex, todo, due_at="2026-10-28T17:00")["id"]
    starts = _item(client, alex, todo, start_at="2026-10-28", due_at="2026-10-28")["id"]

    def groups(day):  # noon in Tokyo
        out = today.today(db, me, now=datetime(2026, 10, day, 3, tzinfo=UTC))
        return {k: {i.id for i in out[k]} for k in ("overdue", "today")}

    assert groups(27) == {"overdue": set(), "today": set()}
    assert groups(28) == {"overdue": set(), "today": {due, starts}}
    # 17:00 in Chicago, given as a time, is 7:00 on the 29th in Tokyo: already past at noon.
    assert groups(29) == {"overdue": {due, timed, starts}, "today": set()}


def test_the_calendar_feed_puts_a_bare_date_on_its_day(client, alex, todo):
    _zone(client, alex, "Asia/Tokyo")
    day = dates.local_today()
    _item(client, alex, todo, due_at=day.isoformat())
    token = client.post(f"{API}/me/calendar-feed", headers=alex).json()["token"]
    ics = client.get(f"{API}/feeds/ics/{token}").text
    assert f"DTSTART;VALUE=DATE:{day:%Y%m%d}" in ics


@pytest.mark.parametrize("zone", ["Asia/Tokyo", "Pacific/Honolulu", "Pacific/Kiritimati"])
def test_a_rule_in_another_zone_makes_bare_dates_on_the_workspace_calendar(db, zone):
    out = recurrences.preview(
        "FREQ=WEEKLY;BYDAY=WE",
        dtstart="2026-10-28",
        timezone=zone,
        now=datetime(2026, 10, 27, tzinfo=UTC),
        count=2,
    )["occurrences"]
    assert [o["local"][:10] for o in out] == ["2026-10-28", "2026-11-04"]
    assert [o["due_at"] for o in out] == ["2026-10-28T22:00:00Z", "2026-11-04T23:00:00Z"]


@pytest.mark.parametrize("trigger", ["schedule", "on_done"])
def test_a_daily_preview_lists_each_day_once_in_a_far_zone(db, trigger):
    dates.configure_workspace(timezone="Pacific/Kiritimati")
    out = recurrences.preview(
        "FREQ=DAILY",
        dtstart="2026-10-28",
        timezone="Pacific/Honolulu",
        now=datetime(2026, 10, 28, 11, tzinfo=UTC),
        count=4,
        trigger=trigger,
    )["occurrences"]
    days = [o["local"][:10] for o in out]
    assert days == sorted(set(days)) and len(days) == 4


@pytest.mark.parametrize("zone", ["Asia/Tokyo", "Pacific/Honolulu"])
def test_making_a_bare_date_repeat_in_another_zone_keeps_its_day(client, alex, todo, zone):
    item = _item(client, alex, todo, due_at="2030-10-23")
    r = client.post(
        f"{API}/recurrences",
        json={
            "list_id": todo["id"],
            "title_template": "Card",
            "rrule": "FREQ=WEEKLY;BYDAY=WE",
            "timezone": zone,
            "adopt_item_id": item["id"],
        },
        headers=alex,
    )
    assert r.status_code == 201, r.text
    local = datetime.fromisoformat(r.json()["dtstart"]).astimezone(dates.zone_for(zone))
    assert local.isoformat()[:16] == "2030-10-23T00:00"
    after = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert after["due_at"] == item["due_at"] and after["due_date_only"] is True
    assert after["occurrence_at"] == r.json()["dtstart"]


def _ai(client, headers, todo, monkeypatch, answer, **body):
    monkeypatch.setattr(settings, "ai_provider", "ollama")
    monkeypatch.setattr(settings, "ai_url", "http://ollama.test")
    seen = {}

    def model(system, text):
        seen["system"] = system
        if answer is None:
            raise RuntimeError("down")
        return answer

    monkeypatch.setattr(aiadd, "call_model", model)
    r = client.post(
        f"{API}/items/ai",
        json={"list_id": todo["id"], "text": "Call on 2030-10-23 at 4pm", **body},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json(), seen["system"]


@pytest.mark.parametrize("answer", [{"title": "Call", "due_at": "2030-10-23T16:00"}, None])
@pytest.mark.parametrize(
    ("body", "due", "named"),
    [
        ({"timezone": "Asia/Tokyo"}, "2030-10-23T07:00:00Z", "(Asia/Tokyo)"),
        ({}, "2030-10-23T21:00:00Z", "(America/Chicago)"),
    ],
)
def test_ai_add_reads_times_in_the_zone_it_is_given(
    client, alex, todo, monkeypatch, answer, body, due, named
):
    _zone(client, alex, "Asia/Tokyo")  # the account's own zone alone changes nothing
    item, system = _ai(client, alex, todo, monkeypatch, answer, **body)
    assert item["due_at"] == due and item["due_date_only"] is False
    assert named in system


def test_ai_add_keeps_a_start_time_that_falls_on_the_default_due_time(
    client, alex, todo, monkeypatch
):
    # 7:00 in Tokyo is 17:00 in Chicago the day before, which on a start would read as no time.
    answer = {"title": "Call", "start_at": "2030-10-23T07:00"}
    item, _ = _ai(client, alex, todo, monkeypatch, answer, timezone="Asia/Tokyo")
    assert item["start_at"] == "2030-10-22T22:00:01Z"
    bare, _ = _ai(client, alex, todo, monkeypatch, {"title": "Call", "start_at": "2030-10-23"})
    assert bare["start_at"] == "2030-10-23T22:00:00Z"


def test_ai_add_makes_its_rule_in_the_same_zone(client, alex, todo, monkeypatch):
    answer = {"title": "Standup", "due_at": "2030-10-23T09:00", "rrule": "FREQ=DAILY"}
    item, _ = _ai(client, alex, todo, monkeypatch, answer, timezone="Asia/Tokyo")
    rule = client.get(f"{API}/recurrences/{item['recurrence_id']}", headers=alex).json()
    assert rule["timezone"] == "Asia/Tokyo"
    assert rule["dtstart"] == item["due_at"] == "2030-10-23T00:00:00Z"


def test_ai_add_refuses_an_unknown_zone(client, alex, todo, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "ollama")
    monkeypatch.setattr(settings, "ai_url", "http://ollama.test")
    r = client.post(f"{API}/items/ai", json={"text": "x", "timezone": "Not/A_Zone"}, headers=alex)
    assert r.status_code == 422
