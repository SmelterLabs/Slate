"""The build revision: environment, then build.json, then git, then `dev`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from slate import build
from slate.build import read_build


def test_env_wins(tmp_path: Path):
    (tmp_path / "build.json").write_text(json.dumps({"rev": "5", "commit": "aaaaaaa"}))
    b = read_build({"SLATE_REV": "42", "SLATE_COMMIT": "abc1234"}, tmp_path / "build.json")
    assert b == {"rev": "42", "commit": "abc1234", "commits_ahead": None}


@pytest.mark.parametrize("raw, expected", [("0", 0), ("7", 7), ("-1", None), ("bad", None)])
def test_environment_tag_distance(raw, expected):
    assert read_build({"SLATE_REV": "42", "SLATE_COMMITS_AHEAD": raw}) == {
        "rev": "42",
        "commit": None,
        "commits_ahead": expected,
    }


@pytest.mark.parametrize(
    "extra, expected", [({}, None), ({"commits_ahead": 3}, 3), ({"commits_ahead": True}, None)]
)
def test_build_file_from_the_image(tmp_path: Path, extra, expected):
    metadata = {"rev": 123, "commit": "deadbee", **extra}
    (tmp_path / "build.json").write_text(json.dumps(metadata))
    assert read_build({}, tmp_path / "build.json", use_git=False) == {
        "rev": "123",
        "commit": "deadbee",
        "commits_ahead": expected,
    }


def test_git_in_a_checkout(tmp_path: Path):
    # This test runs inside the repo, so git answers with a short sha, and with the commit
    # count unless the clone is shallow (CI), where a count would be a lie.
    if build._git("rev-parse", "HEAD") is None:
        pytest.skip("not a git checkout")
    b = read_build({}, tmp_path / "missing.json")
    assert b["rev"] == "dev" or (b["rev"].isdigit() and int(b["rev"]) > 0)
    assert b["commit"] and len(b["commit"]) >= 7


def test_dev_when_nothing_knows(tmp_path: Path):
    (tmp_path / "build.json").write_text("not json")
    assert read_build({}, tmp_path / "build.json", use_git=False) == {
        "rev": "dev",
        "commit": None,
        "commits_ahead": None,
    }


def test_healthz_carries_the_rev(client):
    body = client.get("/healthz").json()
    assert body["rev"] and (body["rev"] == "dev" or body["rev"].isdigit())
    assert "commit" in body
    assert body["commits_ahead"] == build.build_info()["commits_ahead"]
