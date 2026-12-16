"""Board prefs live on the account, so every device shows the same board."""

import pytest

API = "/api/v1"


def test_prefs_start_empty_and_come_back_on_me(client, alex):
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == {}

    r = client.patch(f"{API}/me/prefs", json={"theme": "dark"}, headers=alex)
    assert r.status_code == 200, r.text
    assert r.json() == {"theme": "dark"}
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == {"theme": "dark"}


def test_patch_merges_and_null_removes(client, alex):
    client.patch(f"{API}/me/prefs", json={"theme": "light"}, headers=alex)
    folds = {"everything": {"due:today": True, "none": False}}
    r = client.patch(f"{API}/me/prefs", json={"collapsed": folds}, headers=alex)
    assert r.json() == {"theme": "light", "collapsed": folds}

    r = client.patch(f"{API}/me/prefs", json={"theme": None}, headers=alex)
    assert r.json() == {"collapsed": folds}


def test_prefs_are_per_account(client, alex, make_account):
    _, agent = make_account("agent")
    client.patch(f"{API}/me/prefs", json={"theme": "dark"}, headers=alex)
    assert client.get(f"{API}/me", headers=agent).json()["prefs"] == {}


def test_change_is_an_event_with_the_new_prefs(client, alex):
    me = client.get(f"{API}/me", headers=alex).json()["account"]
    client.patch(f"{API}/me/prefs", json={"theme": "dark"}, headers=alex)
    events = client.get(
        f"{API}/events", params={"type": "account.prefs_changed"}, headers=alex
    ).json()
    rows = events["events"] if isinstance(events, dict) else events
    assert rows[-1]["subject_id"] == me["id"]
    assert rows[-1]["actor_id"] == me["id"]
    assert rows[-1]["after"] == {"theme": "dark"}


def test_bad_prefs_are_refused(client, alex):
    assert client.patch(f"{API}/me/prefs", json={"theme": "pink"}, headers=alex).status_code == 422
    bad = {"collapsed": {"everything": {"x": "yes"}}}
    assert client.patch(f"{API}/me/prefs", json=bad, headers=alex).status_code == 422
    huge = {"notes": "x" * 40_000}
    assert client.patch(f"{API}/me/prefs", json=huge, headers=alex).status_code in (400, 422)


def test_style_is_classic_or_quiet_glass(client, alex):
    r = client.patch(f"{API}/me/prefs", json={"style": "glass", "theme": "light"}, headers=alex)
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == {
        "style": "glass",
        "theme": "light",
    }
    assert client.patch(f"{API}/me/prefs", json={"style": "neon"}, headers=alex).status_code == 422
    r = client.patch(f"{API}/me/prefs", json={"style": None}, headers=alex)
    assert r.json() == {"theme": "light"}


def test_read_token_cannot_change_prefs(client, make_account):
    _, reader = make_account("reader", scopes=("read",))
    assert (
        client.patch(f"{API}/me/prefs", json={"theme": "dark"}, headers=reader).status_code == 403
    )


def test_last_view_and_view_drafts_round_trip(client, alex):
    """The board remembers the last view tab per scope and its unsaved changes, per account."""
    prefs = {
        "last_view": {"list:abc": "view1"},
        "view_drafts": {"view1": {"layout": "table", "sort": [{"field": "due", "dir": "asc"}]}},
    }
    r = client.patch(f"{API}/me/prefs", json=prefs, headers=alex)
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == prefs
    assert client.patch(f"{API}/me/prefs", json={"view_drafts": None}, headers=alex).json() == {
        "last_view": {"list:abc": "view1"}
    }


def test_bad_remembered_views_are_refused(client, alex):
    for bad in (
        {"last_view": {"list:abc": 3}},
        {"last_view": ["view1"]},
        {"view_drafts": {"view1": "table"}},
    ):
        assert client.patch(f"{API}/me/prefs", json=bad, headers=alex).status_code == 422


def test_also_show_round_trips_and_null_removes_it(client, alex):
    settings = {
        "list-a": {"sections": ["section-a"] * 100, "everyone": True},
        "list-b": {"sections": ["section-b"], "everyone": False},
        "list-c": {"sections": ["section-c"]},
        "list-d": {"sections": ["section-d"], "hide_own": True},
    }
    prefs = {"also_show": settings}
    r = client.patch(f"{API}/me/prefs", json=prefs, headers=alex)
    assert r.status_code == 200, r.text
    assert r.json() == prefs
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == prefs
    assert client.patch(f"{API}/me/prefs", json={"also_show": None}, headers=alex).json() == {}
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == {}


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"list-a": []},
        {"list-a": {}},
        {"list-a": {"sections": "section-a"}},
        {"list-a": {"sections": [1]}},
        {"list-a": {"sections": ["section-a"] * 101}},
        {"list-a": {"sections": ["section-a"], "everyone": 1}},
        {"list-a": {"sections": ["section-a"], "everyone": None}},
        {"list-a": {"sections": ["section-a"], "hide_own": 1}},
        {"list-a": {"sections": ["section-a"], "extra": False}},
    ],
)
def test_bad_also_show_is_refused(client, alex, bad):
    r = client.patch(f"{API}/me/prefs", json={"also_show": bad}, headers=alex)
    assert r.status_code == 422, r.text
    assert "also_show" in r.json()["detail"]
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == {}


def test_features_round_trips_and_validates(client, alex):
    features = {
        "decide": True,
        "later": False,
        "reference_lists": True,
        "also_show": True,
        "favorites": False,
        "kiosk": True,
    }
    r = client.patch(f"{API}/me/prefs", json={"features": features}, headers=alex)
    assert r.status_code == 200, r.text
    assert r.json() == {"features": features}
    assert client.get(f"{API}/me", headers=alex).json()["prefs"] == {"features": features}

    for bad in (
        [],
        {"unknown": True},
        {"decide": "yes"},
        {"favorites": 1},
    ):
        err = client.patch(f"{API}/me/prefs", json={"features": bad}, headers=alex)
        assert err.status_code == 422, err.text
        assert "features" in err.json()["detail"]

    assert client.patch(f"{API}/me/prefs", json={"features": None}, headers=alex).json() == {}
