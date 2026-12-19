"""Values a host program gives, as this engine holds them.

A program that builds through the library hands the engine values
of its own in three places.  :func:`sr.api.build_records` takes the
records as Python values, which :mod:`sr.data` coerces by the template's
`records` once they are this engine's.  ``Options.params`` takes
a parameter's value, which :mod:`sr.settle` reads the same way.
And a template load takes modules of the program's own functions
and constants, for expressions to call and read, which
:func:`host_modules` makes into modules of the language.

The step the three share is :func:`host_value`: a value of the host's
own types becomes one of this engine's, and one with no counterpart
here is refused rather than guessed at.

This sits below :mod:`sr.template` and :mod:`sr.data` and imports
neither.  The template load needs it, and :mod:`sr.data` imports
the template's model, so either place would make an import cycle.

"""

from __future__ import annotations

import dataclasses
import decimal
import keyword
import numbers
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from enum import Enum
from functools import partial
from types import ModuleType
from typing import Any
from uuid import UUID

from sr.errors import BadValue, ExpressionError
from sr.expr.builtins import GLOBALS, PREDEFINED
from sr.expr.values import (
    CALLABLE_NAMES,
    Decimal,
    Duration,
    FrozenDict,
    FrozenList,
    Function,
    HostFunction,
    Namespace,
    Record,
    Set,
    Time,
    hashable,
    type_name,
    without_surrogates,
)

__all__ = [
    "fields_of",
    "host_modules",
    "host_result",
    "host_type",
    "host_value",
    "name_of",
    "unread",
]

# What a host's record holds as it was given, by exact type: JSON's numbers
# and booleans, and this engine's own values.  Text is not one, as it may
# hold a surrogate, and a subclass is not one, as ``type`` would name it.
SCALARS = (bool, int, float, Decimal, Time, Duration)

# How deep a host's value may nest, records and lists together:
# deeper than any report's data are nested, and shallow enough
# that whatever reads the value later stays well inside
# Python's limit on recursion.
DEEPEST = 100

# What a program's function may return, or a module hold, besides what
# a record may: values that hold none of the program's.  A record does
# not hold bytes or a function, but a template may pass either to one.
KEPT = (bytes, Function)

# This engine's containers, which a function's result may hold
# as a template made them.  A result keeps each one's type,
# where `host_value` would make a dict a record and refuse a set and
# a module, and keeps the container itself where nothing in it changed.
WALKED = (Record, FrozenList, FrozenDict, Set, Namespace)


def fields_of(row: Any) -> dict[Any, Any] | None:
    """Return a host value's fields by name, or ``None`` if it has none.

    Five shapes have them, tried in this order:

    * a mapping, such as a ``dict`` or SQLAlchemy's ``RowMapping``;
    * a named tuple, by its ``_asdict``, which SQLAlchemy's ``Row`` has;
    * anything with ``keys`` and item access, which is what ``dict``
      itself takes, such as ``sqlite3.Row``;
    * a dataclass instance, by its fields; and
    * any other object, by its attributes.

    The last two read what :func:`attributes` gives: the public
    attributes the object holds, so an ORM entity loads nothing.
    An object that holds no public attribute has no fields,
    and neither has a function, a method, a class, a module,
    or an exception: each is more likely a value the program
    forgot to call or to load than a record with nothing in it.
    A plain tuple has no names and a list has none either,
    so neither is a row.

    Args:
        row: The value.

    Raises:
        BadValue: Reading the fields raised, as the host's own code can:
            a driver's or an ORM's runs here.

    """
    try:
        if isinstance(row, type):
            return None
        if isinstance(row, Mapping):
            return dict(row)
        if callable(getattr(row, "_asdict", None)):
            return dict(row._asdict())
        keys = getattr(row, "keys", None)
        if callable(keys) and hasattr(row, "__getitem__"):
            return {key: row[key] for key in keys()}
        held = attributes(row) if readable(row) else None
        if held is None:
            return None
        if dataclasses.is_dataclass(row):
            names = [one.name for one in dataclasses.fields(row)]
            held = {name: held[name] for name in names if name in held}
        return held or None
    except Exception as raised:
        raise BadValue(
            f"reading its fields raised {host_type(raised)}: {raised}"
        ) from raised


def readable(value: Any) -> bool:
    """Return whether a value's attributes, if it has any, are its fields.

    This engine's own containers keep their contents in slots,
    and are not records either: its list stays a list, and its set
    and its module are refused, as the host's own are.

    Args:
        value: The value.

    """
    if isinstance(value, list | tuple | FrozenList | Set | Namespace):
        return False
    if isinstance(value, type | BaseException | ModuleType):
        return False
    return not callable(value)


def attributes(value: Any) -> dict[str, Any] | None:
    """Return the public attributes an object holds, by name.

    They are read where the object keeps them, its slots and its
    ``__dict__``, rather than looked up by name, so no property runs
    and an ORM entity loads nothing: a relationship that is not loaded
    is left out, and so is every column of an entity a commit expired.
    A name that starts with an underscore is where an object keeps
    its bookkeeping, such as SQLAlchemy's ``_sa_instance_state``.

    Args:
        value: The object.

    Returns:
        The attributes, or ``None`` for a value with nowhere to keep
        a public one, such as ``bytes`` or a ``Fraction``.

    """
    found: dict[str, Any] = {}
    kept = False
    for kind in reversed(type(value).__mro__):
        slots = vars(kind).get("__slots__") or ()
        for name in (slots,) if isinstance(slots, str) else slots:
            if name.startswith("_"):
                continue
            kept = True
            try:
                found[name] = object.__getattribute__(value, name)
            except AttributeError:
                continue  # A slot that holds nothing.
    try:
        held = object.__getattribute__(value, "__dict__")
    except AttributeError:
        return found if kept else None
    found.update(
        (name, item) for name, item in held.items() if not name.startswith("_")
    )
    return found


def unread(value: Any) -> str:
    """Return why a value has no fields, as a clause to end a refusal with.

    The clause is empty where the type says enough.

    Args:
        value: The value.

    """
    if isinstance(value, tuple):
        return ", whose fields have no names"
    if readable(value) and attributes(value) == {}:
        return ", which holds no public attributes"
    return ""


def host_value(
    value: Any, within: frozenset[int] = frozenset(), *, returned: bool = False
) -> Any:
    """Return a value a host program gave as this engine holds it.

    JSON's scalars are this engine's already, and so are its decimal,
    time, and duration.  Six of the host's own types become one of those:

    * a ``decimal.Decimal``, an exact decimal, where it is finite;
    * a ``datetime``, a time.  One with no zone is read in UTC, as text
      with no offset is, so that the machine's zone decides nothing.
      One whose instant in UTC is outside the years 1 to 9999 is refused,
      as it is in JSON;
    * a ``date``, the start of that day in UTC, which is the time
      a `date` member reads ``"2005-05-24"`` as;
    * a ``timedelta``, a duration;
    * a ``UUID``, its text, which is its one spelling; and
    * an ``Enum`` member, its value, converted in turn.

    A subclass of ``str``, ``int``, or ``float`` becomes the type itself,
    and so does an integer or a binary float of another type, such as
    numpy's ``int64`` and ``float32``: ``type`` then names what a JSON
    value of that kind would have been.  A ``Fraction`` is refused,
    since no float holds one exactly.

    A value with fields (:func:`fields_of`) becomes a record,
    and a list or a tuple becomes a list, their contents converted
    in turn: an object a row refers to is then a record, and a list
    of them is what a subreport runs over.  They nest :data:`DEEPEST`
    deep at most.  Anything else is refused rather than guessed at:
    bytes, a time of day, a set.

    Args:
        value: What the host gave.
        within: The containers the value sits in, by identity,
            so that one that contains itself is refused
            rather than followed for ever.
        returned: Whether the value is what a program's function
            returned, or a module's constant, which may also
            be one of this engine's own: see :func:`host_result`.

    Raises:
        BadValue: The value has no counterpart here, a name in it
            is not a string, it contains itself or nests too deep,
            or reading its fields raised.

    """
    if returned and (isinstance(value, KEPT) or engine_callable(value)):
        return value
    if isinstance(value, Enum):
        return host_value(value.value, within, returned=returned)
    if value is None or type(value) in SCALARS:
        return value
    if isinstance(value, str):
        return without_surrogates(str.__str__(value))
    if isinstance(value, numbers.Integral):
        return int(value)
    # Every float is real and none rational; a `Fraction` is both.
    real = isinstance(value, numbers.Real)
    if real and not isinstance(value, numbers.Rational):
        return float(value)
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            raise BadValue(f"not a finite decimal: {value}")
        return Decimal(value)
    if isinstance(value, datetime):
        zoned = value if value.utcoffset() is not None else value.replace(tzinfo=UTC)
        try:
            return Time.from_datetime(zoned)
        except OverflowError:
            raise BadValue(
                f"out of range: {value.isoformat()}"
                " is outside the years 1 to 9999 in UTC"
            ) from None
    if isinstance(value, date):
        midnight = datetime(value.year, value.month, value.day, tzinfo=UTC)
        return Time.from_datetime(midnight)
    if isinstance(value, timedelta):
        return Duration(value // timedelta(microseconds=1) * 1000)
    if isinstance(value, UUID):
        return str(value)
    if id(value) in within:
        raise BadValue(f"{host_type(value)} contains itself")
    if len(within) >= DEEPEST:
        raise BadValue(f"nested more than {DEEPEST} deep")
    inside = within | {id(value)}
    if returned and isinstance(value, WALKED):
        return walked(value, inside)
    fields = fields_of(value)
    if fields is not None:
        return Record(named(fields, inside, returned=returned))
    if isinstance(value, list | tuple | FrozenList):
        return FrozenList(host_value(item, inside, returned=returned) for item in value)
    got = host_type(value) + unread(value)
    raise BadValue(f"want a value a record can hold, got {got}")


def named(
    fields: Mapping[Any, Any], within: frozenset[int], *, returned: bool = False
) -> dict[str, Any]:
    """Return the fields of a value a row holds as a record's, converted.

    A refusal names no field here: :func:`record_given` names the row's
    member that holds the value, which is the name a diagnostic needs.

    Args:
        fields: The fields, by name.
        within: The containers they sit in, by identity.
        returned: Whether they are in a function's result,
            as :func:`host_value` takes it.

    Raises:
        BadValue: A name is not a string, or a value is refused,
            as :func:`host_value` refuses it.

    """
    found: dict[str, Any] = {}
    for key, value in fields.items():
        found[name_of(key)] = host_value(value, within, returned=returned)
    return found


def engine_callable(value: Any) -> bool:
    """Return whether a value is a builtin or a method a template can reach.

    The language's own callables are Python functions, listed in
    :data:`~sr.expr.values.CALLABLE_NAMES`, and a method is one of them
    with its receiver bound by a :class:`~functools.partial`.

    Args:
        value: The value.

    """
    if isinstance(value, partial):
        value = value.func
    if not callable(value):
        return False
    try:
        return value in CALLABLE_NAMES
    except TypeError:
        # A callable object that defines equality and not a hash.
        return False


def walked(
    value: Record | FrozenList | FrozenDict | Set | Namespace,
    within: frozenset[int],
) -> Record | FrozenList | FrozenDict | Set | Namespace:
    """Return one of this engine's containers with what it holds converted.

    It is the container itself where nothing in it changed, which is
    what one a template passed holds, at every depth.  A module the
    function hands back is then still the module, and equal to it,
    since a module is equal only to itself.  A set's elements and
    a dict's keys are converted by :func:`hashed`, which keeps
    them hashable.

    Args:
        value: The container, from a function's result.
        within: The containers it sits in, itself included.

    Raises:
        BadValue: Something in it is refused, as :func:`host_value`
            refuses a function's result.

    """
    if isinstance(value, Record):
        names = [name_of(name) for name in value.fields]
        fields = converted(value.fields.values(), within)
        if unchanged(names, value.fields) and unchanged(fields, value.fields.values()):
            return value
        return Record(dict(zip(names, fields, strict=True)))
    if isinstance(value, FrozenList):
        items = converted(value, within)
        return value if unchanged(items, value) else FrozenList(items)
    if isinstance(value, FrozenDict):
        keys = [hashed(key, within) for key in value.keys()]
        items = converted(value.values(), within)
        if unchanged(keys, value.keys()) and unchanged(items, value.values()):
            return value
        return FrozenDict(zip(keys, items, strict=True))
    if isinstance(value, Set):
        items = [hashed(item, within) for item in value]
        return value if unchanged(items, value) else Set(items, frozen=value.frozen)
    members = converted(value.members.values(), within)
    if unchanged(members, value.members.values()):
        return value
    return Namespace(value.name, dict(zip(value.members, members, strict=True)))


def hashed(value: Any, within: frozenset[int]) -> Any:
    """Return a set's element or a dict's key from a function's result.

    It is converted as anything else in the result is, except that
    a tuple stays a tuple, with its elements converted the same way.
    A tuple elsewhere becomes a list, as it does in a record,
    and a list is neither an element nor a key.

    Args:
        value: The element or the key.
        within: The containers it sits in.

    Raises:
        BadValue: It is refused, or what it becomes is not hashable.

    """
    if isinstance(value, tuple):
        if len(within) >= DEEPEST:
            raise BadValue(f"nested more than {DEEPEST} deep")
        inside = within | {id(value)}
        items = [hashed(item, inside) for item in value]
        return value if unchanged(items, value) else tuple(items)
    found = host_value(value, within, returned=True)
    try:
        return hashable(found)
    except ExpressionError:
        kind = type_name(found)
        raise BadValue(
            f"a set's element or a dict's key became {kind}, which is not hashable"
        ) from None


def converted(values: Iterable[Any], within: frozenset[int]) -> list[Any]:
    """Return what a container of a function's result holds, converted.

    Args:
        values: The contents, in order.
        within: The containers they sit in.

    Raises:
        BadValue: One of them is refused.

    """
    return [host_value(value, within, returned=True) for value in values]


def unchanged(after: Iterable[Any], before: Iterable[Any]) -> bool:
    """Return whether converting a container's contents changed none of them.

    Args:
        after: The contents as converted, in order.
        before: The contents as they were, in the same order.

    """
    return all(one is other for one, other in zip(after, before, strict=True))


def name_of(key: Any) -> str:
    """Return the name a host gave a field, as a record's name.

    Args:
        key: The name, as the host gave it.

    Raises:
        BadValue: The name is not a string.

    """
    if not isinstance(key, str):
        kind = host_type(key)
        raise BadValue(f"a name is {kind}, and a record's names are strings")
    return without_surrogates(str.__str__(key))


def host_type(value: Any) -> str:
    """Return the name of a host value's type, as Python spells it.

    A builtin type is named by itself and any other with its module,
    since ``time`` alone could be either of two.

    Args:
        value: The value.

    """
    kind = type(value)
    if kind.__module__ == "builtins":
        return kind.__qualname__
    return f"{kind.__module__}.{kind.__qualname__}"


def host_modules(given: Mapping[str, Mapping[str, Any]]) -> dict[str, Namespace]:
    """Return a program's modules as modules of the language.

    doc/template.md#modules-from-the-library is what this implements.
    Each function becomes a :class:`~sr.expr.values.HostFunction`,
    which converts what it returns by :func:`host_result`.
    Each constant is converted by the same rule, here,
    so a load converts it once and every build of the template
    reads what it became.

    Args:
        given: The modules, by name: each a mapping
            of its members' names to its members.

    Raises:
        ValueError: A module's or a member's name breaks a rule.
        TypeError: A name is not a string, a module is not a mapping,
            or a constant has no counterpart here.

    """
    found: dict[str, Namespace] = {}
    for module, members in given.items():
        checked_module_name(module)
        if not isinstance(members, Mapping):
            raise TypeError(
                f"module {module!r} is {host_type(members)},"
                " and a module is a mapping of its members by name"
            )
        found[module] = Namespace(
            module,
            {
                member: host_member(module, member, value)
                for member, value in members.items()
            },
        )
    return found


def checked_module_name(name: Any) -> None:
    """Refuse a name a module may not have.

    A module is a global of every expression the load compiles,
    so its name may not be one the engine gives them already.
    The compiler keeps names beginning with ``_sr_`` for its own helpers,
    and refusing every leading underscore says that shortly.

    Args:
        name: The name the program gave the module.

    Raises:
        TypeError: The name is not a string.
        ValueError: The name is not an identifier, is a keyword,
            begins with an underscore, or is an engine name.

    """
    if not isinstance(name, str):
        raise TypeError(f"a module's name is {host_type(name)}, not a string")
    if not name.isidentifier() or keyword.iskeyword(name):
        raise ValueError(
            f"module {name!r}: a module's name is an identifier and not a keyword"
        )
    if name.startswith("_"):
        raise ValueError(f"module {name!r}: a module's name may not begin with '_'")
    if name in GLOBALS or name in PREDEFINED:
        raise ValueError(f"module {name!r}: every expression has that name already")


def host_member(module: str, member: Any, value: Any) -> Any:
    """Return one member of a program's module as the language holds it.

    Args:
        module: The module's name, for a refusal.
        member: The member's name.
        value: The member: a function, or a constant.

    Raises:
        TypeError: The name is not a string, or the constant
            has no counterpart here.
        ValueError: The name is not an identifier, or is a keyword.

    """
    if not isinstance(member, str):
        raise TypeError(
            f"module {module!r}: a member's name is {host_type(member)}, not a string"
        )
    if not member.isidentifier() or keyword.iskeyword(member):
        raise ValueError(
            f"module {module!r}: member {member!r}: a member's name"
            " is an identifier and not a keyword"
        )
    if callable(value) and not isinstance(value, KEPT):
        return HostFunction(module, member, value, host_result)
    try:
        return host_result(value)
    except BadValue as refusal:
        raise TypeError(f"module {module!r}: member {member!r}: {refusal}") from None


def host_result(value: Any) -> Any:
    """Return a function's result or a constant as the language holds it.

    It is converted by :func:`host_value`, as a record's value
    from :func:`sr.api.build_records` is, and at every depth,
    so that none of the program's objects enters an expression
    inside one of this engine's containers either.  Three things
    a record could not hold may be in it, since a template may
    pass them to the function: bytes, a function, and a module.
    A dict and a set of the engine's stay a dict and a set,
    where :func:`host_value` would make the first a record
    and refuse the second.

    Args:
        value: What the function returned, or a module's constant.

    Raises:
        BadValue: The value has no counterpart here.

    """
    return host_value(value, returned=True)
