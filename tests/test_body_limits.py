"""Request bodies have one size cap for the whole app, counted while the body is read (a chunked
body carries no length), and the long text fields have their own limits. The cap is sized so the
documented 25 MB upload still fits as base64 JSON."""

from __future__ import annotations

import base64
import json
import math

import pytest

from conftest import API
from slate.api import schemas, uploads
from slate.service import attachments as attachments_svc


def _chunks(total: int, size: int = 64 * 1024):
    sent = 0
    while sent < total:
        n = min(size, total - sent)
        yield b" " * n
        sent += n


@pytest.fixture
def small_cap(monkeypatch):
    monkeypatch.setattr(uploads, "MAX_JSON_BYTES", 64 * 1024)
    return 64 * 1024


@pytest.fixture
def item(client, alex, todo) -> dict:
    r = client.post(f"{API}/items", json={"list_id": todo["id"], "title": "Spec"}, headers=alex)
    assert r.status_code == 201, r.text
    return r.json()


def test_a_declared_body_over_the_cap_is_refused_before_it_is_read(client, alex, todo, small_cap):
    body = json.dumps({"list_id": todo["id"], "title": "x", "body_md": "a" * small_cap})
    r = client.post(
        f"{API}/items", content=body, headers={**alex, "Content-Type": "application/json"}
    )
    assert r.status_code == 413, r.text
    assert "larger than" in r.json()["detail"]
    assert client.get(f"{API}/items", headers=alex).json() == []


def test_a_chunked_body_over_the_cap_is_refused_while_it_streams(client, alex, small_cap):
    r = client.post(
        f"{API}/items",
        content=_chunks(small_cap * 4),
        headers={**alex, "Content-Type": "application/json"},
    )
    assert "content-length" not in {k.lower() for k in r.request.headers}
    assert r.status_code == 413, r.text


def test_a_chunked_body_under_the_cap_is_read_as_usual(client, alex, todo, small_cap):
    body = b'{"list_id": "%s", "title": "chunked"}' % todo["id"].encode()
    r = client.post(
        f"{API}/items",
        content=(body[i : i + 7] for i in range(0, len(body), 7)),
        headers={**alex, "Content-Type": "application/json"},
    )
    assert r.status_code == 201, r.text


def test_the_cap_leaves_room_for_a_25_mb_file_as_base64_json():
    encoded = math.ceil(attachments_svc.MAX_BYTES / 3) * 4
    assert encoded + 64 * 1024 < uploads.MAX_REQUEST_BYTES
    assert encoded == uploads.BASE64_MAX_CHARS


def test_a_25_mb_base64_upload_still_works(client, alex, item):
    data = b"\x00" * attachments_svc.MAX_BYTES
    r = client.post(
        f"{API}/items/{item['id']}/attachments/base64",
        json={"filename": "big.bin", "content_base64": base64.b64encode(data).decode()},
        headers=alex,
    )
    assert r.status_code == 201, r.text


def test_a_25_mb_raw_upload_still_works(client, alex, item):
    r = client.post(
        f"{API}/items/{item['id']}/attachments",
        params={"filename": "big.bin"},
        content=b"\x00" * attachments_svc.MAX_BYTES,
        headers={**alex, "Content-Type": "application/octet-stream"},
    )
    assert r.status_code == 201, r.text


def test_base64_over_the_decoded_cap_is_refused_by_length(client, alex, item):
    r = client.post(
        f"{API}/items/{item['id']}/attachments/base64",
        json={"filename": "big.bin", "content_base64": "A" * (uploads.BASE64_MAX_CHARS + 4)},
        headers=alex,
    )
    assert r.status_code == 422, r.text


def test_a_task_body_over_its_limit_is_refused(client, alex, todo, item):
    long = "a" * (schemas.ITEM_BODY_MAX + 1)
    r = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "t", "body_md": long}, headers=alex
    )
    assert r.status_code == 422
    r = client.patch(f"{API}/items/{item['id']}", json={"acceptance_md": long}, headers=alex)
    assert r.status_code == 422
    ok = "a" * schemas.ITEM_BODY_MAX
    r = client.patch(f"{API}/items/{item['id']}", json={"body_md": ok}, headers=alex)
    assert r.status_code == 200, r.text


def test_a_comment_over_its_limit_is_refused(client, alex, item):
    url = f"{API}/items/{item['id']}/comments"
    long = "a" * (schemas.COMMENT_MAX + 1)
    assert client.post(url, json={"body_md": long}, headers=alex).status_code == 422
    r = client.post(url, json={"body_md": "a" * schemas.COMMENT_MAX}, headers=alex)
    assert r.status_code == 201, r.text
    edit = client.patch(f"{API}/comments/{r.json()['id']}", json={"body_md": long}, headers=alex)
    assert edit.status_code == 422


def test_a_split_into_too_many_children_is_refused(client, alex, item):
    url = f"{API}/items/{item['id']}/split"
    many = [{"title": f"c{i}"} for i in range(schemas.SPLIT_MAX + 1)]
    assert client.post(url, json={"children": many}, headers=alex).status_code == 422
    r = client.post(url, json={"children": many[: schemas.SPLIT_MAX]}, headers=alex)
    assert r.status_code == 201, r.text


def test_a_page_body_over_its_limit_is_refused(client, alex):
    long = "a" * (schemas.PAGE_BODY_MAX + 1)
    r = client.post(f"{API}/docs", json={"title": "N", "body_md": long}, headers=alex)
    assert r.status_code == 422
    page = client.post(f"{API}/docs", json={"title": "N"}, headers=alex).json()
    r = client.patch(f"{API}/docs/{page['id']}", json={"append_md": long}, headers=alex)
    assert r.status_code == 422


def test_a_body_without_a_credential_is_refused_past_a_small_cap(client, alex):
    big = json.dumps({"handle": "x", "display_name": "y" * (100 * 1024)})
    malformed_big = b'{"pad":"' + b"A" * (100 * 1024)
    paths = ("/bootstrap", "/invitations/accept", "/connections/exchange", "/items")
    for path in paths:
        r = client.post(f"{API}{path}", content=big, headers={"Content-Type": "application/json"})
        assert r.status_code == 413, (path, r.status_code)
    # Dummy or malformed credentials must not lift the 64 KiB cap (and malformed JSON must be
    # refused with 413 before FastAPI buffers or parses it).
    api_token = alex["Authorization"].split(" ")[1]
    forged_headers = (
        {"Authorization": "x"},
        {"Authorization": "Bearer invalid"},
        {"Cookie": "slate_session=invalid"},
        {"Cookie": f"other_slate_session={api_token}"},
        # API tokens are not browser sessions and must not lift the cap via Cookie.
        {"Cookie": f"slate_session={api_token}"},
        # Well-formed token format that does not exist in the database.
        {"Authorization": "Bearer slate_000000000000_aaaaaaaaaaaaaaaaaaaaaaaa"},
    )
    for path in paths:
        for hdr in forged_headers:
            r = client.post(
                f"{API}{path}",
                content=malformed_big,
                headers={"Content-Type": "application/json", **hdr},
            )
            assert r.status_code == 413, (path, hdr, r.status_code)
            detail = r.json()["detail"]
            assert "larger than" in detail
            assert "token" not in detail.lower()
            assert "revoked" not in detail.lower()


def test_chunked_oversized_body_with_invalid_credential_stops_at_anonymous_cap(client):
    import asyncio

    for hdr in (
        {},
        {"Authorization": "x"},
        {"Authorization": "Bearer invalid"},
        {"Cookie": "slate_session=invalid"},
    ):
        r = client.post(
            f"{API}/items",
            content=_chunks(128 * 1024, size=16 * 1024),
            headers={"Content-Type": "application/json", **hdr},
        )
        assert "content-length" not in {k.lower() for k in r.request.headers}
        assert r.status_code == 413, (hdr, r.status_code)

    # At the ASGI layer, verify streaming stops as soon as received bytes exceed 64 KiB.
    async def check_asgi_stream(raw_headers: list[tuple[bytes, bytes]]) -> tuple[int, int]:
        chunk_size = 16 * 1024
        reads = 0
        sent: list[dict] = []

        async def downstream(scope, receive, send):
            while True:
                msg = await receive()
                if not msg.get("more_body", False):
                    break

        async def receive():
            nonlocal reads
            reads += 1
            return {
                "type": "http.request",
                "body": b"A" * chunk_size,
                "more_body": reads < 16,
            }

        async def send(message):
            sent.append(message)

        middleware = uploads.BodyLimit(downstream)
        scope = {"type": "http", "headers": raw_headers}
        await middleware(scope, receive, send)
        return sent[0]["status"], reads * chunk_size

    for raw_headers in (
        [],
        [(b"authorization", b"x")],
        [(b"authorization", b"Bearer invalid")],
        [(b"cookie", b"slate_session=invalid")],
    ):
        status, read_bytes = asyncio.run(check_asgi_stream(raw_headers))
        assert status == 413
        assert read_bytes == uploads.MAX_ANONYMOUS_BYTES + 16 * 1024


def test_revoked_token_cannot_lift_body_limit(client, alex, make_account):
    acct, headers = make_account("revoked-agent", ("write",))
    tokens = client.get(f"{API}/accounts/{acct['id']}/tokens", headers=alex).json()
    assert client.delete(f"{API}/tokens/{tokens[0]['id']}", headers=alex).status_code == 204
    big = b'{"pad":"' + b"A" * (100 * 1024)
    r = client.post(
        f"{API}/items",
        content=big,
        headers={"Content-Type": "application/json", **headers},
    )
    assert r.status_code == 413, r.text


def test_small_requests_and_malformed_tokens_skip_bodylimit_db_lookups(client, monkeypatch):
    from slate.api import auth

    calls: list[tuple[str, bool]] = []
    real_verify = auth.verify_credential

    def spy(token: str, *, cookie: bool = False) -> str | None:
        calls.append((token, cookie))
        return real_verify(token, cookie=cookie)

    monkeypatch.setattr(auth, "verify_credential", spy)

    # Small request (<= 64 KiB) with invalid credential still gets 401 and skips BodyLimit DB.
    r = client.post(
        f"{API}/items",
        json={"title": "small"},
        headers={"Authorization": "Bearer slate_000000000000_aaaaaaaaaaaaaaaaaaaaaaaa"},
    )
    assert r.status_code == 401
    assert calls == []

    # Oversized request with malformed token is rejected in memory without touching DB.
    r = client.post(
        f"{API}/items",
        content=b"A" * (100 * 1024),
        headers={"Content-Type": "application/json", "Authorization": "Bearer invalid"},
    )
    assert r.status_code == 413
    assert calls == []

    # Oversized request with well-formed unknown token checks DB once and returns 413.
    r = client.post(
        f"{API}/items",
        content=b"A" * (100 * 1024),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer slate_000000000000_aaaaaaaaaaaaaaaaaaaaaaaa",
        },
    )
    assert r.status_code == 413
    assert len(calls) == 1


def test_valid_browser_session_cookie_lifts_body_limit_without_touching_token(
    client, alex, todo, item, monkeypatch
):
    from slate.service import accounts as accounts_svc
    from test_collaboration import BROWSER, accept, invite

    invitation = invite(client, alex, todo)
    assert accept(client, invitation).status_code == 200
    cookie = client.cookies.get("slate_session")
    assert cookie

    # Verify BodyLimit authenticates with touch=False and never calls touch_token.
    real_auth = accounts_svc.authenticate
    auth_calls: list[tuple[bool, bool]] = []

    def spy_auth(session, token, *, cookie=False, touch=True):
        auth_calls.append((cookie, touch))
        return real_auth(session, token, cookie=cookie, touch=touch)

    monkeypatch.setattr(accounts_svc, "authenticate", spy_auth)

    # A > 64 KiB upload authenticated via browser session cookie succeeds (201).
    r = client.post(
        f"{API}/items/{item['id']}/attachments",
        params={"filename": "cookie-upload.bin"},
        content=b"\x00" * (100 * 1024),
        headers={
            **BROWSER,
            "Content-Type": "application/octet-stream",
            "Cookie": f"slate_session={cookie}",
        },
    )
    assert r.status_code == 201, r.text
    # BodyLimit checked the cookie with touch=False before auth.require ran.
    assert len(auth_calls) == 2
    assert auth_calls[0] == (True, False)


def test_storage_per_account_is_limited_for_members(client, alex, todo, make_account, monkeypatch):
    from slate.settings import settings

    monkeypatch.setattr(settings, "storage_per_account_bytes", 1000)
    _, member = make_account("sam", ("write",), kind="person")
    item = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "Files"}, headers=member
    ).json()
    upload = f"{API}/items/{item['id']}/attachments"

    def put(name: str, headers: dict) -> object:
        return client.post(
            upload,
            params={"filename": name},
            content=b"x" * 600,
            headers={**headers, "Content-Type": "text/plain"},
        )

    ok = put("a.txt", member)
    assert ok.status_code == 201, ok.text
    over = put("b.txt", member)
    assert over.status_code == 422 and "storage limit" in over.text
    # The owner is not limited.
    mine = put("c.txt", alex)
    assert mine.status_code == 201
