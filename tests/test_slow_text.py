"""Text anyone can write is read in time that grows with its length, not with its square or
worse: one request with crafted text must not hold the server (a regex holds the interpreter
lock, so a slow match stalls every request in the process)."""

from __future__ import annotations

import pytest

from conftest import API
from measure import assert_reads_once
from slate.service import aiadd, attachments, brief, doc_pages, reports


def test_a_long_heading_line_is_read_once(client, alex, todo):
    def body(n: int) -> str:
        return "# " + "a " * (n // 2) + "\n\ntext\n## " + " " * n + "x" + " " * n + "\n"

    assert_reads_once(doc_pages.outline, body, 4000)
    assert [h["level"] for h in doc_pages.outline(body(4000))] == [1, 2]

    def page(n: int) -> str:
        made = client.post(
            f"{API}/docs",
            json={"title": "Long", "list_id": todo["id"], "body_md": body(n)},
            headers=alex,
        )
        assert made.status_code == 201, made.text
        return f"{API}/docs/{made.json()['id']}"

    def read(url: str) -> None:
        assert client.get(url, headers=alex).status_code == 200

    assert_reads_once(read, page, 4000)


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
    read = aiadd._extract_rrule
    assert_reads_once(
        read, lambda n: "every " + "thursand" * n + "thursx", 24
    )  # a careless pattern takes 2 ** n steps
    assert_reads_once(read, lambda n: "every" + " " * n + "x", 20_000)
    assert aiadd._extract_rrule("water plants every tues and thursday")[0] == (
        "FREQ=WEEKLY;BYDAY=TU,TH"
    )
    assert aiadd._extract_rrule("every other week review")[0] == "FREQ=WEEKLY;INTERVAL=2"


def test_pasted_media_is_cut_in_one_pass():
    read = attachments.split_pasted
    assert_reads_once(read, lambda n: "base64, " + "![" * n, 32_000)
    assert_reads_once(read, lambda n: "[a](data:a/b;base64,A" + " " * n + "!", 30_000)
    text, files = attachments.split_pasted("see ![shot](data:image/png;base64,QUJD RA==) end")
    assert text == "see 📎 shot.png (attached) end" and files[0].data == b"ABCD"
    text, files = attachments.split_pasted("bare data:text/plain;base64,QUJD\nnext")
    assert text.endswith("(attached)\nnext") and files[0].data == b"ABC"


def test_a_long_closing_line_is_read_once():
    assert_reads_once(brief.closing_line, lambda n: "SLATE: done: a" + " " * n + "b", 30_000)
    assert_reads_once(brief.closing_line, lambda n: "SLATE: ask @alex: " + "[" * n + "?", 30_000)
    line = brief.closing_line("Work\nSLATE: ask @alex: Which one? [Red | Blue]")
    assert line.questions == [{"question": "Which one?", "options": ["Red", "Blue"]}]
    assert brief.closing_line("SLATE: done: Shipped it.  ").status == "Shipped it."


def test_a_long_standing_line_is_cut_before_its_links_are_read():
    assert_reads_once(reports.standing_line, lambda n: "[" * n, 40_000)
    out = reports.standing_line("[" * 40_000)
    assert out is not None and len(out) <= reports.STATUS_MAX


def test_a_huge_diff_reports_counts_instead_of_lines(monkeypatch):
    before = "\n".join(f"line {n}" for n in range(doc_pages.MAX_DIFF_LINES + 500))
    after = before.replace("line 7\n", "line seven\n")
    monkeypatch.setattr(doc_pages.difflib, "unified_diff", lambda *_, **__: pytest.fail("compared"))
    text, added, removed = doc_pages.unified(before, after, "v1", "v2")
    assert (added, removed) == (1, 1)
    assert "Too long to compare" in text


def test_search_text_is_capped(client, alex, todo):
    long_q = "x" * 201
    assert client.get(f"{API}/items", params={"q": long_q}, headers=alex).status_code == 422
    assert client.get(f"{API}/docs", params={"q": long_q}, headers=alex).status_code == 422
    assert client.get(f"{API}/items", params={"q": "x" * 200}, headers=alex).status_code == 200
