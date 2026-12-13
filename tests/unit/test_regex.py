"""The `regex` module: what a pattern may hold, and what each call returns.

Where an answer here is not plain from the pattern, it is the one Go's
`regexp` gave on the same case, since the Go engine follows this one.

"""

from __future__ import annotations

from typing import Any

import pytest

from sr.errors import ExpressionError
from sr.expr import regex
from sr.expr.compile import evaluate

BACKSLASH = "\\"
KELVIN = chr(0x212A)
LONG_S = chr(0x17F)
DOTLESS_I = chr(0x131)
DOTTED_I = chr(0x130)
SHARP_S = chr(0xDF)
CAPITAL_SHARP_S = chr(0x1E9E)
SIGMA = chr(0x3C3)
FINAL_SIGMA = chr(0x3C2)
CAPITAL_SIGMA = chr(0x3A3)
MICRO = chr(0xB5)
MU = chr(0x3BC)
S_CARON = chr(0x161)
CAPITAL_S_CARON = chr(0x160)

# The refusal of a loop whose body can match empty text.
EMPTY_LOOP = "a part that can match empty text cannot be repeated"


def refusal(pattern: str) -> regex.PatternError:
    """Return why the dialect refuses a pattern, failing if it does not.

    Args:
        pattern: The pattern.

    """
    found = regex.compiled(pattern)
    assert isinstance(found, regex.PatternError), pattern
    return found


def matches(pattern: str, text: str) -> list[tuple[str, int, int]]:
    """Return every match as its text and its span.

    Args:
        pattern: The pattern.
        text: The text.

    """
    found = regex.compiled(pattern)
    assert isinstance(found, regex.Compiled), found
    return [
        (each.group(), each.start(), each.end())
        for each in regex.walk(found.matcher, text)
    ]


# ---------------------------------------------------------- refusals


@pytest.mark.parametrize(
    ("pattern", "message", "offset"),
    [
        (r"(a)\1", "backreferences and octal escapes", 3),
        (r"(?P<n>a)(?P=n)", "backreferences are not available", 8),
        (r"(?=a)", "lookahead is not available", 0),
        (r"(?!a)", "lookahead is not available", 0),
        (r"(?<=a)", "lookbehind is not available", 0),
        (r"(?<!a)", "lookbehind is not available", 0),
        (r"(?>a)", "atomic groups are not available", 0),
        (r"a*+", "nested repetition operator", 2),
        (r"a{2}+", "nested repetition operator", 4),
        (r"x{2}{3}", "nested repetition operator", 4),
        (r"(?(1)a|b)", "conditionals are not available", 0),
        (r"(?#note)", "comments are not available", 0),
        (r"(?x)a", "flag x is not available", 2),
        (r"(?a)a", "flag a is not available", 2),
        (r"(?L)a", "flag L is not available", 2),
        (r"(?u)a", "flag u is not available", 2),
        (r"(?U)a", "flag U is not available", 2),
        (r"(?q)a", "unknown group construct", 0),
        (r"(?-)a", "needs a flag after it", 0),
        (r"(?)a", "a flag group needs a flag", 0),
        (r"a(?i)+", "a flag group cannot be repeated", 5),
        (r"a(?i){2}", "a flag group cannot be repeated", 5),
        (r"\Qa\E", "use regex.escape", 0),
        (r"[[:alpha:]]", "a [ inside a class", 1),
        (r"[a[]", "a [ inside a class", 2),
        (r"\pL", "written in braces", 0),
        (r"\p{Greek}", "no general category 'Greek'", 0),
        (r"\p{Letter}", "takes a short name", 0),
        (r"\p{lu}", "takes a short name", 0),
        (r"\p{^}", "no general category ''", 0),
        (r"\p{^^L}", "no general category '^L'", 0),
        (r"\p{Cn", "missing } after a category", 0),
        (BACKSLASH + "u0041", "write \\x{...}", 0),
        (r"\U00000041", "write \\x{...}", 0),
        (r"\N{DIGIT ONE}", "write \\x{...}", 0),
        (r"\101", "octal escapes", 0),
        (r"\0", "octal escapes", 0),
        (r"\Z", "write \\z", 0),
        (r"\G", "\\G is not available", 0),
        (r"\C", "\\C is not available", 0),
        (r"\e", "\\e is not available", 0),
        (r"\k<n>", "\\k is not available", 0),
        (BACKSLASH + chr(0xE9), "not ASCII", 0),
        ("a" + BACKSLASH, "at the end of the pattern", 1),
        (r"a{,3}", "must be written \\{", 1),
        (r"{", "must be written \\{", 0),
        (r"a{1,2", "must be written \\{", 1),
        (r"[\d-z]", "a - inside a class", 3),
        (r"[a-c-e]", "a - inside a class", 4),
        (r"[a-\d]", "a range cannot end in a class", 1),
        (r"[z-a]", "ends are reversed", 1),
        (r"a{3,2}", "range is reversed", 1),
        (r"(?P<n>a)(?P<n>b)", "group name n is used twice", 8),
        (r"(?P<1a>x)", "a group name is ASCII letters", 0),
        (r"(?'n'x)", "(?P<name>...) or (?<name>...)", 0),
        (r"*a", "missing argument", 0),
        (r"a|*", "missing argument", 2),
        (r"(*)", "missing argument", 1),
        (r"(a", "missing )", 0),
        (r"a)", "unexpected )", 1),
        (r"[a", "missing ]", 0),
        (r"[]", "missing ]", 0),
        (r"[^]", "missing ]", 0),
        (r"\x{110000}", "above 10FFFF", 0),
        (r"\x{D800}", "surrogate", 0),
        (r"\xG1", "two hex digits", 0),
        (r"\x{}", "needs hex digits", 0),
        (r"(?:\d*|[a-z])+", EMPTY_LOOP, 13),
        (r"(?:x?|y)*", EMPTY_LOOP, 8),
        (r"(\d*)+", EMPTY_LOOP, 5),
        (r"(a*)+b", EMPTY_LOOP, 4),
        (r"(a*){0,2}b", EMPTY_LOOP, 4),
        (r"(a*){2}", EMPTY_LOOP, 4),
        (r"(?:a?b?)+?", EMPTY_LOOP, 8),
        (r"(?:)*", EMPTY_LOOP, 4),
        (r"(|a)+", EMPTY_LOOP, 4),
        (r"(?:a{0}){3}", EMPTY_LOOP, 8),
        (r"\b+", EMPTY_LOOP, 2),
        (r"^{2}", EMPTY_LOOP, 1),
    ],
)
def test_a_refused_construct_says_what_and_where(
    pattern: str,
    message: str,
    offset: int,
) -> None:
    found = refusal(pattern)
    assert message in found.message
    assert found.offset == offset


@pytest.mark.parametrize(
    "pattern",
    [
        "a{1000}",
        "(a{10}){100}",
        "((a{10}){10}){10}",
        "a{1000}b{1000}",
        "(a{1000}|b{1000})",
        "(a*b){1000}",
        "(a+){1000}",
        "(a{400,}){2}",
        "(" * 100 + ")" * 100,
    ],
)
def test_counts_and_nesting_up_to_the_limits_are_taken(pattern: str) -> None:
    assert isinstance(regex.compiled(pattern), regex.Compiled)


@pytest.mark.parametrize(
    ("pattern", "message"),
    [
        ("a{1001}", "above 1000"),
        ("(a{10}){101}", "multiply past 1000"),
        ("((a{10}){10}){11}", "multiply past 1000"),
        ("(a{2,1000}){2}", "multiply past 1000"),
        ("(a{600,}){2}", "multiply past 1000"),
        ("(" * 101 + ")" * 101, "more than 100 deep"),
    ],
)
def test_counts_and_nesting_past_the_limits_are_refused(
    pattern: str,
    message: str,
) -> None:
    assert message in refusal(pattern).message


def test_a_refusal_is_cached_like_a_pattern() -> None:
    assert regex.compiled("(?=a)") is regex.compiled("(?=a)")


# ---------------------------------------------------- what is taken


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        (r"\x41", "A"),
        (r"\x{E9}", chr(0xE9)),
        (r"\x{1F600}", chr(0x1F600)),
        (r"\a\f\t\n\r\v", "\a\f\t\n\r\v"),
        (r"\ \_\-\#\~\&\.\{\}", " _-#~&.{}"),
        ("}]", "}]"),
        ("[]a]", "]"),
        ("[a-]", "-"),
        ("[-a]", "-"),
        (r"[\w-]", "-"),
        ("[]-a]", "^"),
        ("[a&&b]", "&"),
        ("[a~~b]", "~"),
        ("[a||b]", "|"),
        (r"[\]\[\-]", "]"),
        (r"\p{L}\p{Lu}\p{LC}", CAPITAL_S_CARON * 3),
        (r"\p{Cn}", chr(0x378)),
        (r"\p{C}", chr(0x378)),
        (r"\p{Co}", chr(0xE000)),
        (r"\p{Nd}\p{N}", "7" + chr(0x663)),
        (r"\p{Zs}", chr(0xA0)),
        (r"\p{Sc}", chr(0x20AC)),
        (r"\P{L}", "1"),
        (r"(?P<year>\d{4})-(?<month>\d\d)", "2005-05"),
        ("(?:)?()?(|)", ""),
        (r"^?\b?a\B{0,1}$?", "a"),
        (r"(?:\d+,)*\d+", "1,2,3"),
        (r"(\w+\s*)*", "ab cd"),
        (r"(?:a*b)+", "aabb"),
        (r"(?:a?){1}", "a"),
        (r"\p{^L}\P{^L}", "1a"),
        (r"[\p{^L}]", "1"),
        (r"\p{Any}", "\n"),
        (r"(?i:a)(?-i)b(?s:.)", "Ab\n"),
    ],
)
def test_a_taken_construct_matches(pattern: str, text: str) -> None:
    assert regex.test(pattern, text)


# ------------------------------------------------ the fixed meanings


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        # `$` is the end of the text, never before a final newline.
        ("a$", "a\n", False),
        (r"a\z", "a\n", False),
        ("(?m)a$", "a\n", True),
        # `.` leaves out only the newline, unless `s` is set.
        (".", "\n", False),
        (".", "\r", True),
        ("(?s).", "\n", True),
        # `\d`, `\s`, `\w`, and `\b` are ASCII.
        (r"\d", chr(0x663), False),
        (r"\s", "\v", False),
        (r"\s", chr(0xA0), False),
        (r"\s", "\f", True),
        (r"\w", CAPITAL_S_CARON, False),
        (r"a\b", "a" + S_CARON, True),
        (r"\b" + S_CARON, S_CARON, False),
        # A multiline `^` and `$` see only the newline as a line end.
        (r"(?m)^b", "a\rb", False),
        ("(?im)^a$", "x\nA", True),
    ],
)
def test_the_meanings_that_do_not_vary(
    pattern: str,
    text: str,
    expected: bool,
) -> None:
    assert regex.test(pattern, text) is expected


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        # A flag group lasts to the end of its group, across `|`.
        ("^(?:a(?i)b|c)$", "C", True),
        ("^(?:a(?i)b|c)$", "aB", True),
        ("^(a(?i)b|c)d$", "cD", False),
        ("^(a(?i)b|c)d$", "aBd", True),
        ("a(?i)b", "Ab", False),
        ("(?i:A)a", "aA", False),
        ("(?i)a(?-i)A", "Aa", False),
        ("(?i)a(?-i)A", "AA", True),
        ("(?i)(?-i:a)", "A", False),
    ],
)
def test_a_flag_group_reaches_to_the_end_of_its_group(
    pattern: str,
    text: str,
    expected: bool,
) -> None:
    assert regex.test(pattern, text) is expected


# ------------------------------------------------------------ folding


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        ("(?i)k", KELVIN, True),
        ("(?i)" + KELVIN, "k", True),
        ("(?i)s", LONG_S, True),
        ("(?i)" + SHARP_S, CAPITAL_SHARP_S, True),
        ("(?i)" + SIGMA, FINAL_SIGMA, True),
        ("(?i)" + SIGMA, CAPITAL_SIGMA, True),
        ("(?i)" + MICRO, MU, True),
        ("(?i)" + S_CARON, CAPITAL_S_CARON, True),
        # Simple folding: the dotless i, the dotted I, and the long
        # ligatures fold with nothing, whatever full folding says.
        ("(?i)i", DOTLESS_I, False),
        ("(?i)I", DOTLESS_I, False),
        ("(?i)i", DOTTED_I, False),
        ("(?i)" + chr(0x390), chr(0x1FD3), False),
        ("(?i)" + chr(0x3B0), chr(0x1FE3), False),
        ("(?i)" + chr(0xFB05), chr(0xFB06), False),
        ("(?i)ss", SHARP_S, False),
    ],
)
def test_case_folding_is_unicode_simple_folding(
    pattern: str,
    text: str,
    expected: bool,
) -> None:
    assert regex.test(pattern, text) is expected


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        # Each item is folded on its own; a negated item is the
        # complement of its folded positive; the class is negated last.
        ("(?i)[a-z]", KELVIN, True),
        ("(?i)[k-k]", KELVIN, True),
        ("(?i)[^k]", KELVIN, False),
        ("(?i)[^k]", "K", False),
        ("(?i)[^a-z]", KELVIN, False),
        (r"(?i)\w", KELVIN, True),
        (r"(?i)\W", "k", False),
        (r"(?i)\W", KELVIN, False),
        (r"(?i)[\W]", "k", False),
        (r"(?i)[\W]", "!", True),
        (r"(?i)[^\W]", KELVIN, True),
        (r"(?i)[^\w]", "k", False),
        (r"(?i)\D", "1", False),
        (r"(?i)\p{Lu}", "a", True),
        (r"(?i)\P{Lu}", "A", False),
        (r"(?i)\P{Lu}", "a", False),
        (r"(?i)\P{Lu}", "1", True),
        (r"(?i)[\P{Lu}]", "a", False),
        (r"(?i)[^\x{212A}]", "k", False),
    ],
)
def test_a_class_folds_item_by_item(
    pattern: str,
    text: str,
    expected: bool,
) -> None:
    assert regex.test(pattern, text) is expected


def test_no_code_point_past_the_fold_table_has_a_case() -> None:
    """The fold table stops at `FOLD_LIMIT`; nothing above it folds."""
    beyond = [
        point
        for point in range(regex.FOLD_LIMIT, 0x110000)
        if regex.folded(point) != point or chr(point).upper() != chr(point)
    ]
    assert beyond == []


def test_each_fold_group_is_closed_and_disjoint() -> None:
    seen: set[int] = set()
    for group in regex.fold_groups():
        assert len(group) >= 2
        assert not seen & set(group)
        seen |= set(group)
        assert len({regex.folded(point) for point in group}) == 1


# ---------------------------------------------------------- iteration


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        ("x*", "abxd", [("", 0, 0), ("", 1, 1), ("x", 2, 3), ("", 4, 4)]),
        ("|a", "aa", [("", 0, 0), ("", 1, 1), ("", 2, 2)]),
        ("a|", "aa", [("a", 0, 1), ("a", 1, 2)]),
        ("a*?", "aa", [("", 0, 0), ("", 1, 1), ("", 2, 2)]),
        ("a*", "aab", [("aa", 0, 2), ("", 3, 3)]),
        ("", CAPITAL_S_CARON + "a", [("", 0, 0), ("", 1, 1), ("", 2, 2)]),
        ("(?m)^", "a\nb\n", [("", 0, 0), ("", 2, 2), ("", 4, 4)]),
        ("(?m)$", "a\nb\n", [("", 1, 1), ("", 3, 3), ("", 4, 4)]),
        (r"\b", "ab cd", [("", 0, 0), ("", 2, 2), ("", 3, 3), ("", 5, 5)]),
        (r"\B", "ab cd", [("", 1, 1), ("", 4, 4)]),
        ("a{2,3}", "aaaaaaa", [("aaa", 0, 3), ("aaa", 3, 6)]),
        ("a{2,3}?", "aaaaaaa", [("aa", 0, 2), ("aa", 2, 4), ("aa", 4, 6)]),
    ],
)
def test_matches_follow_gos_rule_for_empty_ones(
    pattern: str,
    text: str,
    expected: list[tuple[str, int, int]],
) -> None:
    assert matches(pattern, text) == expected


# ------------------------------------------------------------ extract


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        (r"\d+", "a12b345", "12"),
        (r"\d+", "ab", None),
        (r"x*", "ab", ""),
        (r"(\d+)kg", "5kg", "5"),
        ("(a)|b", "b", None),
        ("(a*)?", "b", ""),
        ("(a|b)*", "ab", "b"),
        ("(a+)(b+)?", "aac", ("aa", None)),
        ("(a|ab)(c|bcd)(d*)", "abcd", ("a", "bcd", "")),
        ("((a)|b)+", "ab", ("b", "a")),
        ("(?:(a)|(b))+", "ab", ("a", "b")),
        ("(a+?)(a*)", "aaa", ("a", "aa")),
        ("(?m)(^.*$)", "ab\r\ncd", "ab\r"),
        ("(a(?i)b)c", "aBC", None),
        ("(?P<x>a)(?<y>b)", "ab", ("a", "b")),
    ],
)
def test_extract_shapes_the_first_match_by_its_groups(
    pattern: str,
    text: str,
    expected: Any,
) -> None:
    assert regex.extract(pattern, text) == expected


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        (r"\d+", "a1b22c333", ["1", "22", "333"]),
        (r"\d+", "abc", []),
        (r"(\w)=(\d)", "a=1 b=2", [("a", "1"), ("b", "2")]),
        (r"(\w)\d?", "a1b", ["a", "b"]),
        # The empty match right after the `x` starts where it ended.
        ("x*", "axb", ["", "x", ""]),
    ],
)
def test_extract_all_shapes_every_match(
    pattern: str,
    text: str,
    expected: list[Any],
) -> None:
    assert regex.extract_all(pattern, text) == expected


# ------------------------------------------------------------ replace


@pytest.mark.parametrize(
    ("pattern", "text", "replacement", "expected"),
    [
        ("x*", "abxd", "-", "-a-b-d-"),
        ("", "abc", "-", "-a-b-c-"),
        ("b*", "abc", "-", "-a-c-"),
        ("a", "aaa", "b", "bbb"),
        ("a", "aaa", "$0$0", "aaaaaa"),
        ("(a)(b)?", "ac", "[$1|$2]", "[a|]c"),
        ("(a)", "a", "$$", "$"),
        ("(a)", "a", "$1x", "ax"),
        ("(a)", "a", "${1}0", "a0"),
        ("(?P<n>a)", "a", "${n}", "a"),
        (r"(\d{2})\.(\d{2})\.(\d{4})", "24.05.2005", "$3-$2-$1", "2005-05-24"),
        (r"\s+", "a  b\tc", " ", "a b c"),
        ("z", "abc", "$$", "abc"),
        ("(a)", "a", BACKSLASH + "1", BACKSLASH + "1"),
    ],
)
def test_replace_expands_the_replacement_grammar(
    pattern: str,
    text: str,
    replacement: str,
    expected: str,
) -> None:
    assert regex.replace(pattern, text, replacement) == expected


def test_replace_counts_twelve_groups_as_twelve() -> None:
    pattern = "(a)" * 12
    assert regex.replace(pattern, "a" * 12, "$12$1") == "aa"


@pytest.mark.parametrize(
    ("replacement", "message"),
    [
        ("$x", "a $ must be followed by a group number"),
        ("a$", "a $ must be followed by a group number"),
        ("${1", "a ${ without its }"),
        ("${1x}", "${1x} is not a group number or name"),
        ("${}", "${} is not a group number or name"),
        ("$2", "no group 2"),
        ("${2}", "no group 2"),
        ("${nope}", "no group named nope"),
    ],
)
def test_a_bad_replacement_is_refused_even_without_a_match(
    replacement: str,
    message: str,
) -> None:
    with pytest.raises(ExpressionError) as raised:
        regex.replace("(?P<n>a)", "zzz", replacement)
    assert message in str(raised.value)
    assert "in the replacement" in str(raised.value)


# -------------------------------------------------------------- split


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        (",", "a,b,", ["a", "b", ""]),
        (",", ",a", ["", "a"]),
        (",", "", [""]),
        ("(,)", "a,b", ["a", "b"]),
        ("", "abc", ["a", "b", "c"]),
        ("", "", [""]),
        ("x*", "axb", ["a", "b"]),
        ("x*", "ax", ["a", ""]),
        ("x*", "a", ["a"]),
        ("x*", "", [""]),
        (r"[,;]\s*", "a, b;c", ["a", "b", "c"]),
    ],
)
def test_split_cuts_at_each_match(
    pattern: str,
    text: str,
    expected: list[str],
) -> None:
    assert regex.split(pattern, text) == expected


# ------------------------------------------------------------- escape


def test_escape_puts_a_backslash_before_each_special_character() -> None:
    escaped = r"\\\.\+\*\?\(\)\|\[\]\{\}\^\$"
    assert regex.escape(r"\.+*?()|[]{}^$") == escaped


def test_escape_leaves_every_other_character_alone() -> None:
    plain = "aZ09 _-#&~,:;<>=!@%'\"/" + S_CARON + chr(0x1F600)
    assert regex.escape(plain) == plain


@pytest.mark.parametrize(
    "text", [r"\.+*?()|[]{}^$", "1+1=2", "a{2}", "[x]", "$5.00", ""]
)
def test_an_escaped_text_matches_itself_and_nothing_longer(text: str) -> None:
    assert regex.extract(regex.escape(text), "<" + text + ">") == text
    assert regex.test("^" + regex.escape(text) + "$", text)


# --------------------------------------------------------- arguments


@pytest.mark.parametrize(
    ("call", "message"),
    [
        ("regex.test(1, 'a')", "regex.test() wants a string pattern, got int"),
        (
            "regex.extract('a', None)",
            "regex.extract() wants a string text, got NoneType",
        ),
        (
            "regex.replace('a', 'a', 1)",
            "regex.replace() wants a string replacement, got int",
        ),
        (
            "regex.escape(['a'])",
            "regex.escape() wants a string text, got list",
        ),
        (
            "regex.split('(?=,)', 'a,b')",
            "regex.split(): lookahead is not available,"
            ' at offset 0 of the pattern "(?=,)"',
        ),
    ],
)
def test_a_bad_argument_names_the_function(call: str, message: str) -> None:
    with pytest.raises(ExpressionError) as raised:
        evaluate(call)
    assert str(raised.value) == message


def test_the_pattern_is_checked_even_when_the_text_is_empty() -> None:
    with pytest.raises(ExpressionError, match="lookahead"):
        evaluate("regex.test('(?=a)', '')")


# --------------------------------------------------- through the engine


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (r"regex.test(r'^\d{4}$', '2005')", True),
        ("regex.test(text = 'ab', pattern = 'b')", True),
        (r"regex.extract(r'(\d{4})-(\d\d)', '2005-05')", ("2005", "05")),
        (r"regex.extract_all(r'\d', 'a1b2')", ["1", "2"]),
        (r"regex.replace(r'\s+', ' a  b ', ' ').strip()", "a b"),
        (r"regex.split(r'\s*,\s*', 'a , b')", ["a", "b"]),
        ("regex.escape('1+1')", "1\\+1"),
        ("str(regex.test)", "<built-in function test>"),
        ("type(regex)", "module"),
        ("str(regex)", "<module 'regex'>"),
        (
            "sorted(dir(regex))",
            ["escape", "extract", "extract_all", "replace", "split", "test"],
        ),
    ],
)
def test_the_module_is_in_scope_for_an_expression(
    source: str,
    expected: Any,
) -> None:
    assert evaluate(source) == expected


def test_the_module_has_no_other_member() -> None:
    with pytest.raises(ExpressionError, match="regex has no member 'compile'"):
        evaluate("regex.compile('a')")
