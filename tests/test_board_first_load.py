"""The board's first load asks for open tasks and names the fields it wants. A name the server
does not know would refuse the whole board (422); one left out would be missing from every card."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import event

from conftest import API
from slate.api.schemas import ItemOut
from slate.db import engine
from slate.service import item_cache

LOAD = Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "board" / "load.svelte.ts"


def _fields() -> list[str]:
    source = LOAD.read_text(encoding="utf-8")
    assert "`${OPEN_ITEMS},has_body`" in source  # asked for beside them
    block = source[source.index("const FIRST_FIELDS") :]
    return re.findall(r"^  (\w+): true,$", block[: block.index("\n};")], re.M)


def test_the_first_load_is_every_open_task_whole_but_for_its_description(client, alex, todo):
    fields = _fields()
    assert set(fields) == set(ItemOut.model_fields) - {"body_md"}
    for title in ("Fix gutter", "Paint fence"):
        body = {"list_id": todo["id"], "title": title, "body_md": "Bring the long ladder"}
        made = client.post(f"{API}/items", json=body, headers=alex).json()
    client.patch(f"{API}/items/{made['id']}", json={"status": "Done"}, headers=alex)

    whole = client.get(f"{API}/items", headers=alex).json()
    first = client.get(
        f"{API}/items", params={"closed": "false", "fields": ",".join(fields)}, headers=alex
    )
    assert first.status_code == 200, first.text
    still_open = [i for i in whole if (i["status"] or {}).get("kind") not in ("done", "cancelled")]
    assert 0 < len(still_open) < len(whole)
    assert first.json() == [{k: v for k, v in i.items() if k != "body_md"} for i in still_open]


def _marks(client, headers, **params):
    params = {"fields": "id,has_body", **params}
    answer = client.get(f"{API}/items", params=params, headers=headers)
    assert answer.status_code == 200, answer.text
    return {i["id"]: i["has_body"] for i in answer.json()}


def test_has_body_says_which_tasks_have_a_description_and_follows_edits(client, alex, todo):
    def make(body):
        task = {"list_id": todo["id"], "title": "Fix gutter", "body_md": body}
        return client.post(f"{API}/items", json=task, headers=alex).json()["id"]

    full, empty, blank = make("Bring the long ladder"), make(""), make(" \n\t ")
    assert _marks(client, alex) == {full: True, empty: False, blank: False}
    client.patch(f"{API}/items/{full}", json={"body_md": ""}, headers=alex)
    client.patch(f"{API}/items/{empty}", json={"body_md": "Two coats"}, headers=alex)
    assert _marks(client, alex, closed="false") == {full: False, empty: True, blank: False}
    # A reader held to some lists has its cards built apart from the shared cache.
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    limit = {"scopes": ["read"], "label": "one list", "limit": {"list_ids": [todo["id"]]}}
    token = client.post(f"{API}/accounts/{me}/tokens", json=limit, headers=alex).json()["token"]
    assert _marks(client, {"Authorization": f"Bearer {token}"}) == _marks(client, alex)


def test_has_body_reads_nothing_more_than_the_other_fields(client, alex, todo, monkeypatch):
    monkeypatch.setattr(item_cache, "VERIFY", False)  # its check reads every task
    for n in range(3):
        task = {"list_id": todo["id"], "title": f"Task {n}", "body_md": "Two coats"}
        client.post(f"{API}/items", json=task, headers=alex)
    client.get(f"{API}/items", headers=alex)  # the cards are in the item cache
    ran: list[str] = []

    def note(_conn, _cursor, statement, *_):
        ran.append(statement)

    def read(fields):
        ran.clear()
        assert client.get(f"{API}/items", params={"fields": fields}, headers=alex).is_success
        return list(ran)

    event.listen(engine, "before_cursor_execute", note)
    try:
        with_mark, without = read("id,title,has_body"), read("id,title,due_at")
    finally:
        event.remove(engine, "before_cursor_execute", note)
    assert with_mark == without
    assert not any("body_md" in statement for statement in with_mark)


def test_has_body_comes_only_when_asked_for_on_the_task_list(client, alex, todo):
    task = {"list_id": todo["id"], "title": "Fix gutter", "body_md": "Bring the long ladder"}
    made = client.post(f"{API}/items", json=task, headers=alex).json()
    detail = client.get(f"{API}/items/{made['id']}", headers=alex).json()
    [listed] = client.get(f"{API}/items", headers=alex).json()
    [trimmed] = client.get(f"{API}/items", params={"fields": "title"}, headers=alex).json()
    assert not any("has_body" in read for read in (made, detail, listed, trimmed))
    for path in ("checkin", "today"):
        refused = client.get(f"{API}/{path}", params={"fields": "has_body"}, headers=alex)
        assert refused.status_code == 422, path
