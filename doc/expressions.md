# Expression environment

Template expressions are [Starlark](https://github.com/bazelbuild/starlark)
expressions. This document specifies the dialect, the names in scope,
the formatting mechanism, and variable accumulation semantics.

## Contents

- [Language](#language)
- [Determinism](#determinism)
- [Names in scope](#names-in-scope)
- [Predefined variables](#predefined-variables)
- [Modules and builtins](#modules-and-builtins)
- [Strings](#strings)
- [The `decimal` type](#the-decimal-type)
- [Functions](#functions)
- [Truth values](#truth-values)
- [Formatting](#formatting)
- [Variables](#variables)
- [Compilation](#compilation)

## Language

Starlark is Python-like, not Python. What matters for templates:

- **No `**` operator.** Use `math.pow(x, y)`.
- **No statements.** An expression is a single expression.
- **No recursion and no global reassignment.** Both are dialect options
  and both are left off.
- **No classes, no exceptions.** `fail(msg)` aborts with a message.
- **Integers are arbitrary precision.** `123456789012345678901234567890 + 1` is
  exact.
- **`/` is float division**, `//` is floor division. `1/3` is a float.
- **Strings are immutable** and indexed by **codepoint**. `len`, indexing
  and slicing all count codepoints, so `len("Šķūnis")` is 6 and `title[:20]`
  cannot cut a UTF-8 sequence in half. `.codepoints()` and `.codepoint_ords()`
  iterate. See [Strings](#strings).
- **`set` is available**, which `calc="set"` uses. Sets are a dialect option
  in Starlark rather than part of the core language; the engine enables them
  explicitly and does not rely on the host default.
- **`lambda` is available**, which is what a `sorted` key wants.
  It is not a dialect option: the host retired the flag that switched
  it off. Plain parameters and their defaults are taken, and the rest
  of Starlark's parameter grammar is not. See [Functions](#functions).
- **Literals are Starlark's.** The prefixes are `r`, `b`, and `rb`;
  two literals in a row are not joined; and only Starlark's escapes
  are escapes. See [Literals](#literals).
- **`%` interpolation has no flags, width, or precision.** See
  [Formatting](#formatting).
- **Tokens are separated by spaces, tabs, and line breaks only.** Python
  also skips a form feed (U+000C) between two tokens, and Starlark does not.
  A form feed outside a literal or a comment is an error,
  `unexpected input character '\f'`, at the form feed's own offset.
  Inside a literal or a comment it is a character like any other.

## Determinism

The same template over the same data produces the same printout. Two properties
guarantee it:

- **There is no clock.** `time.now` is not in scope. Use `BUILD_TIME`,
  which the engine sets once per run and a caller may set explicitly,
  making output bit-reproducible.
- **Iteration order is fixed.** Dictionaries preserve insertion order
  and `set` iterates in first-seen order.

A function of an [application module](#application-modules) is
the program's, and the program promises the same of it:
[template.md](template.md#modules-from-the-library) says what.

## Names in scope

Resolution order, first match wins:

1. [Predefined variables](#predefined-variables) — `PAGE_NUMBER`, `THIS`,
   and the rest.
2. [Modules and builtins](#modules-and-builtins) — `math`, `time`, `regex`,
   `format`, …
3. [Application modules](#application-modules), which a program
   gives the template load.
4. `parameter` names. A parameter's value has the type its
   [declaration](template.md#parameter) gives, whether the caller
   gave it as text or as a Python value, or it came from `default`
   or `defaultexpr`.
5. `variable` names.
6. Declared fields of the current data record.

A record field shadowed by a variable of the same name is reachable as
`THIS.<name>`. Fields are always reachable that way, which is also how to
reach a field whose name is not a valid identifier, or one that
[`records`](template.md#records) does not declare.

```
amount                      # bare
THIS.amount                 # equivalent
customer.last_name          # nested object
film.title                  # nested object
THIS["odd name"]            # subscript
```

Nested objects come from nested JSON and are declared
`member ... type="object"`.

## Predefined variables

| Name | Type | Meaning |
|---|---|---|
| `THIS` | record | The current data record. Before the record loop reaches one, the first record, [read ahead](layout.md#before-the-first-record); `None` in a report with no records. |
| `ITEM_NUMBER` | int | 1-based index of the current record in the data sequence, so 1 before the record loop reaches one, and 0 in a report with no records. Differs from `REPORT_COUNT` when details are suppressed by `printwhen`. |
| `DATA_COUNT` | int | Total number of records. |
| `REPORT_COUNT` | int | Detail sections printed since the start of the report. |
| `PAGE_COUNT` | int | Detail sections printed since the start of the page. |
| `COLUMN_COUNT` | int | Detail sections printed since the start of the column. |
| *group*`_COUNT` | int | Detail sections printed since the start of the named group. |
| `PAGE_NUMBER` | int | Current page number, 1-based. |
| `COLUMN_NUMBER` | int | Current column number, 1-based, counting the columns the page has opened: 1 on a new page, and one more at each column break, whichever block of columns breaks. So a block inside another block's columns numbers on across them: two columns inside each of two read 1 and 2 in the outer block's first column, and 3 and 4 in its second, while an inner block that the outer one breaks away from in its first column reads 2 in its first column again. |
| *group*`_PAGE_NUMBER` | int | Page number relative to the start of the named group, 1-based. |
| `VERTICAL_POSITION` | float, points | Distance from the top of the frame to where the section being measured begins. |
| `VERTICAL_SPACE` | float, points | Space from there to the frame's reserved bottom — what the section has left to grow into. Across columns, that stops above their footers. |
| `BUILD_TIME` | time | When this run started. Constant for the whole run. |
| `FINAL` | namespace | Every name above but the two vertical ones, and every `variable`, read at the end of a scope instead of now. See [`FINAL`](#final). |

The names divide into two families. `DATA_COUNT` and `ITEM_NUMBER` describe
the **input**: how many records there are, and which one is current. Everything
ending in `_COUNT` other than `DATA_COUNT` describes the **output**: how many
detail sections have been *printed* since the start of some scope. So `DATA_COUNT`
is records and `REPORT_COUNT` is rows on paper, and they differ whenever a `printwhen`
suppresses a detail.

The `_COUNT` names therefore count detail sections, not pages. `PAGE_COUNT` is how
many detail rows this page has printed. For the number of pages, see
[`FINAL`](#final).

`DATA_COUNT` is a total and needs nothing special, because the engine buffers
the whole dataset before laying anything out — the same fact that makes
[keep-together](layout.md#keeping-content-together) lookahead possible. Totals
about the *output* are different: nothing knows how many pages there will be
until there are none left to make.

### Between a group's runs

A group's names are its `_COUNT`, its `_PAGE_NUMBER`, and every variable
it resets, with `reset="group"` and `resetgrp` naming it. Like every name,
they are in scope everywhere, from the start of the report to its end,
and reading one is never an error.

Before the group's first run their values are those of a run that has
not begun: `_COUNT` is 0, `_PAGE_NUMBER` is 1, and each variable holds
what its `init` seeded it with at the start of the report, as every
variable does; see [`iter` and `reset`](#iter-and-reset).

After that, what they hold describes the run of the group in progress,
and between two runs there is none. From the break that ends a run,
once the group's `summary` has been placed if it has one, until the
group opens for its next `title`, their values are **unspecified**:
this document deliberately does not say what they are, and a template
that depends on one depends on the engine that built it.

That time holds an outer group's `summary` and `title`, and the headers
and footers of any eject among them. After a group's last run it lasts
to the end of the report, so the report's `summary` and the last page's
footers are in it for every group.

The eject that ends a page or column at the break is the exception:
its footers read the run that ended, and its headers the run that begins,
as [what a header or footer sees](layout.md#what-a-header-or-footer-sees)
says.

A variable the group only iterates, with `iter="group"` and `itergrp`
naming it, is not among those names: it folds once for each run, and
an outer group's summary is where what it gathered is printed. Nor are
the group's own [deferred values](#final), which resolve to what its
summary read, as [when a scope ends](layout.md#when-a-scope-ends) says.

### `FINAL`

Every name in the table above but two, and every `variable`, is also
reachable as `FINAL.`*name*, which reads the value that name holds
when a scope **ends** rather than the value it holds now. Which scope
is the element's [`evaltime`](template.md#content-sources).

```kdl
field expr="'Page %d of %d' % (PAGE_NUMBER, FINAL.PAGE_NUMBER)" \
      evaltime="report" text="Page 999 of 999"
```

`PAGE_NUMBER` is the page this field prints on. `FINAL.PAGE_NUMBER` is what
`PAGE_NUMBER` reaches by the end of the report, which is the number of pages.
There is no separate name for the page total: it is the page number at the end,
spelled that way.

The same form gives every other end-of-scope value, with no new names
for any of them:

| | |
|---|---|
| `FINAL.PAGE_NUMBER`, `evaltime="report"` | pages in the report |
| `FINAL.PAGE_COUNT`, `evaltime="page"` | detail rows on this page |
| `FINAL.customer_COUNT`, `evaltime="customer"` | rows in this customer's group |
| `FINAL.total_amount`, `evaltime="report"` | a report-scoped variable's final total |
| `FINAL.THIS.region`, `evaltime="page"` | a field of the record the page ends at |

The record a page ends at is `THIS` as that page's footer sees it: the last
that entered the record loop, or the one before it where the page ends
before anything of that record is placed. So where a record's first band
moves to the next page, it is the record before, and where the page ends
at a group break, the last of the runs that ended. On a page that ends
before any record has entered the loop, it is the first record, read ahead.
See [what a header or footer sees](layout.md#what-a-header-or-footer-sees).

`FINAL` holds only names whose value changes as the report is built: the predefined
variables and the `variable` accumulators. A `parameter` is constant, and a record
field belongs to a record rather than to a scope — reach one through `FINAL.THIS`.

Two predefined variables are not in it. `VERTICAL_POSITION` and
`VERTICAL_SPACE` describe a band being measured, where it begins
and what it has left, and when a scope ends no band is being measured,
so neither has a value to give. `FINAL` is not in itself either.
Naming any of the three after `FINAL.` is a validation error.

`FINAL` lives in **`expr` and nowhere else.** `expr` is the only property whose
evaluation `evaltime` defers; a `printwhen`, a `style when`, an `outline title`
and the rest are all evaluated when the band is measured, which is before the scope
ends, so `FINAL` in one of those would have nothing to bind to. Deciding whether to
print a band from a value that does not exist yet is not something the engine can do,
and writing it is a [validation error](template.md#validation) rather than a value
that quietly reads as `None`.

`FINAL` and `evaltime` require each other. `FINAL` in the `expr` of an element with
no `evaltime` has no scope to refer to; an `evaltime` whose `expr` never mentions
`FINAL` defers an expression that would give the same answer either way. Both are
validation errors.

Mechanics — when the substitution happens, and what it costs — are
in [layout.md](layout.md#deferred-evaluation).

`VERTICAL_POSITION` and `VERTICAL_SPACE` are read at
[measurement](layout.md#measure-decide-commit) time, so they describe the frame
the section is being tried against. If the section does not fit and ejects,
it is re-measured in the new frame and both names read the new values.
A band whose expressions reference either is not
[cached](layout.md#measure-decide-commit), because the cache key is
content and width, which do not capture a dependence on position.

## Modules and builtins

### Starlark builtins

Available: `abs` `all` `any` `bool` `bytes` `chr` `dict` `dir` `enumerate` `fail`
`float` `getattr` `hasattr` `hash` `int` `len` `list` `max` `min` `ord` `range`
`repr` `reversed` `round` `set` `sorted` `str` `tuple` `type` `zip`.

`print` is not available — a template has nowhere to print to.

`round` is not one of Starlark's own; the engine predeclares it, which both host
implementations support. It takes **one argument** and rounds **half away from
zero**, which is the same rule as `quantize`, as decimal division, and as
[coordinate rounding](layout.md#coordinates-and-rounding) — one rounding rule
for the whole system rather than three. It is a spelling of `math.round` rather
than a new capability, and there is no digits argument because `quantize`
already covers that ground for the type where it matters.

It answers with an **int**, where `math.round` answers with a **float**:
`round(2.5)` is `3` and `math.round(2.5)` is `3.0`. That is the only way
the two spellings differ. `math` is the host Starlark's own module and what
its functions return is not this engine's to change; `round` is predeclared
here and is free to be the convenient shape. A decimal keeps its exactness on
the way through: `round(decimal("2.5"))` is `3` without becoming a float first.

List and dict comprehensions, conditional expressions (`a if c else b`),
and slicing are all available.

### Methods

Every value in scope is **frozen**: records, parameters, and variable
accumulators cannot be mutated from an expression. The mutating methods below
exist but fail on a frozen receiver, so in practice only the query methods
are usable.

| Type | Methods |
|---|---|
| string | `capitalize` `codepoint_ords` `codepoints` `count` `endswith` `find` `format` `index` `isalnum` `isalpha` `isdigit` `islower` `isspace` `istitle` `isupper` `join` `lower` `lstrip` `partition` `removeprefix` `removesuffix` `replace` `rfind` `rindex` `rpartition` `rsplit` `rstrip` `split` `splitlines` `startswith` `strip` `title` `upper` |
| list | `index` — plus the mutating `append` `clear` `extend` `insert` `pop` `remove` |
| dict | `get` `items` `keys` `values` — plus the mutating `clear` `pop` `popitem` `setdefault` `update` |
| set | `difference` `intersection` `issubset` `issuperset` `union` — plus the mutating `add` `clear` `discard` `pop` `remove` `symmetric_difference`. There is no `update`; sets also support `\|` `&` `-` |
| bytes | `elems` |

A `list` or `set` variable is frozen too, so build a new value rather than
extending one:

```
', '.join(sorted(set(all_tags)))
```

### `math`

`ceil` `floor` `round` `mod` `pow` `sqrt` `fabs` `exp` `log` `hypot` `copysign`
`remainder`, the trigonometric and hyperbolic functions, `degrees`, `radians`,
`gamma`, and the constants `pi` and `e`.

### `time`

Constructors: `time.time(year=, month=, day=, hour=, minute=, second=,
nanosecond=, location=)`, `time.parse_time(s, format=, location=)`,
`time.from_timestamp(sec, nsec=)`, `time.parse_duration(s)`.

`time.now` is **not** available; see [Determinism](#determinism).
`time.is_valid_timezone(name)` is.

Every constructor that is not given a location produces a time in **UTC**,
`time.from_timestamp` included. A timestamp read in the host's local zone
would give a report whose text depended on the machine that built it, which
is the thing [Determinism](#determinism) rules out. `time.time` takes each
calendar field as **zero** where it is not given, and carries an
out-of-range one, so `time.time(year=2005)` is 30 November 2004: month 0
is the month before January and day 0 the day before the first of it.

A time value has `.year .month .day .hour .minute .second .nanosecond .unix
.unix_nano`, plus `.in_location(name)` and `.format(spec)`.

`time.parse_time(s)` reads an RFC 3339 timestamp, offset and all.
Given a `format`, it reads the text by that format's
[directives](#date-formats) instead, and a time whose format
names no zone is in `location`, UTC unless it is given.

Times compare with `<` `<=` `==` and so on. Subtracting two times gives a
**duration**; adding a duration to a time gives a time. A duration has `.hours
.minutes .seconds .milliseconds .microseconds .nanoseconds`, all floats,
and the module supplies the constants `time.hour` `time.minute` `time.second`
`time.millisecond` `time.microsecond` `time.nanosecond` to build them from.

```
(period_end - period_start).hours / 24        # days in the period
rental_date + 3 * time.hour
```

`.format` writes a time as `strftime` does:

```
rental_date.format("%d.%m.%Y")          # → "24.05.2005"
```

### `strftime`

```
strftime(t, spec) -> string
```

Formats a time by the directives of [date formats](#date-formats).
`t.format(spec)` writes the same.

```
strftime(rental_date, '%d.%m.%Y')       # → "24.05.2005"
strftime(rental_date, '%H:%M:%S.%f')    # → "22:53:30.000000"
```

### Date formats

Every date format a template spells takes the same directives:
`strftime`, a time's `.format`, `time.parse_time`, and the `format`
of a `date` or `datetime` [parameter](template.md#parameter) or
[member](template.md#records).

| Directive | Writes | Reads |
|---|---|---|
| `%Y` | the year, four digits | four digits |
| `%y` | the year of the century, two digits | two digits: `69` to `99` are 1969 to 1999, `00` to `68` are 2000 to 2068 |
| `%m` | the month, `01` to `12` | `1` to `12`, the leading zero optional |
| `%d` | the day of the month, `01` to `31` | `1` to `31`, a leading zero or space optional |
| `%H` | the hour, `00` to `23` | `0` to `23`, a leading zero or space optional |
| `%I` | the hour of a twelve-hour clock, `01` to `12` | `1` to `12`, a leading zero or space optional |
| `%p` | `AM` or `PM` | `AM` or `PM`, which moves an `%I` hour and nothing else |
| `%M` | the minute, `00` to `59` | `0` to `59` |
| `%S` | the second, `00` to `59` | `0` to `59` |
| `%f` | the microseconds, six digits, cut rather than rounded | one to six digits of a fraction: `5` is half a second |
| `%j` | the day of the year, `001` to `366` | `1` to `366`, which then decides the month and the day |
| `%B` | the month's name, `January` | a month's name |
| `%b` | the first three letters of it, `Jan` | the same |
| `%A` | the weekday's name, `Monday` | a weekday's name, which decides nothing |
| `%a` | the first three letters of it, `Mon` | the same |
| `%z` | the offset in hours and minutes, `+0300`; seconds, which some zones' early offsets had, are left off | `Z`, or a sign, hours, minutes, and optionally seconds, with a colon between each or none: `+0300`, `+03:00`, `+03:00:30` |
| `%Z` | the zone's abbreviation, `EEST`, or the offset where it has none | letters: `UTC`, `GMT`, `UT`, and `Z` are UTC, and any other name leaves the time in its location |
| `%%` | `%` | `%` |

Names are English whatever the machine's locale, and a digit is an ASCII
digit, so that a report writes and reads the same on every machine that
builds it. A directive the table does not list is an error, and so is
a `%` that ends a format.

Any other text is literal, and a format needs at least one directive
other than `%%`, which is only a `%`. One with none would write the same
text for every time, so it is an error. A layout that spells a date by
example, as `02.01.2006` does, is such a format:
`rental_date.format("02.01.2006")` is refused, rather than writing
`02.01.2006` on every row. A `format` property is checked when the
template loads, and a format in an expression when it runs. An empty
`format` on a parameter or a member is no format at all, and the value
is read as RFC 3339.

Reading follows Python's `strptime`, except where this section says
otherwise. Names and literal text match in any case, and a run of whitespace
in the format matches any run of whitespace in the text. The whole text
has to match: text left over is an error. Numbers written together,
with nothing between them, are each read at their full width, leading zero
and all: `%d%m%Y` reads `01012005` and refuses `1012005`. Python's `strptime`
would read that as 10 January, though it is as likely 1 January written
as a number, which lost its leading zero. The last of them is held
to its width too, or `%H%M` would read `105`, which is 01:05 written
as a number, as 10:05. A number on its own still needs no leading zero.
A field the format does not read is Python's default for it: the year 1900,
January, the first, and midnight. A date that does not exist, such as
30 February, is an error, and so is a second of 60. A format cannot read
the same directive twice.

A time read is in the location the caller gives, which for a parameter
or a member is UTC, unless the format reads a zone: `%z` takes the offset
from the text, and `%Z` takes UTC from a name that spells it.

```
time.parse_time("24.05.2005", format="%d.%m.%Y")
time.parse_time("24 May 2005 10:53PM +03:00", format="%d %B %Y %I:%M%p %z")
```

### `regex`

| Function | Returns |
|---|---|
| `regex.test(pattern, text)` | `True` when the pattern matches somewhere in the text |
| `regex.extract(pattern, text)` | the first match, or `None` |
| `regex.extract_all(pattern, text)` | every match, as a list |
| `regex.replace(pattern, text, replacement)` | the text with every match replaced |
| `regex.split(pattern, text)` | the pieces between the matches, as a list |
| `regex.escape(text)` | a pattern that matches the text literally |

A pattern is written in the syntax [Patterns](#patterns) gives,
and flags go inside it. The pattern comes first in every function,
and the arguments may also be given by name: `pattern`, `text`,
and `replacement`. Each must be a string. Anything else is an error
that names the function, the argument, and the type, as in
`regex.test() wants a string text, got NoneType`, so a `nullable`
field needs a guard: `code and regex.test(p, code)`.

```
regex.test(r'^\d{4}$', code)                     # "2005" yes, "2005\n" no
regex.extract(r'\d+', 'Room 12b')                # "12"
regex.extract(r'(\d{4})-(\d{2})', '2005-05-24')  # ("2005", "05")
regex.extract_all(r'(\w+)=(\w+)', 'a=1, b=2')    # [("a", "1"), ("b", "2")]
regex.replace(r'\s+', name, ' ')                 # one space between words
regex.replace(r'(\d{2})\.(\d{2})\.(\d{4})', d, '$3-$2-$1')
regex.split(r'[,;]\s*', 'a, b;c')                # ["a", "b", "c"]
regex.test('^' + regex.escape(prefix) + r'\d+$', code)
```

`regex.test` is true for a match anywhere in the text. To match
the whole text, anchor the pattern with `^` and `$`: `$` is the end
of the text, and never the place before a final newline.

`regex.extract` gives the first match in a shape the pattern decides:
the match's text when the pattern has no group, that group's text
when it has one, and a tuple of the groups' texts when it has more.
`(?:...)` is not a group for this count, and a named group is.
A group that took no part in the match is `None`, and so is the result
when nothing matches, so for a pattern with one group `regex.test`
is what tells the two apart. An empty match is `""`, which is false:
where a pattern can match empty, compare the result with `None`.
`regex.extract_all` gives every match, left to right, each in the
same shape.

`regex.extract_all`, `regex.replace`, and `regex.split` find their
matches by one rule. After a match, the next search starts where it
ended, or one character later if the match was empty, and an empty
match that starts where the previous one ended is left out. So `x*`
in `abxd` matches `""`, `""`, `x`, and `""`, and replacing it with `-`
gives `-a-b-d-`. Python's `re` keeps the empty match the rule leaves
out, and would give `-a-b--d-`.

`regex.split` cuts the text at each match. An empty match at the very
start or end of the text cuts nothing, a group adds nothing to the
result, and an empty text is one empty piece. So `regex.split('x*', 'axb')`
is `["a", "b"]`, and `regex.split(',', 'a,b,')` is `["a", "b", ""]`.

A replacement is literal text, except for `$`:

| In the replacement | Stands for |
|---|---|
| `$` and digits, as in `$1` or `$12` | the group with that number; `$0` is the whole match |
| `${1}`, `${name}` | the group with that number or name |
| `$$` | one `$` |

The digits after a bare `$` are one number, as many as there are,
so `$1x` is group 1 and then `x`, and `${1}0` is group 1 and then `0`.
Any other `$` is an error, and so is a group the pattern does not have.
Both are checked on every call, whether the text has a match or not,
so a template whose replacement is wrong fails on its first record.
A group that took no part in the match is empty text, and a backslash
is literal.

`regex.escape` puts a backslash before each of `\ . + * ? ( ) | [ ] { } ^ $`
and leaves every other character as it is, so the pattern it gives
matches the text and nothing else.

A pattern goes through three readers: KDL, then Starlark, then the
pattern syntax. Starlark refuses an escape it does not know, so `'\d'`
does not compile ([Literals](#literals)). Write a pattern as a raw
Starlark string, and the expression as a raw KDL string, so that
neither reader touches a backslash:

```kdl
field expr=#"regex.replace(r'\s+', name, ' ')"# width=200 height=12
```

In an ordinary KDL string every backslash is doubled:
`expr="regex.replace(r'\\s+', name, ' ')"`.

### Patterns

The syntax is RE2's, the one Go's `regexp` reads, with the refusals
below. A pattern is checked when its function runs, as a date format
in an expression is, and a refused one is an error that names the
function, the pattern, and where in it the trouble starts.

| Construct | Matches |
|---|---|
| any character but `\ . + * ? ( ) \| [ { ^ $` | itself |
| `\` and an ASCII character that is not a letter or a digit | that character |
| `\a` `\f` `\t` `\n` `\r` `\v` | bell, form feed, tab, newline, carriage return, vertical tab |
| `\x` and two hex digits, `\x{` hex digits `}` | the character with that code point |
| `.` | any character but a newline; with the `s` flag, any character |
| `[...]`, `[^...]` | a class, and its complement |
| `\d` `\D` | an ASCII digit, and anything else |
| `\s` `\S` | tab, newline, form feed, carriage return, or space, and anything else |
| `\w` `\W` | an ASCII letter, digit, or underscore, and anything else |
| `\p{..}` `\P{..}` | a character in a Unicode general category, such as `L`, `Lu`, `LC`, or `Cn`, and anything else; `C` holds `Cn`, the unassigned code points, `Any` is every character, and a `^` before the name complements it, so `\p{^L}` is `\P{L}` |
| `^` `$` | the start and the end of the text; with the `m` flag, of a line |
| `\A` `\z` | the start and the end of the text, whatever the flags |
| `\b` `\B` | an ASCII word boundary, and anything else |
| `(...)` | a group |
| `(?P<name>...)`, `(?<name>...)` | a named group; the name is ASCII letters, digits, and underscores, and does not start with a digit |
| `(?:...)` | a group that captures nothing |
| `(?flags)`, `(?flags:...)` | flags from `i`, `m`, and `s` to turn on, then optionally `-` and flags to turn off |
| `*` `+` `?` `{n}` `{n,}` `{n,m}` | repetition, longest first |
| any of those followed by `?` | repetition, shortest first |
| `a\|b` | either; the first that leads to a match wins |

Inside a class go single characters, ranges such as `a-z`, the escapes
above, and `\d`, `\s`, `\w`, `\p{..}`, and their complements. A `]`
first in the class is literal, a `-` is literal first, last, or escaped,
and a `[` must be escaped. There are no set operations: `[a&&b]` is
`a`, `&`, or `b`.

A flag group with no `:` holds to the end of the group it is in,
across a `|`. So in `(a(?i)b|c)d`, the `b` and the `c` ignore case
and the `d` does not.

Python's `re` and Go's `regexp` read some patterns two ways.
The dialect fixes one meaning for each:

- `$` is the end of the text, and with `m` the end of a line.
  `regex.test(r'a$', 'a\n')` is false.
- Only a newline ends a line, for `.` and for `m`.
- `\d`, `\s`, `\w`, and `\b` are ASCII. `\w` does not match `Š`,
  `\d` does not match `٣`, and `\s` matches neither a vertical tab
  nor a no-break space. For letters beyond ASCII, write `\p{L}`,
  or `[\p{L}\d_]` for a word character. There is no boundary
  by Unicode: `\b` falls between `a` and `š`, since `š` is not
  an ASCII word character.
- `i` folds case by Unicode's simple case folding, one character
  to one. `(?i)k` matches the Kelvin sign and `(?i)s` matches `ſ`,
  but `(?i)i` does not match the dotless `ı`, and `(?i)ss` does not
  match `ß`.
- Under `i`, each item of a class is folded before anything is
  complemented. `(?i)[^k]` matches neither `K` nor the Kelvin sign,
  and `(?i)\W` does not match `k`.

Which characters are in `\p{L}`, and which fold together, is the
Unicode database's to say, and each engine reads the version
it was built with, as for [quoted strings](#quoted-strings).

A pattern may not hold:

- a backreference, `\1` or `(?P=name)`, lookahead or lookbehind,
  an atomic group, possessive repetition such as `a*+`, a conditional,
  or a comment, `(?#...)`;
- the flags `x`, `a`, `L`, `u`, or `U`, or a flag group with no flag,
  `(?)`;
- `\Q...\E`, for which `regex.escape` gives the pattern;
- a POSIX class such as `[[:alpha:]]`, or any other `[` inside a class
  that is not escaped;
- `\pL` without braces, which is written `\p{L}`, or any name
  but a category's short name and `Any`: a script, `\p{Greek}`,
  a long name, `\p{Letter}`, a short name in another case, `\p{lu}`,
  `\p{ASCII}`, or `\p{Assigned}`;
- `\u`, `\U`, or `\N{...}`, for which `\x{...}` is the spelling,
  an octal escape such as `\101` or `\0`, or `\Z`, which is written `\z`;
- `\G`, `\C`, `\e`, or a backslash before any other letter or digit
  the table does not list, or before a character beyond ASCII;
- a `{` that does not begin a count, as in `a{,3}`, for which `\{`
  is a literal brace;
- a range that starts or ends at a class, as in `[\d-z]`,
  or a `-` inside a class that is not first or last;
- two groups with one name;
- a repetition right after a flag group, as in `a(?i)+`;
- a part that can match empty text, under a repetition that may
  repeat it more than once, as in `(a*)+`, `(?:\d*|[a-z])+`,
  `(a?){2}`, or `\b+`. Python's `re` ends such a loop at the first
  turn that matches empty and Go's `regexp` does not, so the two would
  match different text. Write the part so that it needs a character,
  as `(?:\d+|[a-z])+` or `[\da-z]+`. A `?` or a `{0,1}` may still
  follow such a part;
- a count above 1000, or counts along nested repetitions whose product
  is above 1000, where a range counts its upper bound, `{n,}` counts `n`,
  and `*`, `+`, and `?` do not count, so `(a{10}){100}` is taken and
  `(a{10}){101}` is not;
- groups nested more than 100 deep;
- a `\x` that names a surrogate or a code point above 10FFFF.

How long a match takes is each engine's own. Go's `regexp` takes time
in proportion to the text. Python's `re` backtracks, so in an engine
built on it a pattern that repeats a repetition of the same text,
such as `(a+)+$`, takes time that doubles with each character of a text
it does not match: close to a second at 24 characters. Write such
a pattern without the nesting, as `a+$`.

### `format`

See [Formatting](#formatting).

### Application modules

A program that loads a template through the library may give the load
modules of its own, as [template.md](template.md#modules-from-the-library)
describes. Each is a value of type `module`, as `math` is, and its members
are the program's functions and constants. With a module `units` whose
`convert` is a function and whose `KINDS` is `("length", "mass")`:

| Expression | Result |
|---|---|
| `units.convert(weight, "lb")` | what the function returned, converted |
| `units.KINDS` | `["length", "mass"]`, a list |
| `type(units)` | `"module"` |
| `type(units.convert)` | `"builtin_function_or_method"` |
| `str(units.convert)` | `"<built-in function convert>"` |
| `dir(units)` | `["KINDS", "convert"]` |
| `units.missing` | error: `units has no member 'missing'` |

A call that does not fit is said as for a lambda
([Calling a function](#calling-a-function)), with the member's name
where a lambda's message says `lambda`:
`function convert missing 1 argument (unit)`. A function that takes
a parameter a lambda cannot have, such as `*args`, gives Python's
own message after the function's name. An error the function raises
names it too: `units.convert: KeyError: 'oz'`. A function of a module
may be entered again, since the rule against it is about a `lambda`.

**A function sees only its arguments.** It does not see `PAGE_NUMBER`,
`THIS`, a parameter, a variable, a record's field, or another module
unless the expression passes it. The names an expression reads
are then the ones the engine can see, which is what reusing a group's
key and deferring a field with `evaltime` depend on. A module passed
as an argument arrives as the engine's module value.

**A result is converted as it returns,** as a record's value from
the library is: a `decimal.Decimal` becomes an exact decimal,
a `datetime` a time, a mapping or an object a record, and a tuple a list.
A result with no counterpart is an error naming the function:
`result of units.convert: want a value a record can hold, got set`.

A template that uses a module its load was not given fails where
the expression is evaluated, with `undefined: units`, as it would
for any unknown name. A `parameter` or a `variable` named like
a module is refused when the template loads, since the module would
hide it, and so is a group whose `_COUNT` or `_PAGE_NUMBER` name
is a module's. A group's own name is not one an expression reads,
so a group may be named like a module. A record field with a module's name
is shadowed, as one named `math` is, and stays reachable as `THIS.units`.

## Strings

**A string is a sequence of codepoints.** `len`, indexing, slicing and
comparison all work in those terms, so `len("Šķūnis")` is 6, the six letters —
and not 9, the number of bytes UTF-8 spends on them.

This matters more than it looks. Under byte indexing `title[:20]` can stop
in the middle of a multi-byte sequence, and the result is not a string that
means anything: it does not raise, it reaches the printout, and it surfaces
as a broken glyph in a PDF. Nothing catches it while the test data is ASCII.
Every report this engine formats is a candidate for text that is not.

Two methods iterate:

```
"Šķūnis".codepoints()        # "Š", "ķ", "ū", "n", "i", "s"
"Šķūnis".codepoint_ords()    # 352, 311, 363, 110, 105, 115
```

**A string holds no surrogates.** U+D800 to U+DFFF are not characters,
and no string holds one:

- `str` of a bytes value decodes it as UTF-8, and each byte that is not part
  of a valid sequence becomes U+FFFD, one per byte: `str(b'\xe2\x82A')` is
  two U+FFFD and an `A`.
- `chr` and `%c` give U+FFFD for a surrogate's code point.
- A string or bytes literal whose escape names one is an error:
  `'\ud800'` does not compile. See [Literals](#literals).
- A JSON record or parameter value whose `\u` escape spells half
  a surrogate pair on its own reads it as U+FFFD.

The `repr` of a bytes value is the other way round: there, each byte that
is not part of a valid sequence is written as an escape, `b"\xe2\x82"`.

There is deliberately **no `elems` or `elem_ords` on a string**. Those are
the byte pair, and under codepoint indexing they have nothing left to mean.
`bytes` keeps its own `elems`, because bytes are bytes and iterating them
by byte is the whole point.

This is a departure from `starlark-go`, whose string is a Go string and
therefore a sequence of bytes. It is not a departure from Starlark: the Rust and
Java implementations both count codepoints, and the byte reading is an artifact
of one host language rather than a property of the language being hosted.

### Literals

A string or bytes literal is read by Starlark's rules,
and where Python's differ, an expression gets Starlark's answer.

The prefixes are `r`, `b`, and `rb`, in lower case. Python's others do
not compile: `u'A'` is an error, and so are `R'A'`, `B'A'`, and `br'A'`.
Two literals in a row are an error too, where Python would join them:
`'A' 'B'` does not compile, and `'A' + 'B'` is the spelling.

These are the escapes, in a string literal and a bytes literal alike:

| Escape | Stands for |
|---|---|
| `\\`, `\'`, and `\"` | the character after the backslash |
| `\a`, `\b`, `\f`, `\n`, `\r`, `\t`, and `\v` | bell, backspace, form feed, newline, carriage return, tab, and vertical tab |
| `\` and one to three octal digits, as in `\101` | a byte, by its value |
| `\x` and two hexadecimal digits, as in `\x41` | a byte, by its value |
| `\u` and four hexadecimal digits, or `\U` and eight | a character, by its code point |
| `\` at the end of a line | nothing: the literal goes on |

Any other backslash is an error, and so is an escape cut short:

```
'C:\data'          # invalid escape sequence \d
'\N{DIGIT ONE}'    # invalid escape sequence \N
'\x4'              # truncated escape sequence \x4
```

A Windows path is the usual way to meet the first: the expression wants
`'C:\\data'` or `r'C:\data'`. In a template, KDL reads its own escapes
before Starlark does, so that is `expr="'C:\\\\data'"`, or in a raw KDL
string `expr=#"'C:\\data'"#`; see [Expression](template.md#expression).
`\N{...}` is Python's, and Starlark has no named escapes.
A raw literal has no escapes at all, so a backslash in one is a backslash.
A line break written into a triple-quoted literal is a newline in its value,
whether the text spells it `\r\n`, `\r`, or `\n`.

**A string literal names a byte only up to 0x7F.** In a string literal,
a `\x` or octal escape may name 0x7F at most: `'\x7f'` and `'\177'`
compile, and `'\x80'`, `'\377'`, and `'\400'` do not. The error names
the escape and the `\u` spelling of its character, `\u00FF` for `'\xff'`.
Write that, or the character itself. The rule holds where the bytes
would spell a valid character, too: `'\xc3\xa9'` does not compile,
and `'\u00e9'` and `'é'` do.

Starlark reads a `\x` or octal escape as a byte, which is what it is
in a bytes literal. Below 0x80 a byte and a codepoint are the same thing.
Above it they are not, and a string holds codepoints, so its byte escapes
stop there. A bytes literal takes any byte, as in `b'\xff'`, and `r'\xff'`
is the four characters it shows.

**A bytes literal holds a character as its UTF-8.** A character above ASCII,
written as itself or with `\u` or `\U`, stands for the bytes of its UTF-8
encoding: `b'ÿ'` and `b'\u00ff'` are both `b"\xc3\xbf"`. An octal escape
in a bytes literal stops at `\377`, the largest byte, and a `\u` or `\U`
escape that names a surrogate, or a code point above `\U0010FFFF`, is
an error, as it is in a string literal.

### Quoted strings

`repr` and `%q` quote a string, and so does `str` of a container
for each string inside it. The quotation marks are double, and inside them
a character is written as itself where Unicode calls it printable:
a letter, a mark, a number, punctuation, or a symbol, or the ASCII space.
That is Python's `str.isprintable` and Go's `strconv.IsPrint`, which agree.
Every other character is escaped:

| Character | Written |
|---|---|
| `"` and `\` | `\"` and `\\` |
| bell, backspace, form feed, newline, carriage return, tab, and vertical tab | `\a`, `\b`, `\f`, `\n`, `\r`, `\t`, and `\v` |
| any other below U+0080 | `\x` and two hexadecimal digits: `\x00`, `\x7f` |
| any other below U+10000 | `\u` and four: `\u00a0`, `\u200b` |
| any other | `\U` and eight: `\U000e0001` |

So `Š` and an emoji are themselves, and a no-break space, a soft hyphen,
a zero-width joiner, the line and paragraph separators, a private-use
character, and a code point Unicode has not assigned are all escaped.
What a quoted string writes is a literal that reads back as the string
it quoted.

```
repr("Š\t")            # "Š\t"
repr("a\u00a0b")       # "a\u00a0b"
repr("\x07")           # "\a"
```

The hexadecimal digits are lower case.

The `repr` of a bytes value reads the bytes as UTF-8 first. A character
they spell is written as a string's is, and a byte that is not part of
one is `\x` and its value: `repr(b'\xc2\xa0\xff')` is `b"\u00a0\xff"`.
A character on its own, as a [missing glyph](template.md#missing-glyphs)
is named in a warning, is quoted the same way in single quotes,
where `'` is escaped rather than `"`.

This is also how the [command line](cli.md#sr-inspect) quotes text
a person reads: the dump of a printout, a check's report, and a diagnostic.

Which characters are printable is the Unicode database's to say,
and the database grows. An engine reads it from the version of Unicode
it was built with, so a character assigned after that version is escaped
by it and written as itself by an engine built with a later one.

## The `decimal` type

A member declared `type="decimal"` produces `decimal` values,
and the type is available to expressions.

```
decimal("19.99")            # from a string
decimal(5)                  # from an int
```

Arithmetic:

- `+` `-` `*` between decimals, or a decimal and an int, are **exact**.
  The result's scale is what exactness requires: adding two 2-place values
  gives 2 places, multiplying them gives 4.
- `/` between decimals produces a decimal quantized to 6 fractional digits,
  rounding half away from zero. Use `quantize` for a different scale.
- Comparisons between decimals are exact, and `min`, `max` and `sorted` follow
  them.
- **A decimal compares with an `int`**, exactly. Write `amount > 0`. Three
  things follow together, and an implementation that takes only the first
  is wrong: ordered comparison works, `decimal("1") == 1` is therefore true,
  and the two **hash equal**, or a dict keyed on one of them breaks. An int
  is an exact integer and a decimal is an exact number, so nothing is lost
  either way and there is no reason for the types to be strangers.
- **A decimal and a float do not mix.** Arithmetic between them is an error,
  and so is an ordered comparison; that mixing is genuinely lossy, which is
  the difference from `int`. Convert deliberately with `float(d)` or
  `decimal(str(f))`. `==` is the exception, and is **false** rather than
  an error — the dialect's answer for two values that cannot be compared —
  so `decimal("1") == 1.0` is false while `decimal("1") == 1` is true.

Helpers:

```
quantize(d, places)         # round to `places` fractional digits, half away from zero
abs(d)                      # magnitude, exact
float(d)                    # explicit, lossy
str(d)                      # plain decimal text, no exponent
int(d)                      # truncates toward zero
```

The `math` module is **not** among these. Its functions take an int or a float
and refuse a decimal, because a conversion the language makes silently is the
one thing the decimal rules exist to prevent. Write `math.floor(float(d))`, or
`quantize(d, 0)` where the answer should stay exact.

What they answer with is the host module's business rather than this
specification's, and it is not uniform: `ceil` and `floor` give an **int**,
and `round`, `sqrt`, `pow` and the rest give a **float**.

`calc="sum"`, `"avg"`, `"min"`, `"max"` over decimals produce decimals;
`avg` quantizes like `/`. `"std"` and `"var"` produce floats.

## Functions

A `lambda` makes a function, and a function is a value.

```
sorted(rows, key=lambda row: row.amount)
(lambda net, rate=0.21: net * (1 + rate))(100)
```

`lambda` is not a dialect option, unlike `set` and the two that
[Language](#language) leaves off. `starlark-go` retired the flag that
switched it off, so an engine hosting Starlark has a lambda whether it
chose one or not. What is left to choose is the parameter grammar.

This dialect takes **plain parameters and their defaults**. Starlark's own
lambda takes three forms more: `*args`, `**kwargs`, and the bare `*` that
makes the parameters after it keyword-only. The reference takes all three
and this engine refuses them, which is a registered divergence rather than
a settled rule: a call here already refuses a starred argument, and
narrowing is the half of the decision that can be taken back.

A parameter may not be named `__debug__`, which Starlark treats as
an ordinary identifier and the reference accepts. That one is a limit
of this engine's host rather than a choice, and it is registered with
the other three.

A parameter may not be repeated. `lambda total, total: total` is
`duplicate parameter: total` in both engines.

Python's `/` is not Starlark's, and both engines refuse it.

A parameter is local to its lambda, the way a comprehension variable is
local to its comprehension. Everything else the body names is read
where the lambda is written, and so is a default: in

```
lambda net, rate=vat: net * (1 + rate)
```

`vat` is read once, where the lambda is made, and not again when it is
called.

### A function as a value

| | |
|---|---|
| `type` | `function`; a predeclared name is a `builtin_function_or_method` |
| `str`, `repr` | `<function lambda>` |
| truth | every function is true |
| `==` | identity, so two lambdas written out separately are never equal |
| hashing | hashable, so a function works as a `dict` key or a `set` member |

Neither a function's text nor its address is in its `repr`, so two
functions a printout writes cannot be told apart in it. That is the price
of [Determinism](#determinism): an address differs from one run to the
next, and a printout holding one would not be reproducible.

The same holds for the callables the engine predeclares. A builtin is
`<built-in function len>` and a method taken off a value without calling
it is `<built-in method upper of string value>`, naming the type rather
than the value it is bound to:

```
str(len)             # <built-in function len>
str(math.pow)        # <built-in function pow>
str('ab'.upper)      # <built-in method upper of string value>
str([1, 2].append)   # <built-in method append of list value>
```

### Calling a function

A call fills the parameters from the left, then by name. A call that
does not fit fails with the function named, the way a builtin's does:

| The call | What it says |
|---|---|
| too few | `function lambda missing 1 argument (rate)` |
| too many | `function lambda accepts 2 positional arguments (3 given)` |
| too many, where a default could have taken one | `function lambda accepts at most 2 positional arguments (3 given)` |
| a name that is not a parameter | `function lambda got an unexpected keyword argument "vat"` |
| a name already filled from the left | `function lambda got multiple values for parameter "rate"` |
| any argument at all, to a function that takes none | `function lambda accepts no arguments (1 given)` |

A function **already running cannot be entered again**. This is what
[Language](#language) means by no recursion, and with `lambda` it is
reachable: a function handed itself as an argument can call itself
through that parameter, and the second entry fails with

```
function lambda called recursively
```

The rule is about the `lambda` in the template rather than about the
value, so two functions made from one `lambda` are one function for it.
A `sorted` key is not affected: it is called once per comparison and
each call ends before the next begins.

### A function in a variable

A `variable` holds a function the way it holds any other value,
and that is the only way a function gets a name:

```kdl
variable "twice" expr="lambda value: value * 2" calc="last" reset="report"
```

A later expression calls `twice(21)` and gets `42`. The [`calc`](#calc)
values that collect rather than combine are the ones that make sense:
`first`, `last`, `list`, `set`, and `count`. `sum` of two functions fails,
and so does every other accumulator that adds its values together.

It is not a way to recurse, and for a reason of its own. A lambda reads
a variable as it stood when the lambda was made rather than as it stands
when the lambda is called, so a lambda that names its own variable
reaches the value from before itself. On the first record that value is
the empty accumulator, `None`, and the call fails there. The rule that
a running function cannot be entered again never comes into it.

### A mutable default

A default is evaluated once, where the lambda is written, so
a default that is a list or a dict is shared by every call
of that one function value:

```
lambda seen=[]: seen
```

Both engines let such a default be mutated, which makes it the one way
a value outlives a single evaluation without going through a
`variable`. **Do not rely on it.** What the default accumulates counts
how many times the engine evaluated the expression, which is not
something the template decides, and the two engines do not agree on that
count for a field that is measured before it is placed. Every other
value in scope is [frozen](#methods), and this is the gap in that rule.

## Truth values

`printwhen`, `style when`, `eject when`, and `outline when` take an expression
and test it for truth. The rules:

| Value | True when |
|---|---|
| `None` | never |
| bool | it is `True` |
| int, float | non-zero |
| `decimal` | non-zero |
| string, list, dict, set | non-empty |
| time | it is not the **zero time** (year 1, January 1, midnight UTC) |
| duration | non-zero |
| function | always |
| record | it is not `None` — an empty record is still true |

The time rule matters for the common "is this field filled in?" test. A JSON
`null` in a `nullable` member becomes `None`, which is false, so this suppresses
the field when there is no return date:

```kdl
field expr="strftime(return_date, '%d.%m.%Y')" printwhen="return_date"
```

A stored timestamp that happens to *be* the zero time is also false. Where that
distinction matters, test for it exactly:

```kdl
field expr="…" printwhen="return_date != None"
```

A JSON `null` in a member that is **not** `nullable` is an error naming the
member and the record index, not a silent `None`.

## Formatting

Numeric presentation happens in the engine, not inside expressions:
Starlark's `%` operator supports no flags, width, or precision,
and `.format()` rejects format specs.

### The `format=` property

`field format=` and `barcode format=` are applied by the engine to the
expression's result, using a `%`-style specification with the full set
of flags, width, and precision:

```kdl
field expr="amount" format="%.2f"
field expr="ITEM_NUMBER" format="%3d."
field expr="(customer.last_name, customer.first_name, customer_amount)"
      format="Total for %s, %s: %.2f"
```

A tuple result spreads across the conversions positionally;
the count must match exactly. The default is `"%s"`.

Supported conversions: `%s` `%q` `%d` `%i` `%o` `%x` `%X` `%b` `%e` `%E`
`%f` `%g` `%G` `%c` `%%`, each accepting the flags `-` `+` `#` `0` `' '`,
a width, and a precision. `%q` is a [quoted string](#quoted-strings);
`%i` is an alias for `%d`. There is no `%r`. A literal percent sign is `%%`,
in both formatters: every `%` begins a conversion, so an unknown letter
after one is an error and a `%` that ends the string is a truncated conversion
rather than a percent sign.

`%d` and the float conversions accept `decimal` values and format them exactly:
`%.2f` on a decimal rounds half away from zero without going through a float.
An **integer** conversion of a decimal rounds it the same way — `%d` of
`decimal("1.9")` is `2` — while an integer conversion of a **float** truncates
toward zero, so `%d` of `1.9` is `1`. The two differ because a decimal is exact
and there is a right answer to round to; and `int(d)` is a conversion rather
than a rendering.

`%s` on a float uses the shortest representation that round-trips, so `1.0/3`
renders as `0.3333333333333333`. Give a precision.

Shortest is a count of digits and not a shape, so the shape is fixed here too:
a float is written in **exponent notation when its decimal exponent is below −4
or at least 6**, and positionally otherwise, with a trailing `.0` on a
positional form that would otherwise read as an integer. `123456.0` stays
itself, `1234567.0` is `1.234567e+06`, and `0.0001` stays positional while
`0.00001` is `1e-05`. `%g` with no precision is the same rule; `%e` and `%f`
are always their own shape. Two implementations that each write the shortest
digits can still disagree about where to turn over, and this is where.

### The `format` builtin

The same formatter, callable from an expression:

```
format("%.2f", amount)
format("%s, %s", customer.last_name, customer.first_name)
```

Use this rather than `%` whenever precision is involved.

### Starlark's own `%`

Available for plain conversions:

```
'%s, %s' % (customer.last_name, customer.first_name)
```

Supported: `%s` `%r` `%d` `%i` `%o` `%x` `%X` `%e` `%f` `%g` `%E` `%G` `%c` `%%`,
with no flags, width, or precision. The argument count must match.

Prefer `format`.

## Variables

A `variable` folds a value into an accumulator as records are consumed.

```kdl
variable "total_amount"    expr="amount" calc="sum"   reset="report"
variable "row_number"      expr="1"      calc="sum"   reset="page"
variable "customer_amount" expr="amount" calc="sum"   reset="group" resetgrp="customer"
variable "first_title"     expr="film.title" calc="first" reset="group" resetgrp="customer"
```

### `calc`

| `calc` | Result | Retains values |
|---|---|---|
| `first` | the first value folded since the last reset | no |
| `last` | the most recent value | no |
| `count` | number of values folded | no |
| `sum` | sum | no |
| `avg` | sum ÷ count | no |
| `min` / `max` | extremum | no |
| `std` / `var` | sample standard deviation / variance, as floats | no |
| `list` | all values, in order | **yes** |
| `set` | distinct values, in first-seen order | **yes** |
| `chain` | concatenation of values, each of which must be a sequence | **yes** |

Only `list`, `set`, and `chain` retain individual values. Everything else is an
incremental accumulator with constant memory.

An empty accumulator reads as `0` for `count`; `None` for `first`, `last`, `sum`,
`avg`, `min`, `max`, `std`, `var`; and an empty `list`, `set`, or `chain`
otherwise. `sum` of nothing is `None` rather than `0`, so "no rows" stays
distinguishable from "rows summing to zero" — write `total_amount or 0`
where the distinction does not matter.

A **`None` folds into nothing.** The accumulators that *combine* values --
`sum`, `avg`, `min`, `max`, `std`, `var` and `chain` -- skip one, and a skipped
value counts toward nothing: not `avg`'s divisor, and not the *n* of `std` and
`var`. The ones that *collect* values -- `list`, `set`, `first`, `last` and
`count` -- keep it, because there a null is something the data had rather than
something to add.

So a `nullable` member totals the rows that have a number, a column of nothing
but nulls reads as the empty accumulator above, and one null row behaves the
same way as two of them. That last is the point: an accumulator that carried
the first null and failed on the second would build a report over one record
and refuse the same data one record longer.

`None` is the only value this holds for. A zero, an empty string and an empty
list are values, and the paragraph above exists to keep a total of zero
distinguishable from no total at all.

The guard is not an edge case. A page header and footer are
[measured when the frame begins](layout.md#headerfooter-reservation),
which on the first page is before any record has been folded in, so
a footer that prints a running total reaches an empty accumulator
every time. Both reference templates need it.

`std` and `var` are **sample** statistics, dividing by *n*−1, so they are `None`
for a single value as well as for none at all. A summary line that prints them
needs a guard, or a `printwhen` on the field:

```kdl
field expr="format('std %.2f, var %.2f', total_std, total_var)" \
      printwhen="total_std != None"
```

### `iter` and `reset`

`iter` says when `expr` is evaluated and folded in.
`reset` says when the accumulator is cleared.

| Value | Fires |
|---|---|
| `report` | once, at the start (`iter`) or end (`reset`) of the report |
| `page` | at each page boundary |
| `column` | at each column boundary |
| `group` | at each break of the group named by `itergrp` / `resetgrp` |
| `detail` | once per printed detail section |
| `item` | once per data record, whether or not its detail prints |

A `reset="detail"` or `reset="item"` fires at every one of those, and seeds the
accumulator from `init` each time, so such a variable holds that one section's
or that one record's fold and nothing before it.

`detail` is the default for `iter`, `report` for `reset`.

`detail` and `item` differ for records whose detail is suppressed by `printwhen`:
`iter="detail"` skips them, `iter="item"` counts them.

`init`, if given, is evaluated at each reset and folded in as the first value.
At a reset before the record loop, the start of the report included,
it reads the first record [ahead](layout.md#before-the-first-record).

The start of the report is every variable's first reset, whatever its
scope: each is seeded from `init` before the first band is built, the
first page's header included. That is also the reset of the first page
and the first column, so a `reset="page"` variable starts the first page
from `init`, as it starts every later one, and a `reset="column"` variable
the first column: the first page's total is `init` plus its rows, as every
later page's is. A variable that a group, a `detail`, or an `item` resets
reads its `init` until that scope first comes round, in the report's
`title` and the first page's headers among others, and is reset again
when it does.

### Ordering against section printing

Within one record, the order is:

1. `THIS` and `ITEM_NUMBER` advance to the new record, which for the first
   record they [hold already](layout.md#before-the-first-record).
2. Group expressions are evaluated outermost-first; the first that changed
   determines the break level, and all groups nested inside it also break.
3. For each breaking group, innermost-first: its `summary` prints, using
   the **previous** record's values.
4. Variables reset for the scopes that just ended.
5. For each breaking group, outermost-first: variables iterate for that scope,
   then its `title` prints.
6. `item`-scoped variables reset and iterate; then, if the `detail` section
   prints, `detail`-scoped variables reset and iterate; then the detail prints.

Step 3 precedes step 4, which is what lets a group summary print that group's
own total. Step 6 comes after every title, so a group title reads the `item`
values of the records before it and not its own.

A detail section that turns out not to fit and is deferred to the next frame has
its variable fold rolled back and reapplied after the eject, so a value is never
counted twice. A group `title` that moves to the next frame takes its group's
iteration with it in the same way, and where no title prints, the first band
of the group's run does; see [rollback](layout.md#rollback).

### The report boundary

`iter="report"` fires once, before the `title` band is built, so a report-scoped
value seeded by `init` is available to the title. Its `expr` reads the first
record [ahead](layout.md#before-the-first-record), as the title does.

At the other end the order is: the last record's detail is committed, every
remaining group summary is built innermost-first, the report's `summary` band
is built, and only then do `reset="report"` variables clear. So the `summary` band
reads the final report totals. The reset is nominal — nothing is built after it.

### Inside a subreport

A subreport has its own variables, and its scopes are its own:

- `report` means **one invocation** of the subreport. A `reset="report"`
  variable starts empty for each invocation, which is how a line-item total
  resets per invoice.
- `page` and `column` mean the boundaries of whatever pages the subreport's bands
  land on. For a non-inline subreport those are its own pages; for an
  [inline](layout.md#subreports) one they are the parent's,
  since it shares the parent's pagination.
- `group` and `detail` mean the subreport's own groups and detail band.

The predefined names are the subreport's own too, with two exceptions. `THIS`,
`ITEM_NUMBER`, `DATA_COUNT`, `REPORT_COUNT`, `PAGE_COUNT` and `COLUMN_COUNT`
count the subreport's own records: `DATA_COUNT` is the length of the sequence
this invocation was given, and `PAGE_COUNT` is how many of its rows printed on
the current page. `PAGE_NUMBER` and `COLUMN_NUMBER` are the document's, so a
subreport's page header prints the number the reader sees on the paper -- unless
the subreport node asked for [`ownpageno`](layout.md#pages), which is the whole
point of that property. `BUILD_TIME` is the document's.

A subreport's parameters come from its `arg` nodes, evaluated in the **host's**
context. So an `arg` reads the host's names and the subreport reads its own, and
`arg "heading" value="film.title"` is how a value crosses between them.
Nothing else does: the host's variables and record fields are not in scope
inside the subreport, and the subreport's are not in scope outside it.
There, `VERTICAL_POSITION` and `VERTICAL_SPACE` describe the host band,
as [names and values](layout.md#names-and-values) says.

An expression in a subreport that has to react to where its bands landed --
`VERTICAL_POSITION`, `VERTICAL_SPACE` -- reads the frame it is printing in,
which under `inline` is the host's. `COLUMN_NUMBER` counts the columns
the page has opened, and an inline subreport's own `columns` block breaks
columns of the page like any other: its first column reads what the host's
did, and the count does not go back when its columns come off.

Every deferral a subreport registers resolves when its invocation ends, or
earlier if a page it is printing on ends first. `FINAL` in a subreport therefore
reads the subreport's own scope, never the host's; a deferred value that has to
read the host's final page state belongs on a host band.

## Compilation

Each expression is parsed and compiled once, at template load, into a function
whose parameters are the names it references:

```
# expr="amount * qty + math.floor(rate)"
def _e(amount, qty, rate):
    return amount * qty + math.floor(rate)
```

Per evaluation the engine calls it with just the values that expression needs, so
cost does not scale with the number of columns in the data. Throughput is roughly
0.26 µs per evaluation on one core.

Every one of those values is looked up before the call, so `and`, `or`, and
`if` cannot keep a name from being looked up: a guard for a record field
that may be missing reads the field through `THIS`, as
[before the first record](layout.md#before-the-first-record) shows.

Starlark resolves names at compile time, so every name an expression can reference
must be known before compilation. That is what the
[`records`](template.md#records) declaration provides.
A field not declared there is reachable only as `THIS["name"]`.

### Error reporting

A compile error names the template file, the node path, the property,
and the position within the expression. A runtime error — a missing field,
a type mismatch, `fail()` — additionally names the record index and the section
being built.
