r"""The ``regex`` module: RE2 patterns, checked, then matched by ``re``.

doc/expressions.md#regex says what a pattern may contain and what
each function returns.  The syntax is RE2's with a list of refusals,
and where Python's ``re`` would read the same text another way,
the answer is Go's.  Three steps:

1. **Parse** the pattern into a tree, refusing what the dialect refuses.
   The flags are applied as the parse goes, so the tree has none:
   a character under ``i`` is already the set of its fold group, ``.``
   under ``s`` is every character, and ``$`` under ``m`` is a line end.
2. **Translate** the tree into a Python ``re`` pattern that uses
   nothing whose meaning depends on a flag or on ``re``'s own tables:
   classes of explicit code points rather than ``\w`` or ``IGNORECASE``,
   and ``\A`` and ``\Z`` rather than ``^`` and ``$``.  The code points
   of a category or a fold group come from the interpreter's Unicode
   database, so they follow its Unicode version, as the doc says.
3. **Match** with ``re``, walking the text by the dialect's own rule
   for empty matches, which is Go's, rather than ``finditer``'s.

The tree is the boundary on purpose.  ``re`` backtracks, so a pattern
such as ``(a+)+$`` takes time exponential in the text, and a matcher
of the engine's own could replace the third step behind the same parser.

"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache, lru_cache
from typing import Any, Final, NamedTuple

from sr.errors import ExpressionError
from sr.expr.values import Namespace, starlark_repr, type_name

__all__ = [
    "REGEX",
    "PatternError",
    "fold_groups",
    "parse",
    "translate",
]

# The largest code point, and the surrogates no string holds.
LAST: Final = 0x10FFFF
SURROGATE_FIRST: Final = 0xD800
SURROGATE_LAST: Final = 0xDFFF

# What the dialect refuses past: the largest repetition count, the product
# of counts along any nesting path, which is Go's limit, and how deep
# groups may nest, which is well under both libraries' own limits.
MOST_COUNT: Final = 1000
MOST_DEPTH: Final = 100

# No code point at or above this has a case mapping, so the fold table
# stops here.  tests/unit/test_regex.py holds the interpreter to it.
FOLD_LIMIT: Final = 0x20000

DIGITS: Final = frozenset("0123456789")
HEX_DIGITS: Final = frozenset("0123456789abcdefABCDEF")

# The general categories `\p{..}` takes, by their short names,
# as Go 1.26 has them: `Cn` is the unassigned code points and is
# part of `C`, and `LC` is the cased letters, `Lu`, `Ll`, and `Lt`.
CATEGORIES: Final = frozenset(
    (
        "C Cc Cf Cn Co Cs  L LC Ll Lm Lo Lt Lu  M Mc Me Mn  N Nd Nl No"
        "  P Pc Pd Pe Pf Pi Po Ps  S Sc Sk Sm So  Z Zl Zp Zs"
    ).split()
)

# The characters `regex.escape` puts a backslash before,
# which are the ones Go's `regexp.QuoteMeta` escapes.
SPECIAL: Final = frozenset("\\.+*?()|[]{}^$")

# The single-character escapes, in a class and out of one.
CONTROL_ESCAPES: Final = {
    "a": 0x07,
    "f": 0x0C,
    "t": 0x09,
    "n": 0x0A,
    "r": 0x0D,
    "v": 0x0B,
}

# Why a backslash and a letter the dialect does not take is refused.
# A letter in neither this table nor the grammar gets a plain refusal.
REFUSED_ESCAPES: Final = {
    "Q": "\\Q...\\E is not available; use regex.escape",
    "E": "\\Q...\\E is not available; use regex.escape",
    "Z": "\\Z is not available; write \\z",
    "u": "\\u is not available; write \\x{...}",
    "U": "\\U is not available; write \\x{...}",
    "N": "\\N is not available; write \\x{...}",
}

# Why a group construct after `(?` is refused, by what follows the `?`.
# Longer keys come first, so that `<=` is found before `<`.
REFUSED_GROUPS: Final = (
    ("<=", "lookbehind is not available"),
    ("<!", "lookbehind is not available"),
    ("=", "lookahead is not available"),
    ("!", "lookahead is not available"),
    (">", "atomic groups are not available"),
    ("#", "comments are not available"),
    ("(", "conditionals are not available"),
    ("P=", "backreferences are not available"),
    ("'", "a named group is written (?P<name>...) or (?<name>...)"),
)

FLAG_LETTERS: Final = frozenset("ims")
REFUSED_FLAGS: Final = frozenset("xaLuU")

GROUP_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# The code points `\d`, `\s` and `\w` stand for: ASCII only, as in Go.
DIGIT: Final = ((0x30, 0x39),)
SPACE: Final = ((0x09, 0x0A), (0x0C, 0x0D), (0x20, 0x20))
WORD: Final = ((0x30, 0x39), (0x41, 0x5A), (0x5F, 0x5F), (0x61, 0x7A))
PERL_CLASSES: Final = {"d": DIGIT, "s": SPACE, "w": WORD}

Ranges = tuple[tuple[int, int], ...]


class PatternError(Exception):
    """A pattern the dialect refuses, and where in it the trouble begins.

    Attributes:
        message: What is wrong, without the pattern.
        offset: The codepoint the refused construct begins at.

    """

    def __init__(self, message: str, offset: int) -> None:
        """Hold a refusal and its offset.

        Args:
            message: What is wrong.
            offset: Where in the pattern.

        """
        super().__init__(message)
        self.message = message
        self.offset = offset


# -------- sets of code points --------


def normalized(pairs: Iterable[tuple[int, int]]) -> Ranges:
    """Return inclusive ranges sorted and merged, without the surrogates.

    No string holds a surrogate, so a set that names one would only
    put a code point into a Python pattern that no text can match.

    Args:
        pairs: Inclusive ranges, in any order, overlapping or not.

    """
    merged: list[list[int]] = []
    for low, high in sorted(pairs):
        if merged and low <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    kept: list[tuple[int, int]] = []
    for low, high in merged:
        if high < SURROGATE_FIRST or low > SURROGATE_LAST:
            kept.append((low, high))
            continue
        if low < SURROGATE_FIRST:
            kept.append((low, SURROGATE_FIRST - 1))
        if high > SURROGATE_LAST:
            kept.append((SURROGATE_LAST + 1, high))
    return tuple(kept)


def complement(ranges: Ranges) -> Ranges:
    """Return every code point a set of ranges leaves out.

    Args:
        ranges: Normalized ranges.

    """
    gaps: list[tuple[int, int]] = []
    start = 0
    for low, high in ranges:
        if low > start:
            gaps.append((start, low - 1))
        start = high + 1
    if start <= LAST:
        gaps.append((start, LAST))
    return normalized(gaps)


ALL: Final = normalized([(0, LAST)])
NOT_NEWLINE: Final = complement(((0x0A, 0x0A),))


# -------- Unicode tables --------


def folded(point: int) -> int:
    """Return the code point one folds to under simple case folding.

    Python has no simple-folding table of its own, but its full folding
    agrees with the simple one wherever the full one is one character,
    and its lowercase mapping covers the rest.  Over every code point,
    that gives exactly the fold groups Go's ``unicode.SimpleFold`` does,
    for every character the two engines' Unicode versions both have.

    Args:
        point: The code point.

    """
    char = chr(point)
    for spelled in (char.casefold(), char.lower()):
        if len(spelled) == 1:
            return ord(spelled)
    return point


@cache
def fold_groups() -> tuple[tuple[int, ...], ...]:
    """Return every set of two or more code points that fold together."""
    targets: dict[int, list[int]] = {}
    for point in range(FOLD_LIMIT):
        if SURROGATE_FIRST <= point <= SURROGATE_LAST:
            continue
        targets.setdefault(folded(point), []).append(point)
    return tuple(tuple(group) for group in targets.values() if len(group) > 1)


@cache
def fold_index() -> tuple[tuple[int, ...], Mapping[int, tuple[int, ...]]]:
    """Return every code point that folds with another, and its group.

    The code points come sorted, so that the ones inside a range
    are found by bisection rather than by a scan of every group.

    """
    groups = {point: group for group in fold_groups() for point in group}
    return tuple(sorted(groups)), groups


def fold_closed(ranges: Ranges) -> Ranges:
    """Return a set with every code point that folds with one in it.

    Args:
        ranges: Normalized ranges.

    """
    points, groups = fold_index()
    extra: list[tuple[int, int]] = []
    for low, high in ranges:
        first = bisect_left(points, low)
        last = bisect_right(points, high)
        for point in points[first:last]:
            extra.extend((member, member) for member in groups[point])
    if not extra:
        return ranges
    return normalized((*ranges, *extra))


@cache
def category_table() -> Mapping[str, Ranges]:
    r"""Return the code points of each general category ``\p{..}`` takes.

    Read from the interpreter's own Unicode database, in one pass,
    the first time a pattern names a category.

    """
    found: dict[str, list[tuple[int, int]]] = {}
    current = unicodedata.category(chr(0))
    start = 0
    for point in range(1, LAST + 1):
        name = unicodedata.category(chr(point))
        if name != current:
            found.setdefault(current, []).append((start, point - 1))
            current, start = name, point
    found.setdefault(current, []).append((start, LAST))
    table = {
        name: normalized(found.get(name, ()))
        for name in CATEGORIES
        if len(name) == 2 and name != "LC"
    }
    table["LC"] = normalized((*table["Lu"], *table["Ll"], *table["Lt"]))
    for letter in "CLMNPSZ":
        table[letter] = normalized(
            pair
            for name, ranges in list(table.items())
            if len(name) == 2 and name[0] == letter and name != "LC"
            for pair in ranges
        )
    return table


# -------- the tree --------


@dataclass(frozen=True, slots=True)
class Chars:
    """One character out of a set, as a literal, a class, or ``.`` is.

    Attributes:
        ranges: The set, as normalized ranges.

    """

    ranges: Ranges


@dataclass(frozen=True, slots=True)
class Anchor:
    """A position rather than a character.

    Attributes:
        kind: One of the keys of :data:`ANCHORS`.

    """

    kind: str


@dataclass(frozen=True, slots=True)
class Group:
    """A parenthesized part of the pattern.

    Attributes:
        body: What is inside.
        index: The group's number, or ``None`` if it captures nothing.
        name: The group's name, if it has one.

    """

    body: Node
    index: int | None
    name: str | None


@dataclass(frozen=True, slots=True)
class Sequence:
    """Parts matched one after another.

    Attributes:
        items: The parts, of which there may be none.

    """

    items: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Choice:
    """Alternatives, the first that leads to a match winning.

    Attributes:
        options: Two or more alternatives.

    """

    options: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Repeat:
    """A part matched a number of times.

    Attributes:
        body: The part.
        low: The fewest times.
        high: The most times, or ``None`` for no limit.
        greedy: Whether the most times are tried first.
        counted: Whether the count was written in braces,
            which is what counts toward the limit on nested counts.

    """

    body: Node
    low: int
    high: int | None
    greedy: bool
    counted: bool


Node = Chars | Anchor | Group | Sequence | Choice | Repeat

# The four sides of an ASCII word boundary, in Python's lookarounds,
# which the dialect does not take but its translation may use.
WORD_CLASS: Final = "[0-9A-Za-z_]"
AFTER_WORD: Final = f"(?<={WORD_CLASS})"
AFTER_OTHER: Final = f"(?<!{WORD_CLASS})"
BEFORE_WORD: Final = f"(?={WORD_CLASS})"
BEFORE_OTHER: Final = f"(?!{WORD_CLASS})"
ON_BOUNDARY: Final = (AFTER_WORD + BEFORE_OTHER, AFTER_OTHER + BEFORE_WORD)
OFF_BOUNDARY: Final = (AFTER_WORD + BEFORE_WORD, AFTER_OTHER + BEFORE_OTHER)

# Each anchor as the Python pattern that has the dialect's meaning.
ANCHORS: Final = {
    "text-start": r"\A",
    "text-end": r"\Z",
    "line-start": r"(?<![^\n])",
    "line-end": r"(?![^\n])",
    "word-boundary": "(?:" + "|".join(ON_BOUNDARY) + ")",
    "not-word-boundary": "(?:" + "|".join(OFF_BOUNDARY) + ")",
}


def weight(node: Node) -> int:
    """Return the largest product of brace counts along any nesting path.

    Go refuses a pattern where this passes 1000.
    A range counts its upper bound and ``{n,}`` counts ``n``.
    ``*``, ``+`` and ``?`` do not count.

    Args:
        node: The part of the tree.

    """
    if isinstance(node, Repeat):
        inner = weight(node.body)
        if not node.counted:
            return inner
        return (node.low if node.high is None else node.high) * inner
    if isinstance(node, Group):
        return weight(node.body)
    if isinstance(node, Sequence):
        return max((weight(item) for item in node.items), default=1)
    if isinstance(node, Choice):
        return max(weight(option) for option in node.options)
    return 1


def nullable(node: Node) -> bool:
    """Report whether a part of the tree can match empty text.

    A loop whose body can match empty is where ``re`` and Go part ways:
    ``re`` stops repeating once a turn matches empty, Go does not, and
    the two then capture different text or end the match elsewhere.

    Args:
        node: The part of the tree.

    """
    if isinstance(node, Chars):
        return False
    if isinstance(node, Anchor):
        return True
    if isinstance(node, Group):
        return nullable(node.body)
    if isinstance(node, Sequence):
        return all(nullable(item) for item in node.items)
    if isinstance(node, Choice):
        return any(nullable(option) for option in node.options)
    return node.low == 0 or nullable(node.body)


# -------- the parser --------


class Flags(NamedTuple):
    """The flags in force at a point of the pattern.

    Attributes:
        fold: ``i``, ignore case.
        lines: ``m``, ``^`` and ``$`` at line ends too.
        dots: ``s``, ``.`` matches a newline too.

    """

    fold: bool
    lines: bool
    dots: bool


NO_FLAGS: Final = Flags(fold=False, lines=False, dots=False)


class Parser:
    """A recursive-descent reader of one pattern.

    Attributes:
        pattern: The pattern.
        position: The codepoint being read.
        groups: How many capturing groups have opened so far.
        names: Each group name, and the number of its group.
        depth: How many groups are open at the position.

    """

    def __init__(self, pattern: str) -> None:
        """Start reading a pattern.

        Args:
            pattern: The pattern.

        """
        self.pattern = pattern
        self.position = 0
        self.groups = 0
        self.names: dict[str, int] = {}
        self.depth = 0

    def peek(self, ahead: int = 0) -> str:
        """Return the character some way ahead, or ``""`` past the end.

        Args:
            ahead: How far past the position.

        """
        index = self.position + ahead
        return self.pattern[index] if index < len(self.pattern) else ""

    def parse(self) -> Node:
        """Return the tree of the whole pattern.

        Raises:
            PatternError: The pattern is not one the dialect takes.

        """
        tree = self.choice(NO_FLAGS)
        if self.position < len(self.pattern):
            raise PatternError("unexpected )", self.position)
        return tree

    def choice(self, flags: Flags) -> Node:
        """Read alternatives up to a ``)`` or the end.

        A flag group without a colon carries across ``|``: it lasts to
        the end of the group it is in, as Go has it.

        Args:
            flags: The flags in force where the alternatives begin.

        """
        options: list[Node] = []
        while True:
            option, flags = self.sequence(flags)
            options.append(option)
            if self.peek() != "|":
                break
            self.position += 1
        return options[0] if len(options) == 1 else Choice(tuple(options))

    def sequence(self, flags: Flags) -> tuple[Node, Flags]:
        """Read parts up to a ``|``, a ``)``, or the end.

        Args:
            flags: The flags in force where the sequence begins.

        Returns:
            The sequence, and the flags in force where it ends.

        """
        items: list[Node] = []
        while True:
            char = self.peek()
            if char in ("", "|", ")"):
                break
            if char == "(" and self.peek(1) == "?":
                changed = self.flag_group(flags)
                if changed is not None:
                    if self.repeats_here():
                        raise PatternError(
                            "a flag group cannot be repeated",
                            self.position,
                        )
                    flags = changed
                    continue
            start = self.position
            items.append(self.repetition(self.atom(flags), start))
        if len(items) == 1:
            return items[0], flags
        return Sequence(tuple(items)), flags

    def flag_group(self, flags: Flags) -> Flags | None:
        """Read a ``(?flags)`` group, or leave any other group alone.

        Args:
            flags: The flags in force before the group.

        Returns:
            The flags in force after it, or ``None`` when the group
            at the position is not a flag group without a colon.

        """
        flagged = self.flags_ahead(flags, self.position + 2)
        if flagged is None or flagged[1] != ")":
            return None
        changed, _, end = flagged
        self.position = end + 1
        return changed

    def flags_ahead(
        self,
        flags: Flags,
        start: int,
    ) -> tuple[Flags, str, int] | None:
        """Read the flag letters of a group, if what follows is some.

        Args:
            flags: The flags in force before the group.
            start: Where the letters would begin, just past ``(?``.

        Returns:
            The flags they leave in force, the ``)`` or ``:`` that ends
            them, and its offset; ``None`` when no letter or ``-``
            begins there.

        Raises:
            PatternError: The letters are not ones the dialect takes.

        """
        pattern = self.pattern
        index = start
        seen: set[str] = set()
        turning_on = True
        on: set[str] = set()
        off: set[str] = set()
        after_dash = 0
        while index < len(pattern) and pattern[index] not in (")", ":"):
            char = pattern[index]
            if char == "-" and turning_on:
                turning_on = False
            elif char in FLAG_LETTERS:
                if char in seen:
                    raise PatternError(f"flag {char} is given twice", index)
                seen.add(char)
                (on if turning_on else off).add(char)
                if not turning_on:
                    after_dash += 1
            elif char in REFUSED_FLAGS:
                raise PatternError(f"flag {char} is not available", index)
            elif index == start:
                return None
            else:
                raise PatternError("unknown flag group", start - 2)
            index += 1
        if index == start:
            if index < len(pattern) and pattern[index] == ")":
                raise PatternError("a flag group needs a flag", start - 2)
            return None
        if index >= len(pattern):
            raise PatternError("missing )", start - 2)
        if not turning_on and after_dash == 0:
            raise PatternError(
                "a - in a flag group needs a flag after it",
                start - 2,
            )
        changed = Flags(
            fold=("i" in on) or (flags.fold and "i" not in off),
            lines=("m" in on) or (flags.lines and "m" not in off),
            dots=("s" in on) or (flags.dots and "s" not in off),
        )
        return changed, pattern[index], index

    def repetition(self, atom: Node, start: int) -> Node:
        """Read the repetition after an atom, if there is one.

        An atom that can match empty text may repeat at most once,
        as with ``?`` or ``{0,1}``.  Past that, ``re`` and Go give
        different answers, as :func:`nullable` says.

        Args:
            atom: The atom just read.
            start: Where the atom began.

        """
        char = self.peek()
        if char not in ("*", "+", "?", "{"):
            return atom
        at = self.position
        counted = char == "{"
        if counted:
            low, high = self.count()
        else:
            low, high = {"*": (0, None), "+": (1, None), "?": (0, 1)}[char]
            self.position += 1
        greedy = True
        if self.peek() == "?":
            greedy = False
            self.position += 1
        repeated = Repeat(atom, low, high, greedy, counted)
        if counted and weight(repeated) > MOST_COUNT:
            raise PatternError(
                "nested repetition counts multiply past 1000",
                at,
            )
        if (high is None or high > 1) and nullable(atom):
            raise PatternError(
                "a part that can match empty text cannot be repeated"
                " more than once; write it to need a character,"
                " as (?:a+|b)* rather than (?:a*|b)*",
                at,
            )
        if self.peek() in ("*", "+", "?", "{"):
            raise PatternError("nested repetition operator", self.position)
        return repeated

    def count(self) -> tuple[int, int | None]:
        """Read a ``{n}``, ``{n,}``, or ``{n,m}`` at the position.

        Raises:
            PatternError: The brace does not begin a count,
                or the count is not one the dialect takes.

        """
        start = self.position
        refusal = PatternError(
            "a { that does not begin a count must be written \\{", start
        )
        index = start + 1
        low_digits = self.digits_at(index)
        if not low_digits:
            raise refusal
        index += len(low_digits)
        low = int(low_digits)
        high: int | None = low
        if self.char_at(index) == ",":
            index += 1
            high_digits = self.digits_at(index)
            index += len(high_digits)
            high = int(high_digits) if high_digits else None
        if self.char_at(index) != "}":
            raise refusal
        if low > MOST_COUNT or (high is not None and high > MOST_COUNT):
            raise PatternError("a repetition count above 1000", start)
        if high is not None and high < low:
            raise PatternError(
                "a repetition count whose range is reversed",
                start,
            )
        self.position = index + 1
        return low, high

    def char_at(self, index: int) -> str:
        """Return the character at an offset, or ``""`` past the end.

        Args:
            index: The offset.

        """
        return self.pattern[index] if index < len(self.pattern) else ""

    def digits_at(self, index: int) -> str:
        """Return the run of ASCII digits starting at an offset.

        Args:
            index: The offset.

        """
        end = index
        while self.char_at(end) in DIGITS:
            end += 1
        return self.pattern[index:end]

    def repeats_here(self) -> bool:
        """Report whether a repetition operator is at the position.

        A ``{`` counts when a digit follows it.
        Whether it is a whole count is for :meth:`count` to say.

        """
        char = self.peek()
        if char == "{":
            return bool(self.digits_at(self.position + 1))
        return char in ("*", "+", "?")

    def atom(self, flags: Flags) -> Node:
        """Read one atom: a character, a class, an anchor, or a group.

        Args:
            flags: The flags in force.

        """
        char = self.peek()
        start = self.position
        if char == "(":
            return self.group(flags)
        if char == "[":
            return self.char_class(flags)
        if self.repeats_here():
            raise PatternError(
                "missing argument to repetition operator",
                start,
            )
        if char == "{":
            raise PatternError(
                "a { that does not begin a count must be written \\{", start
            )
        self.position += 1
        if char == ".":
            return Chars(ALL if flags.dots else NOT_NEWLINE)
        if char == "^":
            return Anchor("line-start" if flags.lines else "text-start")
        if char == "$":
            return Anchor("line-end" if flags.lines else "text-end")
        if char == "\\":
            return self.escape(flags, start)
        return literal(ord(char), flags)

    def escape(self, flags: Flags, start: int) -> Node:
        """Read what follows a backslash outside a class.

        Args:
            flags: The flags in force.
            start: Where the backslash is.

        """
        char = self.peek()
        anchor = {
            "A": "text-start",
            "z": "text-end",
            "b": "word-boundary",
            "B": "not-word-boundary",
        }.get(char)
        if anchor is not None:
            self.position += 1
            return Anchor(anchor)
        found = self.escaped(flags, start)
        if isinstance(found, int):
            return literal(found, flags)
        return Chars(found)

    def escaped(self, flags: Flags, start: int) -> int | Ranges:
        r"""Read an escape that stands for a character or a set of them.

        ``\d``, ``\s``, ``\w``, and ``\p{..}`` are sets, and so are
        their capitals, the complements.  The rest are one character.

        Args:
            flags: The flags in force.
            start: Where the backslash is.

        Returns:
            The code point, or the set, folded already under ``i``.

        """
        char = self.peek()
        if not char:
            raise PatternError("a \\ at the end of the pattern", start)
        self.position += 1
        if char in "dDsSwW":
            return item_set(PERL_CLASSES[char.lower()], char.isupper(), flags)
        if char in "pP":
            ranges, caret = self.category(start)
            return item_set(ranges, (char == "P") != caret, flags)
        if char in CONTROL_ESCAPES:
            return CONTROL_ESCAPES[char]
        if char == "x":
            return self.hex_escape(start)
        if ord(char) < 0x80 and not char.isalnum():
            return ord(char)
        if char in DIGITS:
            raise PatternError(
                "backreferences and octal escapes are not available", start
            )
        if char in REFUSED_ESCAPES:
            raise PatternError(REFUSED_ESCAPES[char], start)
        if ord(char) >= 0x80:
            raise PatternError(
                "a \\ before a character that is not ASCII",
                start,
            )
        raise PatternError(f"\\{char} is not available", start)

    def category(self, start: int) -> tuple[Ranges, bool]:
        r"""Read the ``{Name}`` of a ``\p`` or ``\P``.

        The name is a general category's short name or ``Any``,
        and a ``^`` before it complements it, as Go has it.

        Args:
            start: Where the backslash is.

        Returns:
            The category's code points, and whether a ``^`` came first.

        """
        if self.peek() != "{":
            raise PatternError(
                "a category is written in braces, as \\p{L}",
                start,
            )
        close = self.pattern.find("}", self.position)
        if close < 0:
            raise PatternError("missing } after a category", start)
        name = self.pattern[self.position + 1 : close]
        caret = name.startswith("^")
        if caret:
            name = name[1:]
        if name != "Any" and name not in CATEGORIES:
            raise PatternError(
                f"no general category {name!r}: \\p{{..}} takes"
                " a short name, such as L or Lu, or Any",
                start,
            )
        self.position = close + 1
        return (ALL if name == "Any" else category_table()[name]), caret

    def hex_escape(self, start: int) -> int:
        r"""Read the digits of a ``\x`` escape, past the ``x``.

        Args:
            start: Where the backslash is.

        """
        if self.peek() == "{":
            close = self.pattern.find("}", self.position)
            opened = self.position + 1
            digits = "" if close < 0 else self.pattern[opened:close]
            if not digits or not set(digits) <= HEX_DIGITS:
                raise PatternError(
                    "a \\x{...} needs hex digits and a }",
                    start,
                )
            self.position = close + 1
        else:
            digits = self.pattern[self.position : self.position + 2]
            if len(digits) != 2 or not set(digits) <= HEX_DIGITS:
                raise PatternError("a \\x needs two hex digits", start)
            self.position += 2
        point = int(digits, 16)
        if point > LAST:
            raise PatternError("a \\x escape above 10FFFF", start)
        if SURROGATE_FIRST <= point <= SURROGATE_LAST:
            raise PatternError("a \\x escape naming a surrogate", start)
        return point

    def group(self, flags: Flags) -> Node:
        """Read a group, from its ``(`` to its ``)``.

        Args:
            flags: The flags in force at the ``(``.

        """
        start = self.position
        self.depth += 1
        if self.depth > MOST_DEPTH:
            raise PatternError("groups nest more than 100 deep", start)
        self.position += 1
        index: int | None = None
        name: str | None = None
        inner = flags
        if self.peek() == "?":
            rest = self.pattern[self.position + 1 :]
            for opening, refusal in REFUSED_GROUPS:
                if rest.startswith(opening):
                    raise PatternError(refusal, start)
            if rest.startswith(":"):
                self.position += 2
            elif rest.startswith(("P<", "<")):
                self.position += 3 if rest.startswith("P") else 2
                name = self.group_name(start)
                index = self.open_group()
                self.names[name] = index
            else:
                flagged = self.flags_ahead(flags, self.position + 1)
                if flagged is None:
                    raise PatternError("unknown group construct", start)
                inner, _, end = flagged
                self.position = end + 1
        else:
            index = self.open_group()
        body = self.choice(inner)
        if self.peek() != ")":
            raise PatternError("missing )", start)
        self.position += 1
        self.depth -= 1
        return Group(body, index, name)

    def open_group(self) -> int:
        """Return the number of a capturing group that opens here."""
        self.groups += 1
        return self.groups

    def group_name(self, start: int) -> str:
        """Read a group's name and the ``>`` after it.

        Args:
            start: Where the group's ``(`` is.

        """
        close = self.pattern.find(">", self.position)
        name = "" if close < 0 else self.pattern[self.position : close]
        if not GROUP_NAME.fullmatch(name):
            raise PatternError(
                "a group name is ASCII letters, digits, and underscores, "
                "not starting with a digit",
                start,
            )
        if name in self.names:
            raise PatternError(f"group name {name} is used twice", start)
        self.position = close + 1
        return name

    def char_class(self, flags: Flags) -> Chars:
        r"""Read a class, from its ``[`` to its ``]``.

        Under ``i`` each item is folded on its own, and a negated item
        such as ``\W`` is the complement of its folded positive.
        The class as a whole is complemented after that, as Go does.

        Args:
            flags: The flags in force.

        """
        start = self.position
        self.position += 1
        negated = self.peek() == "^"
        if negated:
            self.position += 1
        items: list[tuple[int, int]] = []
        first = True
        while True:
            char = self.peek()
            if not char:
                raise PatternError("missing ]", start)
            if char == "]" and not first:
                self.position += 1
                break
            if char == "[":
                raise PatternError(
                    "a [ inside a class must be written \\[", self.position
                )
            if char == "-" and not first and self.peek(1) != "]":
                raise PatternError(
                    "a - inside a class must be first, last, or written \\-",
                    self.position,
                )
            item_start = self.position
            low = self.class_atom(flags)
            first = False
            if isinstance(low, tuple):
                items.extend(low)
                continue
            if self.peek() == "-" and self.peek(1) not in ("]", ""):
                self.position += 1
                high = self.class_atom(flags)
                if isinstance(high, tuple):
                    raise PatternError(
                        "a range cannot end in a class",
                        item_start,
                    )
                if high < low:
                    raise PatternError(
                        "a range whose ends are reversed",
                        item_start,
                    )
            else:
                high = low
            items.extend(item_set(((low, high),), False, flags))
        union = normalized(items)
        return Chars(complement(union) if negated else union)

    def class_atom(self, flags: Flags) -> int | Ranges:
        """Read one character or class escape inside a class.

        Args:
            flags: The flags in force.

        """
        char = self.peek()
        start = self.position
        if char != "\\":
            self.position += 1
            return ord(char)
        self.position += 1
        if self.peek() == "b":
            raise PatternError("\\b inside a class is not available", start)
        return self.escaped(flags, start)


def literal(point: int, flags: Flags) -> Chars:
    """Return one code point as a set, its fold group under ``i``.

    Args:
        point: The code point.
        flags: The flags in force.

    """
    return Chars(item_set(((point, point),), False, flags))


def item_set(ranges: Ranges, negated: bool, flags: Flags) -> Ranges:
    r"""Return the set one item of a pattern stands for.

    Under ``i`` the item's positive set is folded first,
    and a negated item is the complement of that, so
    ``(?i)\W`` leaves out ``k`` and the Kelvin sign alike.

    Args:
        ranges: The item's positive set.
        negated: Whether the item is the complement, as ``\W`` is.
        flags: The flags in force.

    """
    positive = normalized(ranges)
    if flags.fold:
        positive = fold_closed(positive)
    return complement(positive) if negated else positive


def parse(pattern: str) -> tuple[Node, int, Mapping[str, int]]:
    """Return a pattern's tree, its group count, and its group names.

    Args:
        pattern: The pattern.

    Raises:
        PatternError: The pattern is not one the dialect takes.

    """
    parser = Parser(pattern)
    tree = parser.parse()
    return tree, parser.groups, parser.names


# -------- the translation --------


def chars_source(ranges: Ranges) -> str:
    """Return a set of code points as Python ``re`` source.

    Every code point is written as an escape, so that nothing in a set
    is read as a metacharacter or depends on the flags.

    Args:
        ranges: Normalized ranges.

    """
    if len(ranges) == 1 and ranges[0][0] == ranges[0][1]:
        return f"\\U{ranges[0][0]:08x}"
    if not ranges:
        return f"[^\\U{0:08x}-\\U{LAST:08x}]"
    spelled = "".join(
        f"\\U{low:08x}" if low == high else f"\\U{low:08x}-\\U{high:08x}"
        for low, high in ranges
    )
    return f"[{spelled}]"


def translate(node: Node) -> str:
    """Return a tree as a Python ``re`` pattern with the dialect's meaning.

    Args:
        node: The tree.

    """
    if isinstance(node, Chars):
        return chars_source(node.ranges)
    if isinstance(node, Anchor):
        return ANCHORS[node.kind]
    if isinstance(node, Group):
        body = translate(node.body)
        if node.index is None:
            return f"(?:{body})"
        if node.name is not None:
            return f"(?P<{node.name}>{body})"
        return f"({body})"
    if isinstance(node, Sequence):
        return "".join(translate(item) for item in node.items)
    if isinstance(node, Choice):
        return "|".join(translate(option) for option in node.options)
    body = translate(node.body)
    if isinstance(node.body, Group) or (
        isinstance(node.body, Chars) and body.startswith(("[", "\\U"))
    ):
        repeated = body
    else:
        repeated = f"(?:{body})"
    shorthand = {(0, None): "*", (1, None): "+", (0, 1): "?"}
    if not node.counted and (node.low, node.high) in shorthand:
        quantifier = shorthand[(node.low, node.high)]
    elif node.high == node.low:
        quantifier = f"{{{node.low}}}"
    else:
        upper = "" if node.high is None else str(node.high)
        quantifier = f"{{{node.low},{upper}}}"
    return repeated + quantifier + ("" if node.greedy else "?")


# -------- compiled patterns --------


@dataclass(frozen=True, slots=True)
class Compiled:
    """A pattern ready to match.

    Attributes:
        matcher: The translated pattern, compiled by ``re``.
        groups: How many capturing groups it has.
        names: Each group name, and its group's number.

    """

    matcher: re.Pattern[str]
    groups: int
    names: Mapping[str, int]


@lru_cache(maxsize=256)
def compiled(pattern: str) -> Compiled | PatternError:
    """Return a pattern compiled, or why the dialect refuses it.

    A refusal is cached too, so that a refused pattern in a band that
    prints on every record is read once rather than once per record.

    Args:
        pattern: The pattern.

    """
    try:
        tree, groups, names = parse(pattern)
    except PatternError as refusal:
        return refusal
    return Compiled(re.compile(translate(tree)), groups, names)


def string_argument(function: str, argument: str, value: Any) -> str:
    """Return an argument that must be a string, or refuse it.

    Args:
        function: The function's name within the module.
        argument: The argument's name.
        value: What was given.

    Raises:
        ExpressionError: The value is not a string.

    """
    if not isinstance(value, str):
        given = type_name(value)
        raise ExpressionError(
            f"regex.{function}() wants a string {argument}, got {given}"
        )
    return value


def arguments(function: str, pattern: Any, text: Any) -> tuple[Compiled, str]:
    """Return a call's pattern compiled and its text, or refuse them.

    Args:
        function: The function's name within the module.
        pattern: The pattern given.
        text: The text given.

    Raises:
        ExpressionError: Either is not a string, or the pattern is not
            one the dialect takes.

    """
    spelled = string_argument(function, "pattern", pattern)
    source = string_argument(function, "text", text)
    found = compiled(spelled)
    if isinstance(found, PatternError):
        raise ExpressionError(
            f"regex.{function}(): {found.message}, at offset {found.offset}"
            f" of the pattern {starlark_repr(spelled)}"
        )
    return found, source


def walk(matcher: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    r"""Yield every match, left to right, by the dialect's rule.

    After a match the next search starts where it ended,
    or one codepoint later if it was empty, and an empty match
    that starts where the previous match ended is skipped.
    That is Go's rule.  A search from a position still sees the text
    before it, so ``\b`` and a line start read correctly there.

    Args:
        matcher: The compiled pattern.
        text: The text.

    """
    position = 0
    previous_end = -1
    while position <= len(text):
        found = matcher.search(text, position)
        if found is None:
            return
        begin, end = found.span()
        if begin == end:
            if begin != previous_end:
                yield found
            position = end + 1
        else:
            yield found
            position = end
        previous_end = end


def shaped(found: re.Match[str], groups: int) -> Any:
    """Return a match in the shape its pattern decides.

    Args:
        found: The match.
        groups: How many capturing groups the pattern has.

    """
    if groups == 0:
        return found.group(0)
    if groups == 1:
        return found.group(1)
    return found.groups()


def replacement_pieces(
    replacement: str,
    pattern: Compiled,
) -> tuple[str | int, ...]:
    """Return a replacement as literal text and group numbers.

    Args:
        replacement: The replacement, as the call gave it.
        pattern: The pattern it is checked against.

    Raises:
        ExpressionError: A ``$`` is not followed by what the grammar
            takes, or names a group the pattern does not have.

    """
    pieces: list[str | int] = []
    text: list[str] = []
    index = 0
    while index < len(replacement):
        char = replacement[index]
        following = replacement[index + 1 : index + 2]
        if char != "$" or following == "$":
            text.append(char)
            index += 2 if char == "$" else 1
            continue
        number, index = replacement_group(replacement, index, pattern)
        if text:
            pieces.append("".join(text))
            text = []
        pieces.append(number)
    if text:
        pieces.append("".join(text))
    return tuple(pieces)


def replacement_group(
    replacement: str,
    index: int,
    pattern: Compiled,
) -> tuple[int, int]:
    """Read the group a ``$`` in a replacement names.

    Args:
        replacement: The replacement.
        index: Where the ``$`` is.
        pattern: The pattern the group must be in.

    Returns:
        The group's number, and where the replacement goes on.

    Raises:
        ExpressionError: The ``$`` names no group the pattern has.

    """
    following = replacement[index + 1 : index + 2]
    if following and following in DIGITS:
        end = index + 1
        while replacement[end : end + 1] in DIGITS:
            end += 1
        number = int(replacement[index + 1 : end])
    elif following == "{":
        end = replacement.find("}", index + 2) + 1
        if end == 0:
            raise replacement_refusal(replacement, "a ${ without its }")
        inside = replacement[index + 2 : end - 1]
        if inside and set(inside) <= DIGITS:
            number = int(inside)
        elif GROUP_NAME.fullmatch(inside):
            if inside not in pattern.names:
                raise replacement_refusal(
                    replacement,
                    f"no group named {inside}",
                )
            number = pattern.names[inside]
        else:
            raise replacement_refusal(
                replacement, f"${{{inside}}} is not a group number or name"
            )
    else:
        raise replacement_refusal(
            replacement,
            "a $ must be followed by a group number, a {, or another $",
        )
    if number > pattern.groups:
        raise replacement_refusal(replacement, f"no group {number}")
    return number, end


def replacement_refusal(replacement: str, message: str) -> ExpressionError:
    """Return the error for a replacement the grammar does not take.

    Args:
        replacement: The replacement.
        message: What is wrong with it.

    """
    where = f"in the replacement {starlark_repr(replacement)}"
    return ExpressionError(f"regex.replace(): {message} {where}")


# -------- the functions --------


def test(pattern: Any, text: Any) -> bool:
    """Report whether a pattern matches somewhere in a text.

    Args:
        pattern: The pattern.
        text: The text.

    """
    found, source = arguments("test", pattern, text)
    return found.matcher.search(source) is not None


def extract(pattern: Any, text: Any) -> Any:
    """Return the first match, in the shape its pattern decides.

    Args:
        pattern: The pattern.
        text: The text.

    Returns:
        The match's text when the pattern has no group, the group's
        text when it has one, a tuple of the groups' texts when it has
        more, and ``None`` when nothing matches.

    """
    found, source = arguments("extract", pattern, text)
    first = next(walk(found.matcher, source), None)
    return None if first is None else shaped(first, found.groups)


def extract_all(pattern: Any, text: Any) -> list[Any]:
    """Return every match, each in the shape its pattern decides.

    Args:
        pattern: The pattern.
        text: The text.

    """
    found, source = arguments("extract_all", pattern, text)
    return [shaped(each, found.groups) for each in walk(found.matcher, source)]


def replace(pattern: Any, text: Any, replacement: Any) -> str:
    """Return a text with every match replaced.

    The replacement is checked against the pattern whether the text
    has a match or not, so a replacement naming a group the pattern
    lacks fails on the first call rather than on the first match.

    Args:
        pattern: The pattern.
        text: The text.
        replacement: What each match becomes; ``$`` names a group.

    """
    found, source = arguments("replace", pattern, text)
    pieces = replacement_pieces(
        string_argument("replace", "replacement", replacement), found
    )
    written: list[str] = []
    start = 0
    for each in walk(found.matcher, source):
        written.append(source[start : each.start()])
        for piece in pieces:
            if isinstance(piece, str):
                written.append(piece)
            else:
                written.append(each.group(piece) or "")
        start = each.end()
    written.append(source[start:])
    return "".join(written)


def split(pattern: Any, text: Any) -> list[str]:
    """Return the pieces of a text between the matches of a pattern.

    An empty match at the start or at the end of the text cuts nothing,
    and groups in the pattern add nothing to the result.

    Args:
        pattern: The pattern.
        text: The text.

    """
    found, source = arguments("split", pattern, text)
    pieces: list[str] = []
    start = 0
    for each in walk(found.matcher, source):
        begin, end = each.span()
        if begin == end and begin in (0, len(source)):
            continue
        pieces.append(source[start:begin])
        start = end
    pieces.append(source[start:])
    return pieces


def escape(text: Any) -> str:
    """Return a pattern that matches a text literally.

    Args:
        text: The text.

    """
    source = string_argument("escape", "text", text)
    return "".join("\\" + char if char in SPECIAL else char for char in source)


REGEX: Final = Namespace(
    "regex",
    {
        "test": test,
        "extract": extract,
        "extract_all": extract_all,
        "replace": replace,
        "split": split,
        "escape": escape,
    },
)
