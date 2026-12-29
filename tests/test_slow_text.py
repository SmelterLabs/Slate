"""Text anyone can write is read in time that grows with its length, not with its square or
worse: one request with crafted text must not hold the server (a regex holds the interpreter
lock, so a slow match stalls every request in the process)."""

from __future__ import annotations

import time

import pytest

from conftest import API
from slate.service import aiadd, attachments, brief, doc_pages, reports

# Seconds of this process's own CPU, which other work on the machine does not add to; the
# inputs below took from 4 s to many minutes before.
FAST = 1.0


def _timed(fn, *args):
    t0 = time.process_time()
    out = fn(*args)
    elapsed = time.process_time() - t0
    assert elapsed < FAST, f"{fn.__name__} took {elapsed:.2f}s"
    return out


def test_a_long_heading_line_is_read_once(client, alex, todo):
    body = "# " + "a " * 2000 + "\n\ntext\n## " + " " * 4000 + "x" + " " * 4000 + "\n"
    outline = _timed(doc_pages.outline, body)
    assert [h["level"] for h in outline] == [1, 2]
    doc = client.post(
        f"{API}/docs", json={"title": "Long", "list_id": todo["id"], "body_md": body}, headers=alex
    )
    assert doc.status_code == 201, doc.text
    t0 = time.process_time()
    assert client.get(f"{API}/docs/{doc.json()['id']}", headers=alex).status_code == 200
    assert time.process_time() - t0 < FAST


@pytest.mark.parametrize(
    ("line", "level", "text"),
    [
        ("# Title", 1, "Title"),
        ("## Title ##", 2, "Title"),
        ("### C#", 3, "C"),  # as before: closing #s are not part of the text
        ("#   spaced out   ", 1, "spaced out"),
        ("#", None, None),
        ("####### seven", None, None),
        ("#nospace", None, None),
    ],
)
def test_headings_read_as_before(line, level, text):
    found = doc_pages.outline(line)
    assert [(h["level"], h["text"]) for h in found] == ([(level, text)] if level else [])


def test_ai_add_repeat_words_are_read_once():
    _timed(aiadd._extract_rrule, "every " + "thursand" * 40 + "thursx")
    _timed(aiadd._extract_rrule, "every" + " " * 20000 + "x")
    assert aiadd._extract_rrule("water plants every tues and thursday")[0] == (
        "FREQ=WEEKLY;BYDAY=TU,TH"
    )
    assert aiadd._extract_rrule("every other week review")[0] == "FREQ=WEEKLY;INTERVAL=2"


def test_pasted_media_is_cut_in_one_pass():
    _timed(attachments.split_pasted, "base64, " + "![" * 32000)
    _timed(attachments.split_pasted, "[a](data:a/b;base64,A" + " " * 50000 + "!")
    text, files = attachments.split_pasted("see ![shot](data:image/png;base64,QUJD RA==) end")
    assert text == "see 📎 shot.png (attached) end" and files[0].data == b"ABCD"
    text, files = attachments.split_pasted("bare data:text/plain;base64,QUJD\nnext")
    assert text.endswith("(attached)\nnext") and files[0].data == b"ABC"


def test_a_long_closing_line_is_read_once():
    _timed(brief.closing_line, "SLATE: done: a" + " " * 60000 + "b")
    _timed(brief.closing_line, "SLATE: ask @alex: " + "[" * 30000 + "?")
    line = brief.closing_line("Work\nSLATE: ask @alex: Which one? [Red | Blue]")
    assert line.questions == [{"question": "Which one?", "options": ["Red", "Blue"]}]
    assert brief.closing_line("SLATE: done: Shipped it.  ").status == "Shipped it."


def test_a_long_standing_line_is_cut_before_its_links_are_read():
    out = _timed(reports.standing_line, "[" * 40000)
    assert out is not None and len(out) <= reports.STATUS_MAX


def test_a_huge_diff_reports_counts_instead_of_lines():
    before = "\n".join(f"line {n}" for n in range(doc_pages.MAX_DIFF_LINES + 500))
    after = before.replace("line 7\n", "line seven\n")
    text, added, removed = _timed(doc_pages.unified, before, after, "v1", "v2")
    assert (added, removed) == (1, 1)
    assert "Too long to compare" in text


def test_search_text_is_capped(client, alex, todo):
    long_q = "x" * 201
    assert client.get(f"{API}/items", params={"q": long_q}, headers=alex).status_code == 422
    assert client.get(f"{API}/docs", params={"q": long_q}, headers=alex).status_code == 422
    assert client.get(f"{API}/items", params={"q": "x" * 200}, headers=alex).status_code == 200
