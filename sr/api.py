"""The library surface: a template and records in, a printout out.

doc/cli.md opens by saying that the command line decides nothing --
every flag maps to a library option, every diagnostic comes from the
engine.  This is the other side of that sentence.  :func:`build`
takes the options the flags map to, and the command line's own work
is parsing arguments and choosing a stream.

The steps are the ones doc/cli.md#sr-build lists, in the order a
diagnostic reads best: load the template, settle the parameters,
resolve the fonts, read the records, lay them out.  A parameter with
no value is an error here and not at `validate`, which is the one
place the two commands differ about the same template: a check asks
whether the document is well formed, and a build needs the values.

The records come one of two ways, and the steps are the same for both.
:func:`build` reads them as JSON, as the command line does, and
:func:`build_records` takes them from the caller as Python values,
such as the rows a database query fetched.

Parameter values come as text, as the command line gives them,
or as the program's own values, which are read by the declared type
as a record member's are.  A program that holds a ``date`` then
passes it as it is, and needs no layout to write it in.

The template comes one of two ways too.  A path is loaded again
by every build that is given it.  What :func:`sr.template.load`
returned is built as it is, so a caller that builds one template
many times, or reads its parameters before the first build,
loads it once, and every build reads the same version of it
and of the templates its subreports name.  The fonts, images,
and `data` files it names are still read by each build.
The build takes the whole load rather than only its report,
because a warning the load raised with a kind belongs in
the printout header, and a report alone has lost it.
How a load judges names is settled when it loads,
so ``strict_names`` and ``accepted`` beside a loaded template
would go nowhere, and they are refused rather than ignored.

A program's own functions reach expressions through the load too:
``sr.template.Options.modules`` gives it modules of them, which it
compiles into every expression, per doc/template.md#modules-from-the-library.
A path given here is loaded without modules, so a program that has
some loads the template first and builds what the load returned.

A build that looks a `typeface` up on the host enumerates the machine's
fonts the first time, and later builds in the process reuse that table
while the font files are unchanged.  :func:`forget_host_catalog` is
re-exported here for the changes that check cannot see, which
doc/template.md#host-enumeration lists.

The faces a build opens are kept too, whichever step of the chain
found them, so a template built many times opens its fonts once.
A build still reads each font file, and takes a kept face only
for the bytes it was built from, which leaves no change to a font
unseen.  :func:`forget_opened_faces` releases the memory they hold.

That check is still a walk of the font directories on every build.
A program that knows its fonts' files registers them instead,
with :func:`register_typeface`, and a build then finds a registered
typeface without looking at the host at all.  :func:`forget_typefaces`
drops the registrations.  doc/template.md#registered-typefaces
says how a registered family is looked up.

"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from sr.data import read_records, records_given
from sr.errors import BuildError, BuildWarning, Diagnostic
from sr.expr import Record, Time
from sr.expr.builtins import parse_time
from sr.fonts.hostenum import forget_host_catalog
from sr.fonts.kept import forget_opened_faces
from sr.fonts.registry import forget_typefaces, register_typeface
from sr.layout.loop import Build, Builder
from sr.printout.model import Printout
from sr.settle import blob_bytes, parameter_values, resolve_fonts
from sr.template import load as load_template
from sr.template.load import Loaded
from sr.template.load import Options as LoadOptions
from sr.template.model import Records, Report

__all__ = [
    "Options",
    "Result",
    "build",
    "build_records",
    "build_time_of",
    "forget_host_catalog",
    "forget_opened_faces",
    "forget_typefaces",
    "register_typeface",
]


@dataclass(frozen=True)
class Options:
    """What a build takes besides the template and the data.

    Attributes:
        params: Parameter values, by name.  Text is parsed per
            the declared type, as a ``--param`` value is; any other
            value is read by that type as a record member's value is,
            per doc/template.md#parameter-values-from-the-library.
        build_time: What fixes ``BUILD_TIME``, as RFC 3339.
        strict_fonts: Resolve only fonts the template names by path.
        strict_names: Refuse an unknown node or property,
            in a template the build loads; refused beside
            a loaded one, which its own load judged.
        accepted: Names to take without a warning,
            in a template the build loads; refused beside
            a loaded one, as ``strict_names`` is.
        allow_overflow: Record an oversized band as a warning.
        verbose: Collect the host font diagnostics, which are
            about the machine rather than the document and are
            asked for rather than produced.

    """

    params: Mapping[str, Any] = field(default_factory=dict)
    build_time: str | None = None
    strict_fonts: bool = False
    strict_names: bool = False
    accepted: frozenset[str] = frozenset()
    allow_overflow: bool = False
    verbose: bool = False


@dataclass(frozen=True)
class Result:
    """What a build produced.

    Attributes:
        printout: The document.
        warnings: What the run had to say about the document,
            which is what the header carries.
        notes: What it had to say about the template,
            which the header does not carry: a diagnostic with
            no [kind](doc/printout.md#header-line) is about
            the document that was written rather than about
            the one that was read, and belongs on standard error.
        diagnostics: What enumerating the host's fonts had to say,
            under ``verbose`` and only where the build looked a typeface
            up on the host at all.  The table is kept between builds,
            so these are the lines of the enumeration that built it,
            which may have been an earlier build's, followed by any face
            this build looked up and could not open.

    """

    printout: Printout
    warnings: tuple[BuildWarning, ...] = ()
    notes: tuple[Diagnostic, ...] = ()
    diagnostics: tuple[str, ...] = ()


def build(
    template: Path | str | Loaded,
    data: Path | str | TextIO | None = None,
    options: Options | None = None,
) -> Result:
    """Apply a template to data and return the printout.

    Args:
        template: The template file, or what :func:`sr.template.load`
            returned for it, which is built as it was loaded.
        data: The records, as a path or an open stream;
            ``None`` for a template that runs over no records at all.
        options: What the run asks for; the defaults otherwise.

    Raises:
        TypeError: The template is a report rather than its load.
        ValueError: The template is loaded, and ``options`` sets
            ``strict_names`` or ``accepted``, which only a load reads.
        TemplateError: The template did not load or did not validate.
        ParameterError: A value in ``Options.params`` will not read
            as its declared type, or names a parameter the template
            does not declare.
        BuildError: A font did not resolve, a parameter has no value,
            a record will not coerce, or a band will not fit.

    """

    def read(declared: Records | None) -> tuple[Record, ...]:
        return read_records(data, declared) if data is not None else ()

    return applied(template, read, options)


def build_records(
    template: Path | str | Loaded,
    records: Iterable[Any],
    options: Options | None = None,
) -> Result:
    """Apply a template to records the caller holds and return the printout.

    Each record is a mapping, or an object whose fields have names:
    a named tuple, a dataclass, an object with attributes, or a row
    a database driver fetched, such as SQLAlchemy's ``Row``.
    doc/template.md#records-from-the-library says which of the host's
    types each value may have and what it becomes.

    Args:
        template: The template file, or what :func:`sr.template.load`
            returned for it, which is built as it was loaded.
        records: The records, in order: a list, a query's result,
            or any other iterable, which is read once.
        options: What the run asks for; the defaults otherwise.

    Raises:
        TypeError: The template is a report rather than its load.
        ValueError: The template is loaded, and ``options`` sets
            ``strict_names`` or ``accepted``, which only a load reads.
        TemplateError: The template did not load or did not validate.
        ParameterError: A value in ``Options.params`` will not read
            as its declared type, or names a parameter the template
            does not declare.
        BuildError: A font did not resolve, a parameter has no value,
            a record is not one or will not coerce, or a band will not fit.

    """

    def read(declared: Records | None) -> tuple[Record, ...]:
        return records_given(records, declared)

    return applied(template, read, options)


def applied(
    template: Path | str | Loaded,
    read: Callable[[Records | None], tuple[Record, ...]],
    options: Options | None,
) -> Result:
    """Apply a template to the records ``read`` returns.

    The records are read after the fonts resolve, which is the order
    doc/cli.md#sr-build gives, and by the template's `records` node.

    Args:
        template: The template file, or the load of it.
        read: What returns the records, given the `records` node.
        options: What the run asks for; the defaults otherwise.

    Raises:
        TypeError: The template is a report rather than its load.
        ValueError: The template is loaded, and ``options`` sets
            ``strict_names`` or ``accepted``, which only a load reads.
        TemplateError: The template did not load or did not validate.
        ParameterError: A value in ``Options.params`` will not read
            as its declared type, or names a parameter the template
            does not declare.
        BuildError: A font did not resolve, a parameter has no value,
            a record will not coerce, or a band will not fit.

    """
    asked = options or Options()
    loaded = loaded_from(template, asked)
    report = loaded.require()
    built = build_time_of(asked.build_time)
    parameters = parameter_values(report, asked.params, built)
    blobs = blob_bytes(report, parameters)
    (fonts, resolver) = resolve_fonts(report, blobs, strict=asked.strict_fonts)
    records = read(report.records)
    # A font's own warnings stay on its resolution: the builder carries
    # them only for the fonts the document turns out to use.
    warnings = tuple(carried(one) for one in loaded.warnings if one.kind is not None)
    builder = Builder(
        Build(
            report=report,
            records=tuple(records),
            parameters=parameters,
            fonts=fonts,
            blobs=blobs,
            built=built,
            strict_fonts=asked.strict_fonts,
            allow_overflow=asked.allow_overflow,
            warnings=warnings,
            resolver=resolver,
        )
    )
    printout = builder.run()
    notes = tuple(one for one in loaded.warnings if one.kind is None)
    # Read after the build, since a subreport resolves its fonts when it runs.
    diagnostics = resolver.diagnostics if asked.verbose else ()
    return Result(printout, printout.warnings, notes, diagnostics)


def loaded_from(template: Path | str | Loaded, asked: Options) -> Loaded:
    """Return the load a build works from, loading a path.

    A loaded template has had its names judged by its own load,
    so ``strict_names`` or ``accepted`` beside it would go nowhere,
    and it would build as leniently as it was loaded.  They are refused,
    as a value for a parameter the template does not declare is.

    Args:
        template: The template file, or the load of it.
        asked: What the run asks for.

    Raises:
        TypeError: The template is a report rather than its load.
        ValueError: The template is loaded, and ``asked`` sets
            ``strict_names`` or ``accepted``.

    """
    if isinstance(template, Report):
        raise TypeError(
            "a Report has lost the warnings its load raised: "
            "pass what sr.template.load returned instead"
        )
    if not isinstance(template, Loaded):
        return load_template(
            Path(template),
            LoadOptions(accepted=asked.accepted, strict=asked.strict_names),
        )
    if asked.strict_names:
        raise ValueError(
            "Options.strict_names does not reach a loaded template: "
            "give sr.template.load sr.template.Options(strict=True)"
        )
    if asked.accepted:
        raise ValueError(
            "Options.accepted does not reach a loaded template: "
            "give sr.template.load sr.template.Options(accepted=...)"
        )
    return template


def build_time_of(given: str | None) -> Time:
    """Return the run's ``BUILD_TIME``, in UTC.

    The zone is not the caller's to choose.  A `--build-time`
    carrying an offset names an instant, and the instant is
    what the run has; reading it anywhere else is what
    ``.in_location`` is for.  The header's `built` field
    is that instant written RFC 3339, so two machines in
    different zones building one template with one
    `--build-time` write one byte sequence.

    Args:
        given: What ``--build-time`` supplied, or ``None`` for now.

    Raises:
        BuildError: The value is not an RFC 3339 timestamp.

    """
    if given is None:
        return Time(time.time_ns())
    try:
        return Time(parse_time(given).nanos)
    except BuildError:
        raise
    except Exception as refused:
        raise BuildError(f"--build-time: not an RFC 3339 time: {given!r}") from refused


def carried(diagnostic: Diagnostic) -> BuildWarning:
    """Return a load warning as the printout header carries it.

    Only a diagnostic that carries one of the four
    [kinds](doc/printout.md#header-line) belongs in the header.
    The rest are about the template rather than about the document --
    a band that collapses to nothing is the example -- and they are
    said on standard error, where the person editing the template is.

    A warning raised while the template was read has no record index,
    because no data had been read when it was found.

    Args:
        diagnostic: What the load had to say.

    """
    where = diagnostic.location
    assert diagnostic.kind is not None
    return BuildWarning(
        diagnostic.kind,
        diagnostic.message,
        node=str(where.path) if where.path else None,
        prop=where.prop,
    )
