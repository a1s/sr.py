"""Printouts joined into one document, page after page.

doc/printout.md#joining-printouts is the contract.  A program that
prints one document from several templates builds a printout from
each and joins them.  The join is here rather than in that program
because what it has to get right is every field that names an entry
of a header table, and only the engine knows them all:

================  ===================================================
font names        a text mark's ``font``, and a `glyph` warning's font
data names        an image mark's ``data``, and a font's ``data``
outline names     an outline entry's ``name``, and an outline xref's
                  ``target``, inside another xref as well
================  ===================================================

The first printout keeps every name it has.  A later one keeps each
name the joined document does not hold for something else, and the
rest are renamed, with every field that named them.  A suffixed name
steps around the later printout's own names as well as the joined
document's, so a name that collides with nothing is never renamed.
That is where this differs from a subreport's fonts, which
sr.layout.fonttable publishes as they are first used, with
nothing known yet about the names to come.

"""

from __future__ import annotations

from collections.abc import Container, Iterable, Iterator
from dataclasses import dataclass, replace

from sr.errors import BuildWarning
from sr.expr.values import quote
from sr.printout.model import (
    Image,
    Mark,
    Outline,
    Page,
    Paper,
    Printout,
    Text,
    Xref,
)

__all__ = ["join"]


def join(printouts: Iterable[Printout]) -> Printout:
    """Return printouts joined into one document, in the order given.

    The pages follow one another and are numbered anew from 1.
    The header is the first printout's, but for what it counts or
    collects: the warnings follow one another, but for a `glyph`
    warning the document holds already, the group counts are
    added up by group name, and fonts are strict only where
    every printout's are.  The printouts given are not changed.

    Args:
        printouts: The printouts, first to last.

    Raises:
        ValueError: There are none.

    """
    parts = iter(printouts)
    first = next(parts, None)
    if first is None:
        raise ValueError("there are no printouts to join")
    joined = Joined(first)
    for part in parts:
        joined.add(part)
    return joined.printout()


@dataclass(frozen=True)
class Renames:
    """The names a printout's entries have in the joined document.

    Each table holds only the names that changed.

    Attributes:
        fonts: Font entries' new names, by their old ones.
        data: Data entries' new names, by their old ones.
        outlines: Outline entries' new names, by their old ones.

    """

    fonts: dict[str, str]
    data: dict[str, str]
    outlines: dict[str, str]

    def __bool__(self) -> bool:
        """Return whether any name changed."""
        return bool(self.fonts or self.data or self.outlines)

    def mark(self, mark: Mark) -> Mark:
        """Return a mark naming the entries by their new names.

        Args:
            mark: The mark, as its own printout holds it.

        """
        if isinstance(mark, Text):
            if mark.font not in self.fonts:
                return mark
            return replace(mark, font=self.fonts[mark.font])
        if isinstance(mark, Image):
            if mark.data is None or mark.data not in self.data:
                return mark
            return replace(mark, data=self.data[mark.data])
        if isinstance(mark, Outline):
            if mark.name is None or mark.name not in self.outlines:
                return mark
            return replace(mark, name=self.outlines[mark.name])
        if isinstance(mark, Xref):
            target = mark.target
            if mark.link == "outline":
                target = self.outlines.get(target, target)
            marks = tuple(self.mark(one) for one in mark.marks)
            if target == mark.target and all(
                new is old for new, old in zip(marks, mark.marks, strict=True)
            ):
                return mark
            return replace(mark, target=target, marks=marks)
        return mark

    def warning(self, warning: BuildWarning) -> BuildWarning:
        """Return a warning naming its font by the font's new name.

        Only a `glyph` warning names a font of the table,
        doc/printout.md#fonts says, and it names it by the name
        the font was published under.  A `font` warning names
        the template's `font` node, which no join renames.

        Args:
            warning: The warning, as its own printout holds it.

        """
        if warning.kind != "glyph":
            return warning
        for old, new in self.fonts.items():
            said = glyph_opening(old)
            if warning.message.startswith(said):
                rest = warning.message[len(said) :]
                return replace(warning, message=glyph_opening(new) + rest)
        return warning


class Joined:
    """The joined document, as far as it has been put together.

    Attributes:
        first: The first printout, whose header the document keeps.
        fonts: The font entries, by name, in the order they came.
        data: The data entries, by name, in the order they came.
        holders: The name of the entry holding each content.
        outlines: Every name an outline entry carries.
        pages: The pages, numbered anew.
        warnings: Every printout's warnings, in order,
            each `glyph` warning once.
        glyphs: The message of every `glyph` warning held.
        group_runs: Per group name, how many times it opened.
        group_keys: Per group name, how many distinct keys it saw.
        strict_fonts: Whether every printout was built with strict fonts.

    """

    def __init__(self, first: Printout) -> None:
        """Start the document with its first printout, names and all.

        Args:
            first: The first printout.

        """
        self.first = first
        self.fonts = {one.name: one for one in first.fonts}
        self.data = dict(first.data)
        self.holders: dict[tuple[bool, bytes | str], str] = {}
        for name in sorted(self.data):
            self.holders.setdefault(keyed(self.data[name]), name)
        self.outlines: set[str] = set()
        for page in first.pages:
            self.outlines.update(outline_names(page.marks))
        self.pages: list[Page] = []
        self.warnings: list[BuildWarning] = []
        self.glyphs: set[str] = set()
        self.group_runs: dict[str, int] = {}
        self.group_keys: dict[str, int] = {}
        self.strict_fonts = True
        self.append(first, Renames({}, {}, {}))

    def add(self, part: Printout) -> None:
        """Join a later printout on, renaming what collides.

        Data entries come first, since a font can name one.

        Args:
            part: The printout.

        """
        data = self.data_names(part)
        fonts = self.font_names(part, data)
        renames = Renames(fonts, data, self.outline_names(part))
        self.append(part, renames)

    def data_names(self, part: Printout) -> dict[str, str]:
        """Enter a printout's data entries, and return those renamed.

        Blobs are shared on their content, doc/printout.md#data says,
        and so they are across printouts: an entry whose content
        the document holds is that entry, under its own name
        where the document holds it there.

        Args:
            part: The printout.

        """
        renamed: dict[str, str] = {}
        own = set(part.data)
        for base in sorted(part.data):
            content = part.data[base]
            key = keyed(content)
            if base in self.data and keyed(self.data[base]) == key:
                continue
            name = self.holders.get(key)
            if name is None:
                name = base
                if base in self.data:
                    name = suffixed(base, self.data, own)
                self.data[name] = content
                self.holders[key] = name
            if name != base:
                renamed[base] = name
        return renamed

    def font_names(
        self,
        part: Printout,
        data: dict[str, str],
    ) -> dict[str, str]:
        """Enter a printout's font entries, and return those renamed.

        A font is never merged into an entry of another name,
        doc/printout.md#fonts says, however alike they resolve.
        Two of one name that write the same entry, every field equal,
        are one entry, and a suffixed name may be one the document
        holds already for the same entry.  That entry can be one
        the printout has itself under that name, and then two
        of its fonts are one entry, as two in a subreport can be.

        Args:
            part: The printout.
            data: Its data entries' new names, by their old ones.

        """
        renamed: dict[str, str] = {}
        own = {one.name for one in part.fonts}
        for entry in sorted(part.fonts, key=lambda one: one.name):
            if entry.data is not None and entry.data in data:
                entry = replace(entry, data=data[entry.data])
            base = entry.name
            name = base
            suffix = 2
            while True:
                held = self.fonts.get(name)
                if held is None:
                    if name == base or name not in own:
                        break
                elif replace(held, name=base) == entry:
                    break
                name = f"{base}-{suffix}"
                suffix += 1
            self.fonts.setdefault(name, replace(entry, name=name))
            if name != base:
                renamed[base] = name
        return renamed

    def outline_names(self, part: Printout) -> dict[str, str]:
        """Note a printout's outline names, and return those renamed.

        An outline name is never shared: an xref goes to the first
        entry of its name in the document, and each printout's xrefs
        go to its own entries.

        Args:
            part: The printout.

        """
        own: set[str] = set()
        for page in part.pages:
            own.update(outline_names(page.marks))
        renamed: dict[str, str] = {}
        for base in sorted(own):
            if base in self.outlines:
                name = suffixed(base, self.outlines, own)
                self.outlines.add(name)
                renamed[base] = name
        self.outlines.update(own - set(renamed))
        return renamed

    def append(self, part: Printout, renames: Renames) -> None:
        """Put a printout's pages after the document's, with its counts.

        Args:
            part: The printout, its entries already in the tables.
            renames: What its names became.

        """
        for page in part.pages:
            marks = page.marks
            if renames:
                marks = tuple(renames.mark(one) for one in marks)
            paper = part.paper if page.paper is None else page.paper
            number = len(self.pages) + 1
            self.pages.append(Page(number, marks, self.own_paper(paper)))
        for warning in part.warnings:
            self.warn(renames.warning(warning))
        added(self.group_runs, part.group_runs)
        added(self.group_keys, part.group_keys)
        self.strict_fonts = self.strict_fonts and part.strict_fonts

    def warn(self, warning: BuildWarning) -> None:
        """Add a warning, unless it is a `glyph` warning held already.

        A `glyph` warning is raised once per font and character,
        doc/printout.md#header-line says.  Two printouts that share
        a font and both lack a character would raise it twice, so the
        first printout's warning stands, with the record it carries.
        Its message says the font and the character, and nothing else.

        Args:
            warning: The warning, naming its font by the new name.

        """
        if warning.kind == "glyph":
            if warning.message in self.glyphs:
                return
            self.glyphs.add(warning.message)
        self.warnings.append(warning)

    def own_paper(self, paper: Paper) -> Paper | None:
        """Return a page's geometry where it is not the document's own.

        Args:
            paper: The geometry the page runs at.

        """
        return None if paper == self.first.paper else paper

    def printout(self) -> Printout:
        """Return the joined document."""
        first = self.first
        return Printout(
            report=first.report,
            built=first.built,
            engine=first.engine,
            strict_fonts=self.strict_fonts,
            paper=first.paper,
            fonts=tuple(self.fonts.values()),
            data=dict(self.data),
            pages=tuple(self.pages),
            warnings=tuple(self.warnings),
            group_runs=dict(self.group_runs),
            group_keys=dict(self.group_keys),
        )


def keyed(content: bytes | str) -> tuple[bool, bytes | str]:
    """Return a data entry's content as a key that tells bytes from text.

    An entry with an encoding holds bytes, and one without holds
    text, and the two are different entries whatever they spell.
    The flag goes first, so that text is never compared with bytes.

    Args:
        content: The entry's content.

    """
    return isinstance(content, bytes), content


def suffixed(base: str, *tables: Container[str]) -> str:
    """Return the first of ``-2``, ``-3`` and so on after a name that is free.

    Args:
        base: The name, which is taken.
        *tables: The names that are taken.

    """
    suffix = 2
    name = f"{base}-{suffix}"
    while any(name in one for one in tables):
        suffix += 1
        name = f"{base}-{suffix}"
    return name


def outline_names(marks: Iterable[Mark]) -> Iterator[str]:
    """Return the names outline entries carry, inside xrefs as well.

    Args:
        marks: The marks.

    """
    for mark in marks:
        if isinstance(mark, Outline):
            if mark.name is not None:
                yield mark.name
        elif isinstance(mark, Xref):
            yield from outline_names(mark.marks)


def glyph_opening(font: str) -> str:
    """Return how a `glyph` warning about a font begins.

    It is the opening of what sr.fonts.text.missing_glyph says,
    which is written once there and so is the same in every printout.
    It is not imported from there, because opening font files is
    nothing this package does.

    Args:
        font: The font's name.

    """
    return f"the font {quote(font)} has no glyph for "


def added(total: dict[str, int], counts: dict[str, int]) -> None:
    """Add counts by name into a total.

    Args:
        total: The total so far, which is changed.
        counts: The counts to add.

    """
    for name, count in counts.items():
        total[name] = total.get(name, 0) + count
