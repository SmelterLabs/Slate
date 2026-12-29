"""Asking one list for a tag costs what that list holds, not what the workspace holds."""

from __future__ import annotations

from sqlalchemy import insert

from conftest import API
from measure import steps
from slate.ids import new_id
from slate.models import Item, ItemAssignee, ItemTag, Source, utcnow
from slate.service import accounts, lists, sections, tags
from slate.service.core import Actor, apply_change


def test_a_list_and_tag_query_does_not_read_the_other_lists(client, db):
    account, _, token = accounts.bootstrap(db, handle="alex", display_name="Alex")
    actor = Actor(account_id=account.id, source=Source.system)
    section = sections.create_section(db, actor, name="Personal", audience="personal")
    asked, *others = [
        lists.create_list(db, actor, section_id=section.id, name=f"List {n}") for n in range(5)
    ]
    all_tags = tags.ensure_tags(db, actor, [f"tag{n}" for n in range(15)])

    def fill(into: list, items: int) -> None:
        now = utcnow()
        rows = [
            {
                "id": new_id(),
                "list_id": into[n % len(into)].id,
                "kind": "task",
                "title": f"Item {n}",
                "body_md": "",
                "status_id": into[n % len(into)].default_status_id,
                "position": n,
                "created_by": account.id,
                "created_at": now,
                "updated_at": now,
            }
            for n in range(items)
        ]
        ids = [row["id"] for row in rows]
        with apply_change(db, actor) as cx:
            db.execute(insert(Item), rows)
            db.execute(
                insert(ItemTag),
                [{"item_id": i, "tag_id": all_tags[n % 15].id} for n, i in enumerate(ids)],
            )
            db.execute(
                insert(ItemAssignee), [{"item_id": i, "account_id": account.id} for i in ids]
            )
            cx.record("test.seeded", after={"items": items})

    def ask() -> int:
        r = client.get(
            f"{API}/items",
            params={"list_id": asked.id, "tag": "tag7"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200, r.text
        return len(r.json())

    fill([asked], 1500)
    fill(others, 500)
    assert ask() == 100  # the item cache holds them from here on
    found, few = steps(db, ask)
    fill(others, 8000)
    assert ask() == found
    found, many = steps(db, ask)
    assert found == 100
    assert many < few * 1.5, f"{few} -> {many}"
