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


def test_wake_push_requires_verified_connection_and_auto_activates_on_probe(
    client, alex, setup_connection
):
    agent, _, body = setup_connection
    # Agent starts in manual mode without a verified connection.
    assert (
        client.patch(
            f"/api/v1/accounts/{agent['id']}", headers=alex, json={"wake": "manual"}
        ).status_code
        == 200
    )
    # Enabling wake=push without a verified ready connection is rejected.
    blocked = client.patch(f"/api/v1/accounts/{agent['id']}", headers=alex, json={"wake": "push"})
    assert blocked.status_code == 422
    assert "verified local connection" in blocked.json()["detail"].lower()

    # Pairing alone (connected, not yet probed) still cannot enable push.
    data = exchange(
        client, issue(client, alex, body)["code"], capabilities=["task", "probe"]
    ).json()
    assert (
        client.patch(
            f"/api/v1/accounts/{agent['id']}", headers=alex, json={"wake": "push"}
        ).status_code
        == 422
    )

    # A passing probe automatically activates wake=push.
    hb_url = API + "/" + data["connection"]["id"] + "/heartbeat"
    own = {"Authorization": "Bearer " + data["token"]}
    probed = client.post(hb_url, headers=own, json={"check": "probe_passed"})
    assert probed.status_code == 200, probed.text
    assert probed.json()["state"] == "ready"
    accounts = {a["id"]: a for a in client.get("/api/v1/accounts", headers=alex).json()}
    assert accounts[agent["id"]]["wake"] == "push"

    # Switching to manual and back to push succeeds while the connection is ready.
    assert (
        client.patch(
            f"/api/v1/accounts/{agent['id']}", headers=alex, json={"wake": "manual"}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/accounts/{agent['id']}", headers=alex, json={"wake": "push"}
        ).status_code
        == 200
    )
