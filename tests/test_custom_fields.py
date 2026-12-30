"""List-scoped custom fields: CRUD, strict type validation, item move cleanup, event logging,
item cache invalidation, and access/guest boundaries."""

from __future__ import annotations

import math

import pytest
from sqlalchemy import select

from conftest import API
from slate.db import SessionLocal
from slate.models import (
    Account,
    CustomFieldType,
    Event,
    ItemCustomFieldValue,
    ListCustomField,
    Role,
    ShareLevel,
    Source,
)
from slate.service import access, accounts, custom_fields, items, lists, permissions, sections
from slate.service.core import Actor, WriteOutsideChange, apply_change
from slate.service.errors import Conflict, Forbidden, Invalid, NotFound


def _setup(db):
    owner, _, _ = accounts.bootstrap(db, handle="alex", display_name="Alex", seed_starter=False)
    actor = Actor(owner.id, Source.api, session_ref="cf-test")
    sec = sections.create_section(db, actor, name="Work", audience="work")
    lst_a = lists.create_list(db, actor, section_id=sec.id, name="Alpha")
    lst_b = lists.create_list(db, actor, section_id=sec.id, name="Beta")
    return owner, actor, sec, lst_a, lst_b


def test_custom_field_crud_and_reorder(db):
    _, actor, sec, lst_a, _ = _setup(db)

    text_f = custom_fields.create_field(db, actor, lst_a.id, name="Client", field_type="text")
    drop_f = custom_fields.create_field(
        db, actor, lst_a.id, name="Size", field_type="dropdown", options=["S", "M", "L"]
    )
    num_f = custom_fields.create_field(db, actor, lst_a.id, name="Budget", field_type="number")
    chk_f = custom_fields.create_field(db, actor, lst_a.id, name="Approved", field_type="checkbox")

    fields = custom_fields.list_fields(db, lst_a.id)
    assert [f.id for f in fields] == [text_f.id, drop_f.id, num_f.id, chk_f.id]
    assert [f.position for f in fields] == [0, 1, 2, 3]
    assert [f.field_type for f in fields] == [
        CustomFieldType.text,
        CustomFieldType.dropdown,
        CustomFieldType.number,
        CustomFieldType.checkbox,
    ]
    assert drop_f.options_json == ["S", "M", "L"]
    assert text_f.options_json is None

    # Update name and dropdown options
    updated = custom_fields.update_field(
        db, actor, drop_f.id, name="T-Shirt Size", options=["XS", "S", "M", "L", "XL"]
    )
    assert updated.name == "T-Shirt Size"
    assert updated.options_json == ["XS", "S", "M", "L", "XL"]

    # No-op update writes no event
    count_before = len(list(db.scalars(select(Event))))
    custom_fields.update_field(db, actor, updated.id, name="T-Shirt Size")
    assert len(list(db.scalars(select(Event)))) == count_before

    # Reorder fields
    reordered = custom_fields.reorder_fields(
        db, actor, lst_a.id, [chk_f.id, num_f.id, drop_f.id, text_f.id]
    )
    assert [f.id for f in reordered] == [chk_f.id, num_f.id, drop_f.id, text_f.id]
    assert [f.position for f in reordered] == [0, 1, 2, 3]
    assert [f.id for f in custom_fields.list_fields(db, lst_a.id)] == [
        chk_f.id,
        num_f.id,
        drop_f.id,
        text_f.id,
    ]

    # Delete field
    custom_fields.delete_field(db, actor, num_f.id)
    assert [f.id for f in custom_fields.list_fields(db, lst_a.id)] == [
        chk_f.id,
        drop_f.id,
        text_f.id,
    ]
    with pytest.raises(NotFound):
        custom_fields.get_field(db, num_f.id)

    # Drawer lists cannot hold task custom fields
    drawer = lists.create_list(db, actor, section_id=sec.id, name="Docs", kind="drawer")
    with pytest.raises(Invalid):
        custom_fields.create_field(db, actor, drawer.id, name="Note", field_type="text")


def test_custom_field_definition_validation(db):
    _, actor, _, lst_a, _ = _setup(db)

    with pytest.raises(Invalid):
        custom_fields.create_field(db, actor, lst_a.id, name="   ", field_type="text")
    with pytest.raises(Invalid):
        custom_fields.create_field(db, actor, lst_a.id, name="X" * 101, field_type="text")
    with pytest.raises(Invalid):
        custom_fields.create_field(db, actor, lst_a.id, name="Bad", field_type="date")
    with pytest.raises(Invalid):
        custom_fields.create_field(
            db, actor, lst_a.id, name="Note", field_type="text", options=["a"]
        )
    with pytest.raises(Invalid):
        custom_fields.create_field(db, actor, lst_a.id, name="Pick", field_type="dropdown")
    with pytest.raises(Invalid):
        custom_fields.create_field(
            db, actor, lst_a.id, name="Pick", field_type="dropdown", options=[]
        )
    with pytest.raises(Invalid):
        custom_fields.create_field(
            db, actor, lst_a.id, name="Pick", field_type="dropdown", options=["A", "a"]
        )
    with pytest.raises(Invalid):
        custom_fields.create_field(
            db, actor, lst_a.id, name="Pick", field_type="dropdown", options=[" "]
        )

    f1 = custom_fields.create_field(db, actor, lst_a.id, name="Owner Note", field_type="text")
    f2 = custom_fields.create_field(db, actor, lst_a.id, name="Count", field_type="number")
    with pytest.raises(Conflict):
        custom_fields.create_field(db, actor, lst_a.id, name="owner note", field_type="number")
    with pytest.raises(Conflict):
        custom_fields.update_field(db, actor, f2.id, name="OWNER NOTE")
    with pytest.raises(Invalid):
        custom_fields.update_field(db, actor, f1.id, options=["a"])
    with pytest.raises(Invalid):
        custom_fields.reorder_fields(db, actor, lst_a.id, [f1.id])
    with pytest.raises(Invalid):
        custom_fields.reorder_fields(db, actor, lst_a.id, [f1.id, f1.id])


def test_item_value_strict_type_validation_and_clearing(db):
    _, actor, _, lst_a, lst_b = _setup(db)
    text_f = custom_fields.create_field(db, actor, lst_a.id, name="Note", field_type="text")
    drop_f = custom_fields.create_field(
        db, actor, lst_a.id, name="Tier", field_type="dropdown", options=["Gold", "Silver"]
    )
    num_f = custom_fields.create_field(db, actor, lst_a.id, name="Hours", field_type="number")
    chk_f = custom_fields.create_field(db, actor, lst_a.id, name="Verified", field_type="checkbox")
    other_f = custom_fields.create_field(db, actor, lst_b.id, name="Other", field_type="text")

    card = items.create_item(db, actor, list_id=lst_a.id, title="Ship release")
    assert custom_fields.item_values(db, card.id) == {}

    # Valid values of all 4 types
    vals = custom_fields.set_item_values(
        db,
        actor,
        card.id,
        {text_f.id: "Q4 launch", drop_f.id: "Gold", num_f.id: 12.5, chk_f.id: True},
    )
    assert vals == {text_f.id: "Q4 launch", drop_f.id: "Gold", num_f.id: 12.5, chk_f.id: True}

    # Strict type rejections
    for bad in (123, True, ["x"], {"a": 1}, "x" * (custom_fields.TEXT_VALUE_MAX + 1)):
        with pytest.raises(Invalid):
            custom_fields.set_item_value(db, actor, card.id, text_f.id, bad)
    for bad in ("Bronze", "gold", 1, True):
        with pytest.raises(Invalid):
            custom_fields.set_item_value(db, actor, card.id, drop_f.id, bad)
    for bad in (True, False, "12", math.nan, math.inf, -math.inf, [1]):
        with pytest.raises(Invalid):
            custom_fields.set_item_value(db, actor, card.id, num_f.id, bad)
    for bad in (0, 1, "true", "false", []):
        with pytest.raises(Invalid):
            custom_fields.set_item_value(db, actor, card.id, chk_f.id, bad)

    # Cross-list field rejected
    with pytest.raises(Invalid):
        custom_fields.set_item_value(db, actor, card.id, other_f.id, "nope")

    # All-or-nothing validation: a bad field in a batch leaves other fields unchanged
    with pytest.raises(Invalid):
        custom_fields.set_item_values(db, actor, card.id, {text_f.id: "Changed", num_f.id: True})
    assert custom_fields.item_values(db, card.id)[text_f.id] == "Q4 launch"

    # Zero and False are accepted and distinct; setting same value writes no event
    custom_fields.set_item_values(db, actor, card.id, {num_f.id: 0, chk_f.id: False})
    assert custom_fields.item_values(db, card.id)[num_f.id] == 0
    assert custom_fields.item_values(db, card.id)[chk_f.id] is False

    ev_count = len(list(db.scalars(select(Event))))
    custom_fields.set_item_values(db, actor, card.id, {num_f.id: 0, chk_f.id: False})
    assert len(list(db.scalars(select(Event)))) == ev_count

    # Null clears a value by deleting the stored row
    after_clear = custom_fields.set_item_values(
        db, actor, card.id, {text_f.id: None, chk_f.id: None}
    )
    assert after_clear == {drop_f.id: "Gold", num_f.id: 0}
    assert db.get(ItemCustomFieldValue, (card.id, text_f.id)) is None
    assert db.get(ItemCustomFieldValue, (card.id, chk_f.id)) is None

    # Removing a dropdown option clears values that referenced it
    custom_fields.update_field(db, actor, drop_f.id, options=["Silver", "Bronze"])
    assert drop_f.id not in custom_fields.item_values(db, card.id)
    assert db.get(ItemCustomFieldValue, (card.id, drop_f.id)) is None

    # Deleting a field removes stored values
    custom_fields.delete_field(db, actor, num_f.id)
    assert custom_fields.item_values(db, card.id) == {}
    assert db.get(ItemCustomFieldValue, (card.id, num_f.id)) is None


def test_moving_item_to_another_list_cleans_up_stale_custom_field_values(db):
    _, actor, _, lst_a, lst_b = _setup(db)
    f_a1 = custom_fields.create_field(db, actor, lst_a.id, name="Code", field_type="text")
    f_a2 = custom_fields.create_field(db, actor, lst_a.id, name="Flag", field_type="checkbox")
    custom_fields.create_field(db, actor, lst_b.id, name="Dest", field_type="number")

    parent = items.create_item(db, actor, list_id=lst_a.id, title="Parent task")
    child = items.create_item(db, actor, parent_id=parent.id, title="Child task")
    custom_fields.set_item_values(db, actor, parent.id, {f_a1.id: "ABC", f_a2.id: True})
    custom_fields.set_item_value(db, actor, child.id, f_a1.id, "SUB")

    # Moving within the same list preserves values
    items.bulk_update(db, actor, [parent.id], {"list_id": lst_a.id})
    assert custom_fields.item_values(db, parent.id) == {f_a1.id: "ABC", f_a2.id: True}

    # Moving to another list cleans up both parent and subtask values and records events
    items.bulk_update(db, actor, [parent.id], {"list_id": lst_b.id})
    assert custom_fields.item_values(db, parent.id) == {}
    assert custom_fields.item_values(db, child.id) == {}
    remaining = list(
        db.scalars(
            select(ItemCustomFieldValue).where(
                ItemCustomFieldValue.item_id.in_([parent.id, child.id])
            )
        )
    )
    assert remaining == []

    clear_events = list(
        db.scalars(
            select(Event)
            .where(
                Event.type == "item.custom_field_updated",
                Event.item_id.in_([parent.id, child.id]),
            )
            .order_by(Event.id)
        )
    )
    cleared = [
        (e.item_id, e.field, e.before_json, e.after_json)
        for e in clear_events
        if e.after_json is None
    ]
    assert set(cleared) == {
        (parent.id, f_a1.id, "ABC", None),
        (parent.id, f_a2.id, True, None),
        (child.id, f_a1.id, "SUB", None),
    }


def test_events_and_apply_change_guard(db):
    owner, actor, _, lst_a, _ = _setup(db)
    card = items.create_item(db, actor, list_id=lst_a.id, title="Guarded")

    # Direct writes outside apply_change() are refused by the write guard
    db.add(
        ListCustomField(
            list_id=lst_a.id,
            name="Raw",
            field_type=CustomFieldType.text,
            position=0,
        )
    )
    with pytest.raises(WriteOutsideChange):
        db.flush()
    db.rollback()

    f1 = custom_fields.create_field(db, actor, lst_a.id, name="Tagline", field_type="text")
    f2 = custom_fields.create_field(db, actor, lst_a.id, name="Score", field_type="number")
    custom_fields.update_field(db, actor, f1.id, name="Summary")
    custom_fields.reorder_fields(db, actor, lst_a.id, [f2.id, f1.id])
    custom_fields.set_item_value(db, actor, card.id, f2.id, 7)
    custom_fields.delete_field(db, actor, f1.id)

    db.add(ItemCustomFieldValue(item_id=card.id, field_id=f2.id, value_json=9))
    with pytest.raises(WriteOutsideChange):
        db.flush()
    db.rollback()

    ev_rows = list(
        db.scalars(
            select(Event)
            .where(
                Event.type.in_(
                    [
                        "list.custom_field_created",
                        "list.custom_field_updated",
                        "list.custom_field_reordered",
                        "list.custom_field_deleted",
                        "item.custom_field_updated",
                    ]
                )
            )
            .order_by(Event.id)
        )
    )
    assert [e.type for e in ev_rows] == [
        "list.custom_field_created",
        "list.custom_field_created",
        "list.custom_field_updated",
        "list.custom_field_reordered",
        "item.custom_field_updated",
        "list.custom_field_deleted",
    ]
    assert all(e.actor_id == owner.id and e.session_ref == "cf-test" for e in ev_rows)
    assert ev_rows[0].subject_id == lst_a.id
    assert (
        ev_rows[4].item_id == card.id and ev_rows[4].field == f2.id and ev_rows[4].after_json == 7
    )


def test_list_and_item_payloads_and_item_cache_invalidation(client, alex, todo, db):
    owner_id = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    actor = Actor(owner_id, Source.api)

    f_text = custom_fields.create_field(db, actor, todo["id"], name="Region", field_type="text")
    f_drop = custom_fields.create_field(
        db, actor, todo["id"], name="Env", field_type="dropdown", options=["Prod", "Stage"]
    )
    card = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "Deploy"}, headers=alex
    ).json()

    # List payload includes custom_fields in position order
    got_list = client.get(f"{API}/lists/{todo['id']}", headers=alex).json()
    assert [
        (f["id"], f["name"], f["field_type"], f["options"]) for f in got_list["custom_fields"]
    ] == [
        (f_text.id, "Region", "text", None),
        (f_drop.id, "Env", "dropdown", ["Prod", "Stage"]),
    ]
    all_lists = client.get(f"{API}/lists", headers=alex).json()
    assert any(lst["id"] == todo["id"] and len(lst["custom_fields"]) == 2 for lst in all_lists)

    # Warm item cache first, then update custom fields and confirm cache invalidates
    listed = client.get(f"{API}/items", headers=alex).json()
    assert listed[0]["custom_fields"] == {}

    custom_fields.set_item_values(db, actor, card["id"], {f_text.id: "US-East", f_drop.id: "Prod"})
    listed2 = client.get(f"{API}/items", headers=alex).json()
    assert listed2[0]["custom_fields"] == {f_text.id: "US-East", f_drop.id: "Prod"}

    projected = client.get(f"{API}/items?fields=id,custom_fields", headers=alex).json()
    assert projected == [
        {"id": card["id"], "custom_fields": {f_text.id: "US-East", f_drop.id: "Prod"}}
    ]

    detail = client.get(f"{API}/items/{card['id']}", headers=alex).json()
    assert detail["custom_fields"] == {f_text.id: "US-East", f_drop.id: "Prod"}

    # Deleting a field invalidates item cache too
    custom_fields.delete_field(db, actor, f_drop.id)
    listed3 = client.get(f"{API}/items", headers=alex).json()
    assert listed3[0]["custom_fields"] == {f_text.id: "US-East"}


def test_guest_and_permission_boundaries_for_custom_fields(db):
    owner, actor, sec_shared, lst_shared, _ = _setup(db)
    admin_principal = accounts.Principal(account=owner, token_id="t", scopes=frozenset({"admin"}))
    permissions.set_private(
        db,
        actor,
        by=admin_principal,
        scope_kind="section",
        scope_id=sec_shared.id,
        private=True,
    )
    sec_private = sections.create_section(db, actor, name="Secret", audience="work")
    permissions.set_private(
        db,
        actor,
        by=admin_principal,
        scope_kind="section",
        scope_id=sec_private.id,
        private=True,
    )
    lst_hidden = lists.create_list(db, actor, section_id=sec_private.id, name="Hidden")

    shared_f = custom_fields.create_field(
        db, actor, lst_shared.id, name="Priority Tag", field_type="text"
    )
    hidden_f = custom_fields.create_field(
        db, actor, lst_hidden.id, name="Secret Code", field_type="text"
    )
    shared_card = items.create_item(db, actor, list_id=lst_shared.id, title="Shared item")
    hidden_card = items.create_item(db, actor, list_id=lst_hidden.id, title="Hidden item")
    custom_fields.set_item_value(db, actor, shared_card.id, shared_f.id, "visible")
    custom_fields.set_item_value(db, actor, hidden_card.id, hidden_f.id, "top-secret")

    guest_editor = accounts.create_account(
        db, actor, handle="guest_ed", display_name="Guest Editor", kind="person", role=Role.guest
    )
    guest_viewer = accounts.create_account(
        db, actor, handle="guest_vw", display_name="Guest Viewer", kind="person", role=Role.guest
    )
    permissions.share(
        db,
        actor,
        by=admin_principal,
        account_id=guest_editor.id,
        scope_kind="list",
        scope_id=lst_shared.id,
        level=ShareLevel.edit,
    )
    permissions.share(
        db,
        actor,
        by=admin_principal,
        account_id=guest_viewer.id,
        scope_kind="list",
        scope_id=lst_shared.id,
        level=ShareLevel.view,
    )

    # Guest viewer: reads shared custom fields/values, cannot see hidden ones, cannot edit
    viewer_actor = Actor(guest_viewer.id, Source.api)
    with SessionLocal() as gs, access.reading_as(gs, gs.get(Account, guest_viewer.id)):
        assert [f.id for f in custom_fields.list_fields(gs, lst_shared.id)] == [shared_f.id]
        assert custom_fields.item_values(gs, shared_card.id) == {shared_f.id: "visible"}
        with pytest.raises(NotFound):
            custom_fields.get_field(gs, hidden_f.id)
        with pytest.raises(NotFound):
            custom_fields.list_fields(gs, lst_hidden.id)
        with pytest.raises(Forbidden):
            custom_fields.create_field(
                gs, viewer_actor, lst_shared.id, name="Nope", field_type="text"
            )
        with pytest.raises(Forbidden):
            custom_fields.update_field(gs, viewer_actor, shared_f.id, name="Nope")
        with pytest.raises(Forbidden):
            custom_fields.delete_field(gs, viewer_actor, shared_f.id)
        with pytest.raises(Forbidden):
            custom_fields.set_item_value(gs, viewer_actor, shared_card.id, shared_f.id, "edit")

    # Guest editor: can edit shared list custom fields/values, cannot see or touch hidden list
    editor_actor = Actor(guest_editor.id, Source.api)
    with SessionLocal() as gs, access.reading_as(gs, gs.get(Account, guest_editor.id)):
        made = custom_fields.create_field(
            gs, editor_actor, lst_shared.id, name="Done?", field_type="checkbox"
        )
        custom_fields.set_item_value(gs, editor_actor, shared_card.id, made.id, True)
        assert custom_fields.item_values(gs, shared_card.id)[made.id] is True
        with pytest.raises(NotFound):
            custom_fields.get_field(gs, hidden_f.id)
        with pytest.raises(Invalid):
            custom_fields.set_item_value(gs, editor_actor, shared_card.id, hidden_f.id, "leak")
        # Direct check_object guard also refuses cross-list ItemCustomFieldValue writes
        with pytest.raises(Forbidden), apply_change(gs, editor_actor) as cx:
            bad_row = ItemCustomFieldValue(
                item_id=shared_card.id, field_id=hidden_f.id, value_json="leak"
            )
            gs.add(bad_row)
            cx.record("item.custom_field_updated", item_id=shared_card.id, covers=[bad_row])
        assert gs.get(Account, guest_editor.id) is not None
