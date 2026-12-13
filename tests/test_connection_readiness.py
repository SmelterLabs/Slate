"""Readiness needs a real probe, not recurring paid probes or silent stale UI state."""
# ruff: noqa: F811 -- imported pytest fixture names are injected into test functions.

from datetime import timedelta

from freezegun import freeze_time
from sqlalchemy import select

from slate.models import Event, utcnow
from test_agent_connections import API, exchange, issue, setup_connection  # noqa: F401


def paired(client, alex, setup_connection):
    agent, _, body = setup_connection
    data = exchange(
        client, issue(client, alex, body)["code"], capabilities=["task", "probe"]
    ).json()
    return (
        agent,
        API + "/" + data["connection"]["id"] + "/heartbeat",
        {"Authorization": "Bearer " + data["token"]},
    )


def test_ready_needs_probe_and_does_not_refresh_test_time(client, alex, setup_connection):
    agent, url, own = paired(client, alex, setup_connection)
    assert client.post(url, headers=own, json={"check": "ready"}).status_code == 422
    first = client.post(url, headers=own, json={"check": "probe_passed"})
    assert first.status_code == 200, first.text
    assert first.json()["state"] == "ready"
    verified = first.json()["verified_at"]
    with freeze_time(utcnow() + timedelta(hours=2)):
        later = client.post(url, headers=own, json={"check": "ready"})
        assert later.status_code == 200, later.text
        assert later.json()["state"] == "ready"
        assert later.json()["verified_at"] == verified
        assert (
            client.get(API, headers=alex, params={"account_id": agent["id"]}).json()["connections"][
                0
            ]["state"]
            == "ready"
        )
        assert (
            client.post(url, headers=own, json={"check": "runtime_unavailable"}).json()[
                "verified_at"
            ]
            is None
        )
        assert client.post(url, headers=own, json={"check": "ready"}).status_code == 422


def test_healthy_heartbeats_emit_bounded_freshness_events(client, alex, setup_connection, db):
    _, url, own = paired(client, alex, setup_connection)
    first = client.post(url, headers=own, json={"check": "probe_passed"})
    assert first.status_code == 200, first.text

    def events():
        return list(db.scalars(select(Event).where(Event.type == "agent.connection_checked")))

    assert len(events()) == 1
    with freeze_time(utcnow() + timedelta(seconds=31)):
        assert client.post(url, headers=own, json={"check": "ready"}).status_code == 200
    with freeze_time(utcnow() + timedelta(seconds=65)):
        assert client.post(url, headers=own, json={"check": "ready"}).status_code == 200
    assert len(events()) == 2
    with freeze_time(utcnow() + timedelta(seconds=95)):
        assert client.post(url, headers=own, json={"check": "ready"}).status_code == 200
    assert len(events()) == 2


def test_probe_passed_switches_wake_to_push_and_updates_roster_readiness(
    client, alex, setup_connection, db
):
    agent, _, body = setup_connection
    # Start as manual (like a newly created local-setup agent).
    assert (
        client.patch(
            f"/api/v1/accounts/{agent['id']}", headers=alex, json={"wake": "manual"}
        ).status_code
        == 200
    )
    roster = client.get("/api/v1/agents", headers=alex).json()
    entry = next(r for r in roster if r["account"]["id"] == agent["id"])
    assert entry["readiness"] == {"state": "manual", "label": "Manual"}

    # Issuing a pairing puts the agent into setup_needed.
    code = issue(client, alex, body)["code"]
    roster = client.get("/api/v1/agents", headers=alex).json()
    entry = next(r for r in roster if r["account"]["id"] == agent["id"])
    assert entry["readiness"] == {"state": "setup_needed", "label": "Setup needed"}

    # Exchanging (connected, test not run) stays setup_needed and keeps wake=manual.
    data = exchange(client, code, capabilities=["task", "probe"]).json()
    own = {"Authorization": "Bearer " + data["token"]}
    url = API + "/" + data["connection"]["id"] + "/heartbeat"
    roster = client.get("/api/v1/agents", headers=alex).json()
    entry = next(r for r in roster if r["account"]["id"] == agent["id"])
    assert entry["wake"] == "manual"
    assert entry["readiness"] == {"state": "setup_needed", "label": "Setup needed"}

    # Passing the probe automatically switches wake to push and marks readiness as ready.
    assert client.post(url, headers=own, json={"check": "probe_passed"}).status_code == 200
    roster = client.get("/api/v1/agents", headers=alex).json()
    entry = next(r for r in roster if r["account"]["id"] == agent["id"])
    assert entry["wake"] == "push"
    assert entry["readiness"] == {"state": "ready", "label": "Ready"}
    wake_events = list(
        db.scalars(
            select(Event).where(
                Event.type == "account.updated",
                Event.subject_id == agent["id"],
                Event.field == "wake",
            )
        )
    )
    assert wake_events[-1].before_json == "manual" and wake_events[-1].after_json == "push"

    # Problem and offline states are reflected directly in readiness.
    assert client.post(url, headers=own, json={"check": "runtime_unavailable"}).status_code == 200
    roster = client.get("/api/v1/agents", headers=alex).json()
    entry = next(r for r in roster if r["account"]["id"] == agent["id"])
    assert entry["readiness"] == {"state": "problem", "label": "Needs attention"}

    # Revoking the only connection returns the agent to setup_needed.
    assert client.delete(f"{API}/{data['connection']['id']}", headers=alex).status_code == 204
    roster = client.get("/api/v1/agents", headers=alex).json()
    entry = next(r for r in roster if r["account"]["id"] == agent["id"])
    assert entry["readiness"] == {"state": "setup_needed", "label": "Setup needed"}
