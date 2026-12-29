"""The `SLATE:` closing line has one grammar: the one Slate asks for in its briefs and reads
back from comments (`slate.service.brief`). Each adapter keeps its own copy, because each is one
self-contained file a runner can copy anywhere; this test keeps the copies from drifting."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from slate.service import brief

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from measure import assert_reads_once  # noqa: E402

HERE = Path(__file__).resolve().parent


def _load(rel: str):
    spec = importlib.util.spec_from_file_location(rel.replace("/", "_")[:-3], HERE / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ADAPTERS = [
    _load("hermes/run_task.py"),
    _load("claude-code/run_task.py"),
    _load("codex/run_task.py"),
    _load("runner-example/run_task.py"),
]

THREE_ASKS = (
    "Draft.\nSLATE: ask other-agent: Earlier?\n\n"
    "SLATE: ask alex: Which date? [Friday | Saturday]\n\n"
    "`SLATE: ask @Alex: Which file?`\nSLATE: ask alex: Who checks it?"
)
QUESTIONS = [
    {"question": "Which date?", "options": ["Friday", "Saturday"]},
    {"question": "Which file?", "options": []},
    {"question": "Who checks it?", "options": []},
]


def test_multiple_questions_cross_both_adapters_and_the_earlier_reply_path():
    hermes, claude, codex, example = ADAPTERS
    kept = "Draft.\nSLATE: ask other-agent: Earlier?"
    assert brief.closing_line(THREE_ASKS).body == kept
    assert brief.closing_line(THREE_ASKS).questions == QUESTIONS
    for result in (
        hermes.result(THREE_ASKS, [], "session"),
        claude.task_result(THREE_ASKS),
        codex.task_result(THREE_ASKS),
        example.result("completed", None, THREE_ASKS, "https://example.com"),
    ):
        assert result["questions"] == QUESTIONS
        assert result["reply"] == kept
        assert "question" not in result and result["waiting_on"] == "alex"
    joined = hermes.with_earlier([THREE_ASKS], "The draft is ready.")
    assert brief.closing_line(joined).questions == QUESTIONS
    assert brief.closing_line(joined).body == kept + "\n\nThe draft is ready."


# The grammar the server seat is told to use. Adapters keep their own copy of this string.
CONTRACT_PATTERN = (
    r"^SLATE:\s*(?:(done|review|later|answered)\s*(?::\s*(.+)|\.?|(?<=review)\s*:)"
    r"|ask\s+@?([A-Za-z][A-Za-z0-9_-]{1,31})\s*:\s*(.+))$"
)

# (outcome, who, body, question, options, status)
CONTRACT = [
    (
        "Done.\nSLATE: done: Sent the invoice. Nothing needed from you.",
        ("done", None, "Done.", None, None, "Sent the invoice. Nothing needed from you."),
    ),
    (
        "Draft.\nSLATE: review: Check the draft linked above.",
        ("review", None, "Draft.", None, None, "Check the draft linked above."),
    ),
    (
        "Wait.\nSLATE: later: Runs Friday at 9.",
        ("later", None, "Wait.", None, None, "Runs Friday at 9."),
    ),
    (
        "Ok.\nSLATE: answered: It is waiting on the bank, not on you.",
        ("answered", None, "Ok.", None, None, "It is waiting on the bank, not on you."),
    ),
    (
        "Ready.\nSLATE: ask alex: Start the import now? [Yes | No | Not yet]",
        ("ask", "alex", "Ready.", "Start the import now?", ["Yes", "No", "Not yet"], None),
    ),
    (
        "I can't close the card because it is assigned to other-agent.\n"
        + brief.ASKED_RULE.format(owners="other-agent", asker="alex").splitlines()[-1],
        (
            "ask",
            "alex",
            "I can't close the card because it is assigned to other-agent.",
            "I can't close this card because it isn't assigned to me. Will you close it?",
            [],
            None,
        ),
    ),
    ("Here.\nSLATE: review", ("review", None, "Here.", None, None, None)),
    ("Here.\nSLATE: review.", ("review", None, "Here.", None, None, None)),
    ("Here.\nSLATE: review:", ("review", None, "Here.", None, None, None)),
    ("Here.\n**Slate: Review :** ", ("review", None, "Here.", None, None, None)),
    ("Here.\nSLATE: done", ("done", None, "Here.", None, None, None)),
]

CASES = [
    "All set.\nSLATE: done",
    "Here it is.\n\n`SLATE: review`\n",
    "Wait for Friday.\n**SLATE: later**",
    "I replied.\nSLATE: ANSWERED.",
    "The file is ready.\nSLATE: ask Alex: Start the import now? [Yes | No | Not yet]",
    "SLATE: ask alex: Start now? [Yes || No]",
    "SLATE: ask alex: Start now? [Yes [now] | No]",
    "SLATE: ask alex: [Yes | No]",
    "`SLATE: ask @alex: Which file should I use?`",
    "Need you.\nSLATE: blocked waiting_on @alex.",
    "SLATE: failed",
    "SLATE: done\nmore text after",
    "SLATE: finished",
    "Kept.\nSLATE: done:",
    "Kept.\nSLATE: later:",
    "Kept.\nSLATE: answered:",
    "Kept.\nSLATE: ask alex:",
    "SLATE: reviewed:",
    "no line at all",
    "",
    THREE_ASKS,
    "\n".join(["SLATE: ask alex: Too many?"] * 5),
    *[text for text, _want in CONTRACT],
]


def test_adapters_use_the_contract_pattern():
    for adapter in ADAPTERS:
        assert adapter.SLATE_LINE.pattern == CONTRACT_PATTERN
        assert adapter.SLATE_LINE.flags & re.IGNORECASE


def _results(text):
    hermes, claude, codex, example = ADAPTERS
    return {
        "hermes": hermes.task_result(text),
        "claude-code": claude.task_result(text),
        "codex": codex.task_result(text),
        "runner-example": example.result("completed", None, text, "https://example.com"),
    }


@pytest.mark.parametrize(
    "line", ["SLATE: review", "SLATE: review.", "SLATE: review:", "`Slate: Review:`"]
)
def test_every_connector_records_a_review_line_with_no_text_as_done(line):
    """It names nothing for a person to check, as the endings each one sends tell the agent."""
    for name, out in _results(f"Draft.\n{line}").items():
        assert out == {"outcome": "done", "reply": "Draft."}, name
    for name, out in _results(line).items():
        assert out == {"outcome": "done"}, name


@pytest.mark.parametrize(
    "line,want",
    [
        (
            "SLATE: review: Check it.",
            {"outcome": "review", "reply": "Draft.", "status": "Check it."},
        ),
        ("SLATE: done", {"outcome": "done", "reply": "Draft."}),
        ("SLATE: later", {"outcome": "later", "reply": "Draft."}),
        ("SLATE: answered", {"outcome": "answered", "reply": "Draft."}),
        ("SLATE: done:", {"outcome": "answered", "reply": "Draft.\nSLATE: done:"}),
        (
            "SLATE: ask alex: Which one?",
            {"outcome": "ask", "reply": "Draft.", "waiting_on": "alex", "question": "Which one?"},
        ),
    ],
)
def test_the_other_endings_are_the_same_in_every_connector(line, want):
    for name, out in _results(f"Draft.\n{line}").items():
        assert out == want, name


@pytest.mark.parametrize("line", ["SLATE: review", "SLATE: review:"])
def test_an_earlier_review_line_with_no_text_ends_a_joined_hermes_reply_as_done(line):
    hermes = ADAPTERS[0]
    joined = hermes.with_earlier([f"Draft.\n{line}"], "One more thing.")
    assert hermes.task_result(joined) == {"outcome": "done", "reply": "Draft.\n\nOne more thing."}
    # The later answer's own ending decides, and one with text still goes to review.
    joined = hermes.with_earlier([f"Draft.\n{line}"], "More.\nSLATE: review: Check it.")
    assert hermes.task_result(joined)["outcome"] == "review"
    joined = hermes.with_earlier(["Draft.\nSLATE: review: Check it."], "One more thing.")
    assert hermes.task_result(joined)["status"] == "Check it."


def test_adapters_explain_asked_only_closing_on_continued_turns():
    for adapter in ADAPTERS:
        assert "`SLATE: done` only answers the question and leaves the card open" in adapter.ENDINGS
        assert "`SLATE: done` closes the card, so end `SLATE: answered`" in adapter.ENDINGS
        assert "Do not ask for the card to be closed or assigned to you" in adapter.ENDINGS


@pytest.mark.parametrize("adapter", ADAPTERS, ids=lambda m: m.__name__)
@pytest.mark.parametrize("text,want", CONTRACT)
def test_contract_lines(adapter, text, want):
    outcome, who, body, question, options, status = want
    questions = [{"question": question, "options": options or []}] if question is not None else None
    assert adapter.closing(text) == (outcome, who, body, questions, status)


@pytest.mark.parametrize("adapter", ADAPTERS, ids=lambda m: m.__name__)
@pytest.mark.parametrize("text", CASES)
def test_every_adapter_reads_the_line_as_slate_does(adapter, text):
    mine = adapter.closing(text)
    theirs = brief.closing_line(text)
    server = (
        (
            theirs.outcome,
            theirs.waiting_on,
            theirs.body,
            theirs.questions,
            theirs.status,
        )
        if theirs
        else None
    )
    assert mine == server


LONG_LINES = [
    lambda n: "SLATE: done: a" + " " * n + "b",
    lambda n: "SLATE: review" + " " * n + "x",
    lambda n: "SLATE: review:" + " " * n + "x",
    lambda n: "SLATE: ask alex: " + "[" * (n // 2) + "?" + " " * (n // 2),
]


@pytest.mark.parametrize("line", LONG_LINES)
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_long_closing_line_is_read_once(adapter, line):
    assert_reads_once(adapter.closing, line, 30_000)
