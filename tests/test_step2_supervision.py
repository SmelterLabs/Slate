"""Step 2 supervision, recovery, per-question asks, retry controls and run-level audit revert."""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

import httpx

from conftest import API, item_events
from slate.models import EmailDelivery, PushDelivery, WebhookOutbox, utcnow
from slate.service import due
from test_clients import _assign, _runner

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "clients" / "python"))

from slate_client import Slate  # noqa: E402
from slate_runner import chat_key, doc_key  # noqa: E402


def _sdk(client, headers: dict[str, str]) -> Slate:
    token = headers["Authorization"].removeprefix("Bearer ")
    return Slate("http://testserver", token, client=client)


def test_idempotent_claim_id_replays_same_lease_across_tasks_chat_and_docs(
    client, alex, todo, make_account
):
    _, agent = make_account("my-agent")
    item = _assign(client, alex, todo, title="Idempotent claim", who=("my-agent",))

    first = client.post(
        f"{API}/work/next",
        json={"item_id": item["id"], "claim_id": "claim-task-001"},
        headers=agent,
    )
    assert first.status_code == 200, first.text
    second = client.post(
        f"{API}/work/next",
        json={"item_id": item["id"], "claim_id": "claim-task-001"},
        headers=agent,
    )
    assert second.status_code == 200, second.text
    assert second.json()["lease"]["run_id"] == first.json()["lease"]["run_id"]
    assert len(item_events(client, alex, item["id"], "item.work_started")) == 1

    # Unified GET /work/attempts lists active task, chat and doc attempts without leaking run_id.
    account_id = first.json()["lease"]["account_id"]
    client.patch(f"{API}/accounts/{account_id}", json={"wake": "push"}, headers=alex)
    client.post(
        f"{API}/channels/general/messages",
        json={"body_md": "Hello @my-agent"},
        headers=alex,
    )
    chat_claim = client.post(
        f"{API}/work/next",
        json={"channel": "general", "claim_id": "claim-chat-001"},
        headers=agent,
    )
    assert chat_claim.status_code == 200, chat_claim.text
    assert chat_claim.json()["chat"] is not None
    chat_replay = client.post(
        f"{API}/work/next",
        json={"channel": "general", "claim_id": "claim-chat-001"},
        headers=agent,
    )
    assert chat_replay.status_code == 200, chat_replay.text
    assert (
        chat_replay.json()["chat"]["lease"]["run_id"]
        == chat_claim.json()["chat"]["lease"]["run_id"]
    )

    attempts = client.get(f"{API}/work/attempts", headers=agent)
    assert attempts.status_code == 200, attempts.text
    rows = attempts.json()
    assert {r["kind"] for r in rows} >= {"task", "chat"}
    assert all(r["run_digest"] and "run_id" not in r for r in rows)


def test_runner_take_retries_transport_timeout_with_same_claim_id_and_sweeps_settled_chat_doc_turns(
    client, alex, todo, make_account, tmp_path
):
    agent_acc, agent = make_account("my-agent")
    client.patch(f"{API}/accounts/{agent_acc['id']}", json={"wake": "push"}, headers=alex)
    item = _assign(client, alex, todo, title="Timeout retry", who=("my-agent",))
    runner = _runner(client, agent, tmp_path)

    calls = 0
    real_request = runner.http.request

    def flaky_request(method, url, **kw):
        nonlocal calls
        if method == "POST" and url.endswith("/work/next"):
            calls += 1
            if calls == 1:
                resp = real_request(method, url, **kw)
                assert resp.status_code == 200
                raise httpx.ReadTimeout("simulated network drop after server commit")
        return real_request(method, url, **kw)

    runner.http.request = flaky_request  # type: ignore[method-assign]
    taken = runner.take(item_id=item["id"])
    assert calls == 2
    assert taken is not None and taken["item"]["id"] == item["id"]
    assert len(item_events(client, alex, item["id"], "item.work_started")) == 1
    runner.http.request = real_request  # type: ignore[method-assign]
    runner._claimed.discard(item["id"])

    # Sweep settled chat and doc turns on runner drain via /work/attempts.
    client.post(
        f"{API}/channels/general/messages", json={"body_md": "Ping @my-agent"}, headers=alex
    )
    chat_turn = client.post(f"{API}/work/next", json={"channel": "general"}, headers=agent).json()
    chat_run_id = chat_turn["chat"]["lease"]["run_id"]
    c_key = chat_key("general", None)
    runner._record(
        c_key,
        run_id=chat_run_id,
        state="delivery_failed",
        remote_state="terminal",
        path="/work/chat/finish",
        result={
            "run_id": chat_run_id,
            "channel": "general",
            "thread_id": None,
            "outcome": "done",
            "reply": "Late chat reply",
        },
    )
    # Settle chat turn remotely (e.g. reconciled/cleared while runner was disconnected).
    r = client.post(
        f"{API}/work/chat/reconcile",
        json={
            "channel": "general",
            "thread_id": None,
            "run_id": chat_run_id,
            "state": "stopped",
            "evidence": "operator confirmed stopped",
        },
        headers=agent,
    )
    assert r.status_code == 200, r.text

    doc = client.post(
        f"{API}/docs",
        json={"title": "Design note", "body_md": "Check this @my-agent", "list_id": todo["id"]},
        headers=alex,
    ).json()
    doc_turn = client.post(
        f"{API}/work/next", json={"doc_id": doc["id"], "thread_id": None}, headers=agent
    ).json()
    doc_run_id = doc_turn["doc"]["lease"]["run_id"]
    d_key = doc_key(doc["id"], None)
    runner._record(
        d_key,
        run_id=doc_run_id,
        state="delivery_failed",
        remote_state="terminal",
        path="/work/doc/finish",
        result={
            "run_id": doc_run_id,
            "doc_id": doc["id"],
            "thread_id": None,
            "outcome": "done",
            "reply": "Late doc reply",
        },
    )
    r = client.post(
        f"{API}/work/doc/reconcile",
        json={
            "doc_id": doc["id"],
            "thread_id": None,
            "run_id": doc_run_id,
            "state": "stopped",
            "evidence": "operator confirmed stopped",
        },
        headers=agent,
    )
    assert r.status_code == 200, r.text

    swept = runner.settle_released()
    assert set(swept) == {c_key, d_key}
    assert c_key not in runner._records
    assert d_key not in runner._records
    retained_keys = {entry["key"] for entry in runner._retained}
    assert {c_key, d_key} <= retained_keys

    # Both late chat and doc turn results must also be durably saved in the server turn log.
    turn_events = client.get(
        f"{API}/events",
        params={"type": "message.agent_turn,doc.agent_turn", "limit": 200},
        headers=alex,
    ).json()["events"]
    chat_late = [
        e
        for e in turn_events
        if e["type"] == "message.agent_turn" and e["after"].get("late_result")
    ]
    doc_late = [
        e for e in turn_events if e["type"] == "doc.agent_turn" and e["after"].get("late_result")
    ]
    assert len(chat_late) == 1 and chat_late[0]["after"]["reply"] == "Late chat reply"
    assert len(doc_late) == 1 and doc_late[0]["after"]["reply"] == "Late doc reply"


def test_chat_and_doc_late_result_endpoints_save_to_turn_log_and_replay_idempotently(
    client, alex, todo, make_account
):
    agent_acc, agent = make_account("my-agent")
    client.patch(f"{API}/accounts/{agent_acc['id']}", json={"wake": "push"}, headers=alex)

    # 1. Chat turn late-result endpoint (`/work/chat/late-result` before `{item_id}`).
    client.post(
        f"{API}/channels/general/messages",
        json={"body_md": "Status check @my-agent"},
        headers=alex,
    )
    chat_turn = client.post(f"{API}/work/next", json={"channel": "general"}, headers=agent).json()
    chat_run_id = chat_turn["chat"]["lease"]["run_id"]
    client.post(
        f"{API}/work/chat/reconcile",
        json={
            "channel": "general",
            "thread_id": None,
            "run_id": chat_run_id,
            "state": "stopped",
            "evidence": "lease expired before reply arrived",
        },
        headers=agent,
    )
    chat_payload = {
        "run_id": chat_run_id,
        "channel": "general",
        "thread_id": None,
        "outcome": "done",
        "reply": "Retained chat answer",
        "note": "arrived after reconcile",
    }
    r_chat = client.post(f"{API}/work/chat/late-result", json=chat_payload, headers=agent)
    assert r_chat.status_code == 200, r_chat.text
    assert r_chat.json() == {"retained": True}
    # Idempotent replay succeeds; conflicting payload returns 409.
    assert (
        client.post(f"{API}/work/chat/late-result", json=chat_payload, headers=agent).status_code
        == 200
    )
    assert (
        client.post(
            f"{API}/work/chat/late-result",
            json={**chat_payload, "reply": "Different chat answer"},
            headers=agent,
        ).status_code
        == 409
    )
    # Not posted live into the channel, but durably recorded in `message.agent_turn`.
    msgs = client.get(f"{API}/channels/general/messages", headers=alex).json()
    assert not any("Retained chat answer" in m["body_md"] for m in msgs)

    # 2. Doc turn late-result endpoint (`/work/doc/late-result` before `{item_id}`).
    doc = client.post(
        f"{API}/docs",
        json={"title": "Runbook", "body_md": "Review @my-agent", "list_id": todo["id"]},
        headers=alex,
    ).json()
    doc_turn = client.post(
        f"{API}/work/next", json={"doc_id": doc["id"], "thread_id": None}, headers=agent
    ).json()
    doc_run_id = doc_turn["doc"]["lease"]["run_id"]
    client.post(
        f"{API}/work/doc/reconcile",
        json={
            "doc_id": doc["id"],
            "thread_id": None,
            "run_id": doc_run_id,
            "state": "stopped",
            "evidence": "lease expired before reply arrived",
        },
        headers=agent,
    )
    doc_payload = {
        "run_id": doc_run_id,
        "doc_id": doc["id"],
        "thread_id": None,
        "outcome": "done",
        "reply": "Retained doc answer",
        "note": "arrived after reconcile",
    }
    r_doc = client.post(f"{API}/work/doc/late-result", json=doc_payload, headers=agent)
    assert r_doc.status_code == 200, r_doc.text
    assert r_doc.json() == {"retained": True}
    assert (
        client.post(f"{API}/work/doc/late-result", json=doc_payload, headers=agent).status_code
        == 200
    )
    assert (
        client.post(
            f"{API}/work/doc/late-result",
            json={**doc_payload, "reply": "Different doc answer"},
            headers=agent,
        ).status_code
        == 409
    )
    doc_comments = client.get(f"{API}/docs/{doc['id']}/comments", headers=alex).json()
    assert not any("Retained doc answer" in c["body_md"] for c in doc_comments)

    turn_events = client.get(
        f"{API}/events",
        params={"type": "message.agent_turn,doc.agent_turn", "limit": 200},
        headers=alex,
    ).json()["events"]
    assert any(
        e["type"] == "message.agent_turn"
        and e["after"].get("late_result") is True
        and e["after"].get("reply") == "Retained chat answer"
        for e in turn_events
    )
    assert any(
        e["type"] == "doc.agent_turn"
        and e["after"].get("late_result") is True
        and e["after"].get("reply") == "Retained doc answer"
        for e in turn_events
    )


def test_late_valid_task_result_is_retained_for_review_on_409_instead_of_dropped(
    client, alex, todo, make_account, tmp_path
):
    _, agent = make_account("my-agent")
    item = _assign(client, alex, todo, title="Reconcile late result", who=("my-agent",))
    runner = _runner(client, agent, tmp_path)
    taken = runner.take(item_id=item["id"])
    assert taken is not None
    run_id = taken["lease"]["run_id"]

    # Lease expires / is reconciled while the child finished computing a valid review result.
    r = client.post(
        f"{API}/work/{item['id']}/reconcile",
        json={"run_id": run_id, "state": "stopped", "evidence": "lease timed out and cleared"},
        headers=agent,
    )
    assert r.status_code == 200, r.text

    runner._claimed.discard(item["id"])
    outcome = runner._deliver(
        item["id"],
        f"/work/{item['id']}/finish",
        {
            "run_id": run_id,
            "outcome": "done",
            "status": "Prepared reconciliation CSV",
            "reply": "Finished report.",
        },
    )
    assert outcome == "delivery_failed"
    assert item["id"] in {entry["key"] for entry in runner._retained}
    assert runner.settle_released() == [item["id"]]
    assert item["id"] not in runner._records

    # Card remains open (late result never silently mutates status), and result is durably kept.
    view = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert view["completed_at"] is None
    retained_events = item_events(client, alex, item["id"], "item.late_result_retained")
    assert len(retained_events) == 1
    assert retained_events[0]["after"]["status"] == "Prepared reconciliation CSV"
    comments = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    assert any("Late result retained for review" in c["body_md"] for c in comments)


def test_python_sdk_work_forever_handles_stop_and_steering_messages(
    client, alex, todo, make_account
):
    _, agent = make_account("my-agent")
    item = _assign(client, alex, todo, title="SDK convenience loop", who=("my-agent", "alex"))
    sdk = _sdk(client, agent)
    received_messages: list[str] = []

    def handler(task: dict) -> str:
        # Mid-run message arrives, followed by a Stop request before work_forever's final beat.
        client.post(
            f"{API}/items/{item['id']}/comments",
            json={"body_md": "Keep it to two paragraphs", "assignee": "my-agent"},
            headers=alex,
        )
        client.post(f"{API}/items/{item['id']}/stop", headers=alex)
        return "Stopped cleanly after reading instructions"

    sdk.work_forever(
        handler,
        once=True,
        wait=0,
        heartbeat_interval=3600,
        on_message=lambda msg: received_messages.append(msg["body_md"]),
    )
    assert received_messages == ["Keep it to two paragraphs"]
    view = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    # Cooperative stop converts the return into an honest `answered` turn, leaving the card open.
    assert view["completed_at"] is None
    finished = item_events(client, alex, item["id"], "item.work_finished")[-1]["after"]
    assert finished["outcome"] == "answered"
    assert len(item_events(client, alex, item["id"], "comment.seen")) == 1


def test_per_question_partial_answer_keeps_unanswered_open_and_marks_skipped_on_close(
    client, alex, todo, make_account
):
    _, agent = make_account("my-agent")
    item = _assign(client, alex, todo, title="Three questions", who=("my-agent",))
    taken = client.post(f"{API}/work/next", json={"item_id": item["id"]}, headers=agent).json()
    r = client.post(
        f"{API}/work/{item['id']}/finish",
        json={
            "run_id": taken["lease"]["run_id"],
            "outcome": "ask",
            "waiting_on": "alex",
            "questions": [
                {"question": "Which branch?", "options": ["main", "next"]},
                {"question": "Notify customers?", "options": ["Yes", "No"]},
                {"question": "Who signs off?"},
            ],
        },
        headers=agent,
    )
    assert r.status_code == 200, r.text
    item_view = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    ask_comment_id = item_view["ask"]["comment_id"]

    # Partial submission answers q2 only: q1 and q3 stay `open`, never `(no answer)`.
    ans = client.post(
        f"{API}/comments/{ask_comment_id}/answer",
        json={"answers": {"q2": "No"}},
        headers=alex,
    )
    assert ans.status_code == 200, ans.text
    assert "(no answer)" not in ans.json()["body_md"]
    assert "2. Notify customers? **No**" in ans.json()["body_md"]

    view = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert view["waiting_on_account_id"] is None
    comments = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    ask_comment = next(c for c in comments if c["id"] == ask_comment_id)
    assert ask_comment["resolved_at"] is None
    by_qid = {q["id"]: q for q in ask_comment["ask"]["questions"]}
    assert by_qid["q1"]["status"] == "open" and by_qid["q1"]["answer"] is None
    assert by_qid["q2"]["status"] == "answered" and by_qid["q2"]["answer"] == "No"
    assert by_qid["q3"]["status"] == "open" and by_qid["q3"]["answer"] is None
    assert len(item_events(client, alex, item["id"], "comment.answered")) == 1

    # Resolving the Ask marks the remaining unanswered questions `skipped`.
    res = client.post(f"{API}/comments/{ask_comment_id}/resolve", headers=alex)
    assert res.status_code == 200, res.text
    by_qid_after = {q["id"]: q for q in res.json()["ask"]["questions"]}
    assert by_qid_after["q1"]["status"] == "skipped"
    assert by_qid_after["q2"]["status"] == "answered" and by_qid_after["q2"]["answer"] == "No"
    assert by_qid_after["q3"]["status"] == "skipped"


def test_typed_reply_to_multi_question_ask_marks_questions_answered_not_skipped(
    client, alex, todo, make_account
):
    _, agent = make_account("my-agent")
    item = _assign(client, alex, todo, title="Typed multi-question reply", who=("my-agent",))
    taken = client.post(f"{API}/work/next", json={"item_id": item["id"]}, headers=agent).json()
    r = client.post(
        f"{API}/work/{item['id']}/finish",
        json={
            "run_id": taken["lease"]["run_id"],
            "outcome": "ask",
            "waiting_on": "alex",
            "questions": [
                {"question": "Which branch?", "options": ["main", "next"]},
                {"question": "Notify customers?", "options": ["Yes", "No"]},
            ],
        },
        headers=agent,
    )
    assert r.status_code == 200, r.text
    ask_id = client.get(f"{API}/items/{item['id']}", headers=alex).json()["ask"]["comment_id"]

    # Person answers both questions in one typed comment (the standard free-text reply path).
    reply = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Ship from main and do not notify customers yet."},
        headers=alex,
    )
    assert reply.status_code == 201, reply.text

    comments = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    ask_comment = next(c for c in comments if c["id"] == ask_id)
    assert ask_comment["resolved_at"] is not None
    assert ask_comment["ask"]["answered"] is True
    for q in ask_comment["ask"]["questions"]:
        assert q["status"] == "answered"
        assert q["answer"] is None


def test_failed_run_retry_telemetry_and_pause_resume_controls(client, alex, todo, make_account, db):
    _, agent = make_account("my-agent")
    item = _assign(client, alex, todo, title="Flaky upstream", who=("my-agent",))
    taken = client.post(f"{API}/work/next", json={"item_id": item["id"]}, headers=agent).json()
    fail_err = "Upstream timeout\nDetail: 504 Gateway Timeout on /v1/complete"
    r = client.post(
        f"{API}/work/{item['id']}/finish",
        json={"run_id": taken["lease"]["run_id"], "outcome": "failed", "note": fail_err},
        headers=agent,
    )
    assert r.status_code == 200, r.text

    view = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    flag = view["agent"]
    assert flag["state"] == "failed"
    assert flag["attempts"] == 1
    assert flag["last_error"] == fail_err
    assert flag["next_retry_at"] is not None
    assert flag["retries_paused"] is False

    # Pause retries -> scheduler skips the item even past its retry time.
    paused = client.post(f"{API}/items/{item['id']}/retries", json={"paused": True}, headers=alex)
    assert paused.status_code == 200, paused.text
    assert paused.json()["agent"]["retries_paused"] is True
    assert paused.json()["agent"]["next_retry_at"] is None

    db.expire_all()
    assert due.retry_failed_runs(db, now=utcnow() + timedelta(minutes=10)) == 0

    # Resume retries -> scheduler queues the retry immediately once due.
    resumed = client.post(f"{API}/items/{item['id']}/retries", json={"paused": False}, headers=alex)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["agent"]["retries_paused"] is False
    assert resumed.json()["agent"]["next_retry_at"] is not None

    db.expire_all()
    assert due.retry_failed_runs(db, now=utcnow() + timedelta(minutes=10)) == 1


def test_audit_groups_agent_runs_flags_external_effects_and_previews_and_reverts_a_run(
    client, alex, todo, make_account, db
):
    agent_acc, agent = make_account("my-agent")
    item = _assign(client, alex, todo, title="Original title", who=("my-agent",))

    # Agent performs multiple sequential edits in one session_ref run, including two edits to title.
    run_headers = {**agent, "X-Slate-Session-Ref": "agent-session-77"}
    r1 = client.patch(
        f"{API}/items/{item['id']}",
        json={"title": "Intermediate title", "priority": "high"},
        headers=run_headers,
    )
    assert r1.status_code == 200, r1.text
    r2 = client.patch(
        f"{API}/items/{item['id']}",
        json={"title": "Final agent title", "status": "Done"},
        headers=run_headers,
    )
    assert r2.status_code == 200, r2.text

    # Attach a WebhookOutbox row to the status_changed event and an EmailDelivery row to a comment
    # in the same session so external-irreversible side effects are flagged.
    c_resp = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Notified downstream"},
        headers=run_headers,
    )
    assert c_resp.status_code == 201, c_resp.text

    status_ev_id = item_events(client, alex, item["id"], "item.status_changed")[-1]["id"]
    comment_ev_id = item_events(client, alex, item["id"], "item.commented")[-1]["id"]
    me_id = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    rule_resp = client.post(
        f"{API}/automations",
        json={
            "name": "Notify webhook",
            "list_id": todo["id"],
            "trigger": {"type": "status_changed", "to_kind": "done"},
            "conditions": [],
            "actions": [{"type": "webhook", "url": "https://hooks.example.com/secret-hook"}],
        },
        headers=alex,
    )
    assert rule_resp.status_code == 201, rule_resp.text
    rule_id = rule_resp.json()["id"]
    db.add(
        WebhookOutbox(
            idempotency_key="hook-1",
            automation_id=rule_id,
            event_id=status_ev_id,
            action_index=0,
            url="https://hooks.example.com/secret-hook",
            payload_json={"ok": True},
            state="sent",
        )
    )
    db.add(
        EmailDelivery(
            account_id=me_id,
            event_id=comment_ev_id,
            state="sent",
            expires_at=utcnow() + timedelta(days=1),
        )
    )
    db.add(
        PushDelivery(
            subscription_id="sub000000001",
            event_id=comment_ev_id,
            account_id=me_id,
            state="sent",
            expires_at=utcnow() + timedelta(days=1),
        )
    )
    db.commit()

    run_key = f"session:{agent_acc['id']}:agent-session-77"
    audit_resp = client.get(f"{API}/audit", params={"q": "agent-session-77"}, headers=alex)
    assert audit_resp.status_code == 200, audit_resp.text
    entries = audit_resp.json()["entries"]
    assert entries and all(e["run_key"] == run_key for e in entries)
    raw_dump = json.dumps(entries)
    assert "secret-hook" not in raw_dump  # webhook URL never leaks in audit entries

    by_id = {e["id"]: e for e in entries}
    assert by_id[status_ev_id]["reversibility"] == "external_irreversible"
    assert by_id[status_ev_id]["external_effects"] == ["webhook"]
    assert by_id[comment_ev_id]["reversibility"] == "external_irreversible"
    assert by_id[comment_ev_id]["external_effects"] == ["email", "push"]
    title_entries = [e for e in entries if e["field"] == "title"]
    assert len(title_entries) == 2
    assert all(e["reversibility"] == "reversible" for e in title_entries)

    # Preview chains both title changes cleanly (`Final` -> `Intermediate` -> `Original`).
    prev = client.post(f"{API}/audit/revert-preview", json={"run_key": run_key}, headers=alex)
    assert prev.status_code == 200, prev.text
    pdata = prev.json()
    assert pdata["can_revert"] is True
    assert pdata["conflict_count"] == 0
    assert pdata["reversible_count"] == 4  # 2 title edits + priority + status_changed
    assert pdata["external_irreversible_count"] == 2  # status webhook + comment email/push

    # Now Alex changes `priority` after the run: default revert-run refuses with 409, while
    # preview marks priority conflicted and skip_conflicts=True reverts title + status cleanly.
    client.patch(f"{API}/items/{item['id']}", json={"priority": "low"}, headers=alex)
    prev_conflict = client.post(
        f"{API}/audit/revert-preview", json={"run_key": run_key}, headers=alex
    ).json()
    assert prev_conflict["can_revert"] is False
    assert prev_conflict["can_revert_partial"] is True
    assert prev_conflict["conflict_count"] == 1
    assert prev_conflict["reversible_count"] == 3

    refused = client.post(f"{API}/audit/revert-run", json={"run_key": run_key}, headers=alex)
    assert refused.status_code == 409

    applied = client.post(
        f"{API}/audit/revert-run",
        json={"run_key": run_key, "skip_conflicts": True},
        headers=alex,
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["reverted"] == 3
    assert applied.json()["skipped_conflicts"] == 1

    restored = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert restored["title"] == "Original title"
    assert restored["completed_at"] is None
    assert restored["priority"] == "low"  # Alex's post-run edit was preserved!
