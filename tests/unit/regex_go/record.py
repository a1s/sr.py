r"""Record what Go's ``regexp`` answers for the ``regex`` cases.

Run it with Go on the PATH when a case is added or the dialect
changes, from the repository's root::

    python -m tests.unit.regex_go.record

It writes ``answers.jsonl`` beside this file, which is then committed,
and tests/unit/test_regex_against_go.py holds the ``regex`` module to
it.  Use the Go the Go engine is built with: the file's first line
says which one recorded it.

The cases are the hand-picked ones below and a fixed set of random
patterns.  A random pattern is kept only when the dialect takes it,
since a refusal has no answer to compare, so a change that makes
the dialect refuse more shows in the file as cases that went away.
``--count`` and ``--output`` record a larger random set elsewhere,
for a one-off search.

"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from sr.expr import regex

HERE = Path(__file__).resolve().parent
ANSWERS = HERE / "answers.jsonl"

# The random patterns: how many, and the seed that picks them.
COUNT = 120
SEED = 2026

BACKSLASH = "\\"
KELVIN = chr(0x212A)
LONG_S = chr(0x17F)
SHARP_S = chr(0xDF)
CAPITAL_SHARP_S = chr(0x1E9E)
DOTLESS_I = chr(0x131)
DOTTED_I = chr(0x130)
SIGMA = chr(0x3C3)
FINAL_SIGMA = chr(0x3C2)
CAPITAL_SIGMA = chr(0x3A3)
MICRO = chr(0xB5)
MU = chr(0x3BC)
CAPITAL_MU = chr(0x39C)
S_CARON = chr(0x161)
CAPITAL_S_CARON = chr(0x160)
ARABIC_THREE = chr(0x663)
NO_BREAK = chr(0xA0)
EURO = chr(0x20AC)
TITLE_DZ = chr(0x1C5)
UNASSIGNED = chr(0x378)
PRIVATE = chr(0xE000)
GRINNING = chr(0x1F600)

# Patterns and the texts each is matched against: the meanings
# doc/expressions.md#patterns fixes, folding, flags, classes,
# empty matches, and the shapes of groups.
MATCHES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("a$", ("a\n", "a")),
    (r"a\z", ("a\n",)),
    ("(?m)a$", ("a\n", "b\na\nc")),
    ("(?m)^b", ("a\rb", "a\nb")),
    (".", ("\n", "\r")),
    ("(?s).", ("\n",)),
    (r"\d", (ARABIC_THREE, "7")),
    (r"\s", ("\v", NO_BREAK, "\f", "\t ")),
    (r"\w", (CAPITAL_S_CARON, "_")),
    (r"\b", ("a" + S_CARON, "ab cd")),
    (r"\B", ("ab", " ", "")),
    ("(?i)k", (KELVIN, "K")),
    ("(?i)s", (LONG_S,)),
    ("(?i)i", (DOTLESS_I, DOTTED_I, "I")),
    ("(?i)ss", (SHARP_S, "SS")),
    ("(?i)" + SHARP_S, (CAPITAL_SHARP_S,)),
    ("(?i)" + SIGMA, (FINAL_SIGMA, CAPITAL_SIGMA)),
    ("(?i)" + MICRO, (MU, CAPITAL_MU)),
    ("(?i)[^k]", ("K", KELVIN, "x")),
    (r"(?i)\W", ("k", KELVIN, "-")),
    ("(?i)[k-s]", (KELVIN, LONG_S, "S")),
    (r"(?i)\p{Lu}", ("a",)),
    (r"(?i)\p{^Lu}", ("a", "A", "1")),
    (r"(?i)\P{Lu}", ("a", "A")),
    (r"(?i)[^\p{Lu}]", ("a", "1")),
    ("(a(?i)b|c)d", ("aBd", "Cd", "cD")),
    ("^(a(?i)b|c)d$", ("cD", "aBd")),
    ("(?i:a)(?-i)b(?s:.)", ("Ab\n", "AB\n")),
    ("(?im)^A$", ("x\na\n",)),
    ("[]a]", ("]",)),
    ("[a-]", ("-",)),
    (r"[\w-]", ("-",)),
    ("[a&&b]", ("&",)),
    (r"\p{L}", (CAPITAL_S_CARON, "1")),
    (r"\p{Ll}", (CAPITAL_S_CARON,)),
    (r"\p{LC}", (TITLE_DZ,)),
    (r"\p{Cn}", (UNASSIGNED,)),
    (r"\p{C}", (UNASSIGNED, "\x00")),
    (r"\p{Co}", (PRIVATE,)),
    (r"\p{Nd}\p{N}", ("7" + ARABIC_THREE,)),
    (r"\p{Zs}", (NO_BREAK,)),
    (r"\p{Sc}", (EURO,)),
    (r"\p{^L}", ("1", "a")),
    (r"\P{^L}", ("a", "1")),
    (r"\p{Any}", ("\n",)),
    (r"\p{^Any}", ("a",)),
    (r"[\p{^L}]", ("1", "a")),
    (r"\x{1F600}", (GRINNING,)),
    (r"\x41\x{42}", ("AB",)),
    (r"\a\f\t\n\r\v", ("\a\f\t\n\r\v",)),
    (r"\.\+\*\?\(\)\|\[\]\{\}\^\$\\", (".+*?()|[]{}^$" + BACKSLASH,)),
    ("x*", ("abxd", "axb")),
    ("|a", ("aa",)),
    ("a|", ("aa",)),
    ("a*?", ("aa",)),
    ("a*", ("aab",)),
    ("", (CAPITAL_S_CARON + "a",)),
    ("(?m)^", ("a\nb\n",)),
    ("(?m)$", ("a\nb\n",)),
    (r"^?\b?a\B{0,1}$?", ("a",)),
    (r"\d+", ("a12b345", "ab")),
    (r"(\d+)kg", ("5kg",)),
    ("(a)|b", ("b",)),
    ("(a*)?", ("b",)),
    ("(a|b)*", ("ab",)),
    ("(a+)(b+)?", ("aac",)),
    ("(a|ab)(c|bcd)(d*)", ("abcd",)),
    ("((a)|b)+", ("ab",)),
    ("(?:(a)|(b))+", ("ab",)),
    ("(a+?)(a*)", ("aaa",)),
    ("(?m)(^.*$)", ("ab\r\ncd",)),
    ("(?P<x>a)(?<y>b)", ("ab",)),
    (r"(\w+\s*)*", ("ab cd",)),
    (r"(?:\d+,)*\d+", ("1,2,3",)),
    (r"(?:a*b)+", ("aabb",)),
    (r"^\d{4}$", ("2005", "2005\n")),
    (r"(\d{4})-(\d{2})", ("2005-05-24",)),
    (r"(\w+)=(\w+)", ("a=1, b=2",)),
)

# Patterns at the dialect's limits, which both must take.
COMPILES: tuple[str, ...] = (
    "a{1000}",
    "(a{10}){100}",
    "(a{400,}){2}",
    "(a*b){1000}",
    "(a{1000}|b{1000})",
    "(" * 100 + "a" + ")" * 100,
)

# Patterns the dialect refuses: some Go refuses too,
# and the rest are the dialect's own refusals, which Go takes.
REFUSALS: tuple[str, ...] = (
    "a{1001}",
    "(a{10}){101}",
    "(a{2,1000}){2}",
    "(a{600,}){2}",
    "(",
    "[a",
    "a)",
    "*a",
    "a**",
    "x{2}{3}",
    r"\8",
    "(?P<n>a)(?P<n>b)",
    r"\p{^}",
    r"\p{^^L}",
    r"\x{110000}",
    "[z-a]",
    "a{3,2}",
    "(?z)",
    r"\Z",
    "(?i",
    r"(a)\1",
    "(?=a)",
    "(?<=a)",
    "(?>a)",
    "a*+",
    r"(?:\d*|[a-z])+",
    r"(?:x?|y)*",
    r"(\d*)+",
    r"(a*)+b",
    r"(a*){0,2}b",
    r"\b+",
    "^{2}",
    "(?:)*",
    r"\Qa\E",
    "[[:alpha:]]",
    r"\pL",
    r"\p{Greek}",
    r"\p{Letter}",
    r"\p{lu}",
    r"\p{ASCII}",
    r"\p{Assigned}",
    "(?U)a",
    r"\101",
    r"\0",
    r"[\d-z]",
    "[a-c-e]",
    "a(?i)+",
    "(?)a",
    "a{,3}",
    "{",
    r"\x{D800}",
    "(" * 101 + ")" * 101,
    BACKSLASH + "u0041",
    r"\C",
)

# A pattern, a text, and the text is cut at the pattern's matches.
SPLITS: tuple[tuple[str, str], ...] = (
    (r"[,;]\s*", "a, b;c"),
    ("x*", "axb"),
    (",", "a,b,"),
    (",", ""),
    ("x*", ""),
    ("", "abc"),
    ("", ""),
    ("a", "a"),
    ("b*", "ab"),
    ("(,)", "a,b"),
    ("^", "ab"),
    ("$", "ab"),
    (r"\b", "ab cd"),
    ("(?m)$", "a\nb\n"),
)

# A pattern, a text, and what each match is replaced with.
REPLACEMENTS: tuple[tuple[str, str, str], ...] = (
    (r"\s+", "a  b   c", " "),
    (r"(\d{2})\.(\d{2})\.(\d{4})", "24.05.2005", "$3-$2-$1"),
    ("x*", "abxd", "-"),
    ("", "abc", "-"),
    ("a(b)?", "a ab", "[${1}]"),
    (r"(?P<y>\d+)", "a1b22", "<${y}>"),
    ("a", "aa", "$$"),
    ("a", "aa", "${0}${0}"),
    ("(a)(b)?", "ab a", "$2$1"),
    (r"(\w+)", "ab", BACKSLASH + "$1"),
    ("(a)", "a", "${1}0"),
    ("(a)", "a", "$1x"),
)

ESCAPES: tuple[str, ...] = (
    "a.b*c",
    r"\.+*?()|[]{}^$",
    "plain",
    CAPITAL_S_CARON + "-#&~ ",
    "",
)

# What a random pattern is built from.
ATOMS: tuple[str, ...] = (
    *"abcA1_ -.",
    r"\d",
    r"\w",
    r"\s",
    r"\W",
    "[ab]",
    "[^a]",
    "[a-c1]",
    r"[\w-]",
    "^",
    "$",
    r"\b",
    r"\B",
    r"\A",
    r"\z",
    r"\p{Lu}",
    r"\P{L}",
    "k",
    "s",
    KELVIN,
    LONG_S,
    SHARP_S,
)
FLAGS: tuple[str, ...] = ("(?i)", "(?m)", "(?s)", "(?-i)")
OPENINGS: tuple[str, ...] = ("(", "(", "(?:", "(?i:", "(?s:", "(?m:", "")
QUANTIFIERS: tuple[str, ...] = (
    "*",
    "+",
    "?",
    "{2}",
    "{0,2}",
    "{1,}",
    "*?",
    "+?",
    "??",
    "{1,3}?",
)
TEXTS: tuple[str, ...] = (
    "",
    "a",
    "ab",
    "aab",
    "abc",
    "aAb",
    "a\nb",
    "ba_1 a",
    "AB-ab\n",
    "  a.b  ",
    "aaa",
    "abcabc",
    "1a2b",
    "c-b_a",
    KELVIN + "k S" + LONG_S,
    SHARP_S + "ss" + CAPITAL_SHARP_S,
)


def random_part(rng: random.Random, depth: int, names: list[str]) -> str:
    """Return one random part of a pattern.

    Args:
        rng: Where the choices come from.
        depth: How deep in groups the part is.
        names: The group names used so far, added to as names are used.

    """
    roll = rng.random()
    if depth >= 3 or roll < 0.4:
        part = rng.choice(ATOMS)
    elif roll < 0.6:
        count = rng.randint(2, 3)
        parts = [random_part(rng, depth + 1, names) for _ in range(count)]
        return "".join(parts)
    elif roll < 0.7:
        return rng.choice(FLAGS)
    else:
        opening = rng.choice(OPENINGS)
        if not opening:
            names.append(f"g{len(names)}")
            opening = f"(?P<{names[-1]}>"
        count = rng.choice((1, 1, 2, 3))
        options = [random_part(rng, depth + 1, names) for _ in range(count)]
        part = opening + "|".join(options) + ")"
    if rng.random() < 0.45:
        part += rng.choice(QUANTIFIERS)
    return part


def random_cases(count: int, seed: int) -> list[dict[str, Any]]:
    """Return cases for random patterns the dialect takes.

    Each pattern is matched against two texts, cut at one, and
    replaced in one, with a replacement that names a group it has.

    Args:
        count: How many patterns.
        seed: The seed that picks them.

    """
    rng = random.Random(seed)  # noqa: S311 -- test data, not a secret
    seen: set[str] = set()
    cases: list[dict[str, Any]] = []
    while len(seen) < count:
        names: list[str] = []
        pattern = random_part(rng, 0, names)
        found = regex.compiled(pattern)
        if pattern in seen or not isinstance(found, regex.Compiled):
            continue
        seen.add(pattern)
        for text in rng.sample(TEXTS, 2):
            cases.append({"kind": "match", "pattern": pattern, "text": text})
        cut = rng.choice(TEXTS)
        cases.append({"kind": "split", "pattern": pattern, "text": cut})
        choices = ["<${0}>", "$$", "-"]
        numbers = range(1, found.groups + 1)
        choices += [f"[${{{number}}}]" for number in numbers]
        choices += [f"${{{name}}}" for name in found.names]
        cases.append(
            {
                "kind": "replace",
                "pattern": pattern,
                "text": rng.choice(TEXTS),
                "replacement": rng.choice(choices),
            }
        )
    return cases


def chosen_cases() -> list[dict[str, Any]]:
    """Return the hand-picked cases."""
    cases: list[dict[str, Any]] = []
    for pattern, texts in MATCHES:
        for text in texts:
            cases.append({"kind": "match", "pattern": pattern, "text": text})
    cases.extend({"kind": "compile", "pattern": each} for each in COMPILES)
    cases.extend({"kind": "refuse", "pattern": each} for each in REFUSALS)
    for pattern, text in SPLITS:
        cases.append({"kind": "split", "pattern": pattern, "text": text})
    cases.extend(
        {
            "kind": "replace",
            "pattern": pattern,
            "text": text,
            "replacement": replacement,
        }
        for pattern, text, replacement in REPLACEMENTS
    )
    cases.extend({"kind": "escape", "text": text} for text in ESCAPES)
    return cases


def main() -> int:
    """Make the cases, have Go answer them, and say how many."""
    parser = argparse.ArgumentParser(description="Record Go's regex answers.")
    parser.add_argument("--count", type=int, default=COUNT)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--output", type=Path, default=ANSWERS)
    options = parser.parse_args()
    go = shutil.which("go")
    if go is None:
        print("the go toolchain is needed to record answers")
        return 1
    cases = chosen_cases() + random_cases(options.count, options.seed)
    lines = b"".join(json.dumps(case).encode() + b"\n" for case in cases)
    subprocess.run(  # noqa: S603 -- the argv is ours, no shell
        [go, "run", "record.go", str(options.output.resolve())],
        input=lines,
        cwd=HERE,
        check=True,
    )
    print(f"{len(cases)} cases recorded in {options.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
