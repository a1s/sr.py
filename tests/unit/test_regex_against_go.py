"""The ``regex`` module, against answers recorded from Go's ``regexp``.

Where the dialect takes a pattern, its answer is Go's, so each case
in ``regex_go/answers.jsonl`` carries what Go gave for it, recorded
by ``regex_go/record.go``.  Go is not needed to run these tests:
``python -m tests.unit.regex_go.record`` records the answers again.

A few cases differ from Go on purpose, in what the module does with
the matches rather than in what a pattern matches.  :data:`KNOWN`
lists them, and a test checks that each still differs, so that one
which stopped differing is noticed.

"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sr.expr import regex

ANSWERS = Path(__file__).resolve().parent / "regex_go" / "answers.jsonl"
LINES = ANSWERS.read_text(encoding="utf-8").splitlines()
RECORDS: list[dict[str, Any]] = [json.loads(line) for line in LINES]
CASES = RECORDS[1:]

# The cases where the module's answer is not Go's, as a case's kind,
# pattern, text, and replacement, with the module's answer and why.
KNOWN: dict[tuple[str, str, str, str | None], tuple[Any, str]] = {
    ("split", "", "", None): (
        [""],
        "an empty text is one piece; Go's Split gives none"
        " when the pattern is empty, and one when it is not",
    ),
    ("replace", "(a)", "a", "$1x"): (
        "ax",
        "the digits after a bare $ are the number; Go's Expand reads $1x"
        " as a group named 1x, and a missing group as empty",
    ),
}


def key(case: dict[str, Any]) -> tuple[str, str, str, str | None]:
    """Return how :data:`KNOWN` names a case.

    Args:
        case: The case, as recorded.

    """
    return (
        case["kind"],
        case.get("pattern", ""),
        case.get("text", ""),
        case.get("replacement"),
    )


def shaped(groups: list[str | None]) -> Any:
    """Return one of Go's matches in the shape ``regex.extract`` gives.

    Args:
        groups: The match's text, then each group's,
            ``None`` for one that took no part.

    """
    if len(groups) == 1:
        return groups[0]
    if len(groups) == 2:
        return groups[1]
    return tuple(groups[1:])


def ours(case: dict[str, Any]) -> Any:
    """Return the module's answer to a case, in the shape Go's is recorded.

    Args:
        case: The case, as recorded.

    """
    kind = case["kind"]
    if kind == "match":
        return regex.extract_all(case["pattern"], case["text"])
    if kind == "split":
        return regex.split(case["pattern"], case["text"])
    if kind == "replace":
        return regex.replace(
            case["pattern"],
            case["text"],
            case["replacement"],
        )
    assert kind == "escape", kind
    return regex.escape(case["text"])


def gos(case: dict[str, Any]) -> Any:
    """Return Go's recorded answer to a case.

    Args:
        case: The case, as recorded.

    """
    if case["kind"] == "match":
        return [shaped(groups) for groups in case["matches"]]
    if case["kind"] == "split":
        return case["pieces"]
    return case["result"]


def test_the_answers_name_the_go_that_recorded_them() -> None:
    assert RECORDS[0]["kind"] == "version"
    assert RECORDS[0]["go"].startswith("go1.")
    kinds = {case["kind"] for case in CASES}
    assert kinds == {
        "match",
        "split",
        "replace",
        "escape",
        "compile",
        "refuse",
    }


def test_every_pattern_the_dialect_takes_go_takes() -> None:
    refused = [
        case["pattern"]
        for case in CASES
        if case["kind"] not in ("refuse", "escape") and "error" in case
    ]
    assert refused == []


def test_every_answer_is_gos() -> None:
    differ = []
    for case in CASES:
        if case["kind"] in ("compile", "refuse") or key(case) in KNOWN:
            continue
        answer = ours(case)
        if answer != gos(case):
            differ.append((case, answer))
    assert differ == [], differ[:10]


def test_extract_and_test_agree_with_gos_first_match() -> None:
    differ = []
    for case in CASES:
        if case["kind"] != "match":
            continue
        found = case["matches"]
        first = shaped(found[0]) if found else None
        answers = (
            regex.extract(case["pattern"], case["text"]),
            regex.test(case["pattern"], case["text"]),
        )
        if answers != (first, bool(found)):
            differ.append((case, answers))
    assert differ == [], differ[:10]


def test_each_known_difference_still_differs() -> None:
    found = {key(case): case for case in CASES if key(case) in KNOWN}
    assert found.keys() == KNOWN.keys()
    for name, case in found.items():
        expected, _ = KNOWN[name]
        assert ours(case) == expected
        assert gos(case) != expected


def test_the_patterns_at_the_limits_are_taken_by_both() -> None:
    for case in CASES:
        if case["kind"] == "compile":
            assert case.get("taken") is True, case
            found = regex.compiled(case["pattern"])
            assert isinstance(found, regex.Compiled), case


def test_a_refused_pattern_is_refused_whatever_go_does() -> None:
    taken = [
        case["pattern"]
        for case in CASES
        if case["kind"] == "refuse"
        and isinstance(regex.compiled(case["pattern"]), regex.Compiled)
    ]
    assert taken == []
