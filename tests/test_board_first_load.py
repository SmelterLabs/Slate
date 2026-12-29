"""The board's first load asks for open tasks and names the fields it wants. A name the server
does not know would refuse the whole board (422); one left out would be missing from every card."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import API
from slate.api.schemas import ItemOut

LOAD = Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "board" / "load.svelte.ts"


def _fields() -> list[str]:
    source = LOAD.read_text(encoding="utf-8")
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
