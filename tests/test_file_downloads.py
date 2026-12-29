"""Stored files are sent in pieces: what a download holds, for how long, and `Range`.

The first tests count what load cannot move (bytes read at once, connections held, bytes on the
wire); they run a real server on a file database, because the in-memory test client reads a
whole answer before it hands it over.
"""

from __future__ import annotations

import gzip
import os
import sqlite3
import time

import httpx
import pytest

from measure import ARRIVES
from slate import db as slate_db
from slate.api import uploads
from test_db_pool import _item, server  # noqa: F401 (a fixture)

API = "/api/v1"
PIECE = 64 * 1024
BIG = os.urandom(40 * PIECE + 123)  # more than a socket and its buffers swallow at once


@pytest.fixture
def small_pieces(monkeypatch):
    """Pieces of 64 KB, and the size of each read made."""
    read: list[int] = []
    real = slate_db.read_blob

    def counted(column, key, start, size):
        read.append(size)
        return real(column, key, start, size)

    monkeypatch.setattr(uploads, "PIECE_BYTES", PIECE)
    monkeypatch.setattr(slate_db, "read_blob", counted)
    return read


def _attach(base, h, item_id, data, name="big.bin") -> str:
    r = httpx.post(
        f"{base}{API}/items/{item_id}/attachments",
        params={"filename": name},
        content=data,
        headers=h,
        timeout=30,
    )
    assert r.status_code == 201, r.text
    return f"{API}/attachments/{r.json()['id']}"


@pytest.fixture
def stored(client, alex, todo):
    """The three kinds of stored file. Returns a function that uploads and gives the URL."""
    item = client.post(f"{API}/items", json={"list_id": todo["id"], "title": "T"}, headers=alex)
    page = client.post(f"{API}/docs", json={"title": "N", "list_id": todo["id"]}, headers=alex)

    def up(kind, data, name="a.bin", ctype="application/octet-stream"):
        where = {
            "attachment": f"/items/{item.json()['id']}/attachments",
            "doc": f"/docs/{page.json()['id']}/files",
            "chat": "/channels/general/files",
        }[kind]
        r = client.post(
            API + where,
            params={"filename": name},
            content=data,
            headers={**alex, "Content-Type": ctype},
        )
        assert r.status_code == 201, r.text
        serve = {"attachment": "attachments", "doc": "doc-files", "chat": "message-files"}[kind]
        return f"{API}/{serve}/{r.json()['id']}"

    return up


KINDS = ["attachment", "doc", "chat"]


def test_slow_readers_hold_no_connection_and_no_snapshot(server, small_pieces, tmp_path):  # noqa: F811
    base, h, engine = server
    item_id = _item(base, h)
    url = base + _attach(base, h, item_id, BIG * 4)
    whole = len(BIG) * 4
    with httpx.Client(headers=h, timeout=30) as c:
        streams = [c.stream("GET", url) for _ in range(10)]
        bodies = [s.__enter__() for s in streams]
        try:
            readers = [b.iter_raw(PIECE) for b in bodies]
            got = [next(r) for r in readers]
            deadline = time.monotonic() + ARRIVES
            before = -1
            while engine.pool.checkedout() or before != len(small_pieces):
                assert time.monotonic() < deadline, engine.pool.status()
                before = len(small_pieces)
                time.sleep(0.2)
            assert max(small_pieces) <= PIECE
            assert sum(small_pieces) < 10 * whole / 2, "read ahead of the clients"
            # Others write, and the log can be folded back in: no reader pins an old snapshot.
            _attach(base, h, item_id, b"x")
            with sqlite3.connect(tmp_path / "pool.db", timeout=ARRIVES) as conn:
                busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            conn.close()
            assert busy == 0
            for first, rest in zip(got, readers, strict=True):
                assert first + b"".join(rest) == BIG * 4
        finally:
            for s in streams:
                s.__exit__(None, None, None)


def test_a_file_deleted_mid_download_never_ends_as_if_it_were_whole(server, small_pieces):  # noqa: F811
    """Its place in the table goes to the next upload, whose bytes must not follow either."""
    base, h, _ = server
    item_id = _item(base, h)
    for name in ("big.bin", "big.txt"):  # as it is, and through gzip
        old = _attach(base, h, item_id, BIG * 4, name)
        got = b""
        with (
            httpx.Client(headers=h, timeout=30) as c,
            pytest.raises(httpx.RemoteProtocolError),
            c.stream("GET", base + old) as r,
        ):
            chunks = r.iter_raw(1024)
            next(chunks)
            assert httpx.delete(base + old, headers=h).status_code == 204
            _attach(base, h, item_id, b"\0" * len(BIG) * 4, name)
            for chunk in chunks:
                got += chunk
        assert b"\0" * 1024 not in got


@pytest.mark.parametrize("kind", KINDS)
def test_every_stored_file_is_read_in_pieces(client, alex, stored, small_pieces, kind):
    url = stored(kind, BIG)
    r = client.get(url, headers=alex)
    assert r.content == BIG and r.headers["content-length"] == str(len(BIG))
    assert sum(small_pieces) == len(BIG) and max(small_pieces) == PIECE


@pytest.mark.parametrize("kind", KINDS)
def test_headers_are_the_ones_every_file_has(client, alex, stored, small_pieces, kind):
    for data in (b"x", BIG):  # in one piece, and in many
        r = client.get(stored(kind, data, 'a"é.pdf', "application/pdf"), headers=alex)
        assert r.status_code == 200 and r.content == data
        assert r.headers["content-type"] == "application/pdf"
        assert r.headers["content-disposition"] == "inline; filename*=UTF-8''a_%C3%A9.pdf"
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-security-policy"] == uploads.CSP
        assert r.headers["accept-ranges"] == "bytes"
        assert "etag" not in r.headers


@pytest.mark.parametrize("kind", KINDS)
def test_a_range_is_answered_with_that_part(client, alex, stored, small_pieces, kind):
    url, size = stored(kind, BIG, "a.txt", "text/plain"), len(BIG)
    for asked, start, end in [
        ("bytes=0-1023", 0, 1024),
        ("bytes=100-", 100, size),
        ("bytes=-50", size - 50, size),
        (f"bytes=-{size * 2}", 0, size),
        (f"bytes=5-{size * 2}", 5, size),
        (f"bytes={PIECE - 1}-{PIECE * 3}", PIECE - 1, PIECE * 3 + 1),
        (f"Bytes = {size - 1}-", size - 1, size),
    ]:
        small_pieces.clear()
        r = client.get(url, headers={**alex, "Range": asked})
        assert r.status_code == 206 and r.content == BIG[start:end], asked
        assert r.headers["content-range"] == f"bytes {start}-{end - 1}/{size}"
        assert r.headers["content-length"] == str(end - start)
        assert "content-encoding" not in r.headers
        assert r.headers["cache-control"] == "no-store"
        assert sum(small_pieces) == end - start


@pytest.mark.parametrize("asked", ["bytes=10-", "bytes=10-12", "bytes=-0"])
def test_a_range_past_the_end_is_refused(client, alex, stored, asked):
    r = client.get(stored("attachment", b"0123456789"), headers={**alex, "Range": asked})
    assert r.status_code == 416 and r.headers["content-range"] == "bytes */10"
    assert r.json() == {"detail": "the file has 10 bytes"}


@pytest.mark.parametrize(
    "asked", ["bytes=0-1,4-5", "bytes=5-2", "bytes=-", "bytes=a-b", "items=0-1", "0-1"]
)
def test_a_range_not_understood_gets_the_whole_file(client, alex, stored, asked):
    r = client.get(stored("attachment", b"0123456789"), headers={**alex, "Range": asked})
    assert r.status_code == 200 and r.content == b"0123456789"


def test_a_conditional_range_gets_the_whole_file(client, alex, stored):
    """No answer carries a validator, so `If-Range` can never match one."""
    h = {**alex, "Range": "bytes=0-1", "If-Range": '"x"'}
    r = client.get(stored("attachment", b"0123456789"), headers=h)
    assert r.status_code == 200 and r.content == b"0123456789"


def test_a_range_needs_the_same_access(client, alex, stored, make_account):
    url = stored("chat", b"0123456789")  # not sent yet: its uploader's alone
    _, other = make_account("other-agent")
    part = {"Range": "bytes=0-1"}
    assert client.get(url, headers=part).status_code == 401
    assert client.get(url, headers={**other, **part}).status_code == 404
    assert client.get(url, headers={**alex, **part}).status_code == 206


@pytest.mark.parametrize(
    ("name", "ctype", "packs"),
    [
        ("a.pdf", "application/pdf", False),
        ("a.png", "image/png", False),
        ("a.zip", "application/zip", False),
        ("a.bin", "application/octet-stream", False),
        ("a.txt", "text/plain", True),
        ("a.csv", "text/csv", True),
        ("a.json", "application/json", True),
        ("a.html", "text/html", True),
    ],
)
def test_only_text_is_compressed_on_the_way(client, alex, stored, small_pieces, name, ctype, packs):
    h = {**alex, "Accept-Encoding": "gzip"}
    for size in (5000, 5 * PIECE):  # in one piece, and in many
        url = stored("attachment", b"a" * size, name, ctype)
        for download in (False, True):
            with client.stream("GET", url, params={"download": download}, headers=h) as r:
                raw = b"".join(r.iter_raw())
            assert r.headers.get("content-encoding") == ("gzip" if packs else None)
            if packs:
                assert len(raw) < size / 20 and gzip.decompress(raw) == b"a" * size
            else:
                assert raw == b"a" * size and r.headers["content-length"] == str(size)
