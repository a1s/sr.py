"""The four-step chain of doc/template.md#font-resolution.

A `font` node says either where its face is or what family it wants,
and this is what turns either into a face that can be measured with:

1. An explicit ``file`` or ``data``.  Resolution ends there, and
   failure is an error rather than a reason to look further.
2. [Host enumeration](:mod:`sr.fonts.hostenum`), matched by family
   and style.  A family a program registered is looked up among
   its registered faces instead: see :mod:`sr.fonts.registry`.
3. The **family alias** table, each alias then looked for by step 2.
4. The **substitute** face, which is a guess and says so.

The order of 2 and 3 is the part worth stating twice: an alias is what
to try when the machine has no family of that name, so a machine that
has one must win.  `Helvetica`, `Times` and `Courier` are all real
families on macOS, and consulting the table first would set a macOS
report in Arial.

**Enumeration is lazy.**  A template whose fonts all name a `file`
never builds the host table, which is what makes `s-reports validate
--strict-fonts` fast and what keeps a machine's font troubles out
of a build that does not depend on the machine.  :class:`Resolver`
asks for the catalog on the first `typeface` that needs it, and
:func:`sr.fonts.hostenum.host_catalog` builds it once per process
rather than once per build, enumerating again only when a font file
the machine offers has changed.  Checking that is a walk of the font
directories on every build, and a template whose every `typeface`
is registered skips it, because no lookup reaches the host.

**Faces outlive the build as well.**  Every face the chain opens,
from a ``file``, a ``data`` blob, a registered file, the host,
or as the substitute, is taken from :mod:`sr.fonts.kept`, which reads
a file again only where it changed since an earlier build read it.
`font` nodes that name one face at different sizes share it.

Three things come out of a resolution besides the face: which step
produced it, what the printout should record, and any warnings.
Two warnings are raised here and both are doc/template.md's.  A `font`
node that declares a style the face does not carry is reported, because
the printout's font entry is read as a description of the face.
The reverse is not: naming `Go-Bold.ttf` without `bold=#true` is
ordinary use, since the flag would only repeat what the file already says.
And a substitute is reported, because a substitute is a guess and the page
will not always show it -- text set in one may overlap rather than overflow
visibly, so the dependable signal is the printout rather than the appearance.

"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from sr.errors import BuildWarning, FontError
from sr.expr.values import quote
from sr.fonts.face import Face, Origin, UnreadableFont, faces_in
from sr.fonts.hostenum import (
    Catalog,
    Entry,
    forget_host_catalog,
    host_catalog,
    host_sources,
    substitute_candidates,
)
from sr.fonts.kept import Opened, kept_blob, kept_file
from sr.fonts.registry import Registry, registered_typefaces
from sr.template.model import Font

__all__ = [
    "ALIASES",
    "STEPS",
    "Resolution",
    "Resolver",
    "aliases_for",
    "tidy",
]

# The step of the chain that produced a face, as doc/printout.md#fonts
# names them.
STEPS = ("explicit", "host", "alias", "substitute")

# The family alias table of step 3: doc/template.md#the-family-alias-table,
# keyed by the case-folded family a template asks for.
#
# Each entry is an **ordered list** and not one family.  A machine has
# some of a list and not others, and which it has is the whole question, so
# an entry names every family that will do and step 2 decides between them.
#
# The core three are symmetric -- `arial` names Helvetica and `helvetica`
# names Arial -- because a template is written on one machine and built on
# another, and the name its author had is as likely to be the absent one
# as the present one.  The metric-compatible free families come last:
# Liberation Sans has Helvetica's widths, so a page set in one breaks
# its lines where a page set in the other does, which makes it a fallback
# rather than a preference.
#
# What is *not* here matters as much.  `Arial Narrow`, `Gill Sans` and
# `Monaco` are real families that some machines have and others do not,
# and aliasing one to a near neighbour would set a report in a face nobody
# asked for while recording `alias` rather than `substitute`.  A family
# that is simply absent reaches step 4 and is warned about.
ALIASES = {
    "arial": ("Helvetica", "Liberation Sans", "Nimbus Sans"),
    "helvetica": ("Arial", "Liberation Sans", "Nimbus Sans"),
    "helvetica neue": ("Arial", "Liberation Sans"),
    "times": ("Times New Roman", "Liberation Serif", "Nimbus Roman"),
    "times new roman": ("Times", "Liberation Serif", "Nimbus Roman"),
    "courier": ("Courier New", "Liberation Mono", "Nimbus Mono PS"),
    "courier new": ("Courier", "Liberation Mono", "Nimbus Mono PS"),
    "palatino": ("Palatino Linotype", "URW Palladio L"),
    "bookman": ("Bookman Old Style", "URW Bookman L"),
    "avantgarde": ("Century Gothic", "URW Gothic L"),
    "zapfdingbats": ("Zapf Dingbats", "Dingbats"),
    "symbol": ("OpenSymbol",),
    "sans-serif": ("Arial", "Helvetica", "DejaVu Sans", "Liberation Sans"),
    "serif": ("Times New Roman", "Times", "DejaVu Serif", "Liberation Serif"),
    "monospace": ("Courier New", "Consolas", "DejaVu Sans Mono", "Liberation Mono"),
}


def aliases_for(typeface: str) -> tuple[str, ...]:
    """Return the families to try for a typeface the host did not have.

    The whole name is looked up with case folded and nothing else
    normalised, so `Helvetica Neue` is a key of its own and a name
    with a trailing space is not a key at all.

    Args:
        typeface: The family the template named, as it wrote it.

    Returns:
        The aliased families, in the order to try them;
        empty where the table has nothing for this name.

    """
    return ALIASES.get(typeface.casefold(), ())


@dataclass(frozen=True)
class Resolution:
    """One `font` node, and the face it resolved to.

    Attributes:
        font: The node, for its name, size and declared style.
        face: The face that will be measured with.
        step: Which of :data:`STEPS` produced it.
        warnings: What the printout header should carry about it.

    """

    font: Font
    face: Face
    step: str
    warnings: tuple[BuildWarning, ...] = ()

    @property
    def origin(self) -> Origin:
        """Return where the face was read from."""
        return self.face.origin

    @property
    def requested(self) -> str | None:
        """Return the typeface the template asked for, where it asked.

        A `font` that named a ``file`` or ``data`` has no typeface
        to record, and doc/printout.md#fonts leaves ``requested``
        out entirely for it.

        """
        return self.font.typeface


class Resolver:
    """The chain, with the host table it may or may not need.

    One resolver serves one build, and a build is a tree of documents
    rather than a single one.  It takes the host table on first use
    and holds it, so that every document of the tree resolves against
    one table even if a font is installed while it builds;
    the substitute face is one face across the tree for the same reason.
    The table itself outlives the resolver, kept for the process by
    :func:`sr.fonts.hostenum.host_catalog` and shared with every build
    that takes it, so what this build has to add about the machine is
    kept here beside it.

    One thing undoes that holding.  A face the kept table names that
    will not open means the table is out of date in a way its stamp
    could not see, so the build forgets it, takes a freshly enumerated
    one, and asks again: see :meth:`retake`.

    The typefaces a program registered are held the same way.
    The resolver takes the registrations made before it was made,
    and a registration made while the build runs is for the next one.

    :meth:`reading` is how it moves from one document to the next;
    `basedir` and `blobs` belong to whichever it is reading now, since
    a subreport resolves a `file` against its own directory and finds
    a `data` blob among its own.

    Attributes:
        basedir: What a ``file`` on a `font` node resolves against.
        blobs: The report's ``data`` nodes, by name.
        strict: Whether ``--strict-fonts`` is set,
            which stops the chain after step 1.
        registry: The typefaces registered when the build began.

    """

    def __init__(
        self,
        *,
        basedir: Path | None = None,
        blobs: dict[str, bytes] | None = None,
        strict: bool = False,
        catalog: Catalog | None = None,
        platform: str | None = None,
        registry: Registry | None = None,
    ) -> None:
        """Hold what resolving a report's fonts will need.

        Args:
            basedir: What a ``file`` resolves against;
                the working directory by default.
            blobs: The bytes of the report's ``data`` nodes, by name.
            strict: Whether only a font named by path or blob resolves.
            catalog: A host table to use instead of enumerating,
                which is how a test asks about a machine it is not running on.
            platform: The platform to answer for; this one by default.
            registry: The registered typefaces to use instead of
                the ones the program registered so far.

        """
        self.basedir = Path() if basedir is None else basedir
        self.blobs = {} if blobs is None else blobs
        self.strict = strict
        self.platform = platform
        if registry is None:
            registry = registered_typefaces()
        self.registry = registry
        self.catalog = catalog
        # A table handed in is the caller's, and is never retaken.
        self.kept = catalog is None
        self.retaken = False
        # Faces this build looked up and could not open, as diagnostics.
        self.refused: list[str] = []
        self.substitute: Face | None = None
        self.substitute_warnings: tuple[BuildWarning, ...] = ()

    def reading(self, basedir: Path | None, blobs: dict[str, bytes]) -> None:
        """Point the chain at another document of the same build.

        The host table, the substitute face and the warning that names it
        are the machine's and stay; what changes is the document.

        Args:
            basedir: What a ``file`` on that document's `font` nodes resolves
                against; the working directory by default.
            blobs: The bytes of that document's ``data`` nodes, by name.

        """
        self.basedir = Path() if basedir is None else basedir
        self.blobs = blobs

    @property
    def diagnostics(self) -> tuple[str, ...]:
        """Return what enumerating the host had to say, where it was asked.

        The enumeration's own lines, from whichever build ran it, then
        a line for each face this build looked up and could not open.
        Empty where no `font` needed the host, which is the ordinary case
        for a template whose fonts all name a file.

        """
        if self.catalog is None:
            return ()
        return tuple(self.catalog.diagnostics) + tuple(self.refused)

    def host(self) -> Catalog:
        """Return the host table, taking the process' kept one on first use."""
        if self.catalog is None:
            self.catalog = host_catalog(host_sources(self.platform))
        return self.catalog

    def retake(self) -> bool:
        """Swap the kept table for a fresh one, once per build.

        Called when a face the table names will not open.
        The table was read from that file, so the file may have changed
        since in a way the stamp did not see: on Windows, read access
        taken away, which moves no number `stat` gives.  The answer
        without a kept table would come from an enumeration run now,
        so one is.

        The other reason is a face damaged past its names and style bits,
        which is all the enumeration reads.  The fresh table names it again
        and it is refused again.  :meth:`from_host` then records it on the
        table, so only the first build to ask for it pays for this.

        Returns:
            Whether a fresh table was taken, and the lookup is worth
            asking again.  Not for a table the caller handed in,
            and not twice: a face that will not open from a table
            built a moment ago is refused as it always was.

        """
        if not self.kept or self.retaken:
            return False
        self.retaken = True
        forget_host_catalog()
        self.catalog = host_catalog(host_sources(self.platform))
        return True

    def resolve(self, font: Font) -> Resolution:
        """Return the face a `font` node resolves to.

        Args:
            font: The node, as the template model holds it.

        Raises:
            FontError: The chain ran out, or strict mode stopped it.

        """
        if font.file is not None or font.data is not None:
            return self.explicit(font)
        typeface = font.typeface or ""
        if self.strict:
            raise FontError(
                "strict mode admits only a font the template names by file "
                f"or data, and this one asks for typeface {quote(typeface)}"
            )
        found = self.looked_up(font, typeface)
        if found is not None:
            return found
        for alias in aliases_for(typeface):
            found = self.looked_up(font, alias, step="alias")
            if found is not None:
                return found
        return self.substituted(font, typeface)

    # -- step 1 --------------------------------------------------------

    def explicit(self, font: Font) -> Resolution:
        """Return the face a `font` node names outright.

        Resolution ends here whether or not it succeeds, which is what
        doc/template.md#font-resolution means by "failure is an error":
        a template that pinned a file did not ask for a search.

        Args:
            font: The node.

        Raises:
            FontError: The file or blob is not there, or will not parse.

        """
        if font.data is not None:
            data = self.blobs.get(font.data)
            if data is None:
                raise FontError(f"data node {quote(font.data)} has no content yet")
            source = kept_blob(font.data, data)
        else:
            source = kept_file(tidy(self.basedir / str(font.file)))
        face = source.face(self.face_in(source, font))
        return Resolution(font, face, "explicit", self.declared_style(font, face))

    def face_in(self, source: Opened, font: Font) -> int:
        """Return which face of a collection a `font` node selects.

        doc/template.md#font makes `bold` and `italic` choose among the
        faces of a `.ttc` or `.otc`: the first whose own style bits are
        exactly the ones declared, and the file's first face when none
        matches.  Style, not position -- face 0 of a collection is not
        reliably its regular one.

        A face that will not parse is passed over rather than taken
        as the answer or raised: the fallback the specification names
        is face 0, and reading a damaged face at index 3 is not a reason
        to refuse a font whose own face is index 0.  Where the damaged
        one is the face that ends up chosen, opening it fails and the
        refusal names it.

        Args:
            source: The file or blob, as read.
            font: The node, for the style it declares.

        """
        if source.data[:4] != b"ttcf":
            return 0
        try:
            count = faces_in(source.data)
        except FontError:
            return 0
        for index in range(count):
            try:
                face = source.face(index)
            except FontError:
                continue
            if face.bold == font.bold and face.italic == font.italic:
                return index
        return 0

    # -- steps 2 and 3 -------------------------------------------------

    def looked_up(
        self, font: Font, family: str, step: str = "host"
    ) -> Resolution | None:
        """Return the face a family resolves to, or ``None`` for a miss.

        A family a program registered is looked up among its registered
        faces, and the host is not asked about it, even where none
        of them has a style the lookup relaxes to.  Any other family
        is looked up on the host.

        Args:
            font: The node, for the style it declares.
            family: The family to look for:
                the typeface itself at step 2, an alias at step 3.
            step: Which of :data:`STEPS` this call is.

        Raises:
            FontError: The registered face the lookup reached
                will not open.

        """
        if self.registry.holds(family):
            return self.from_registry(font, family, step)
        return self.from_host(font, family, step)

    def from_registry(
        self,
        font: Font,
        family: str,
        step: str,
    ) -> Resolution | None:
        """Return the face registered for a family, or ``None`` for a miss.

        A registered face that will not open is an error rather than
        a reason to look further, as a ``file`` on a `font` node is.
        The program named the file, and it opened when it was
        registered, so failing now means the file changed since.
        The next style, or the host, would set the text in a face
        that neither the program nor the template asked for.

        Args:
            font: The node, for the style it declares.
            family: The family to look for.
            step: Which of :data:`STEPS` this call is.

        Raises:
            FontError: The face will not open.

        """
        found = self.registry.lookup(family, font.bold, font.italic)
        if found is None:
            return None
        try:
            face = kept_file(Path(str(found.path))).face(found.index)
        except FontError as refused:
            raise FontError(
                f"typeface {quote(family)} is registered to a face "
                f"that will not open now: {refused}"
            ) from None
        return Resolution(font, face, step)

    def from_host(
        self, font: Font, family: str, step: str = "host"
    ) -> Resolution | None:
        """Return the face the host has for a family, or ``None`` for a miss.

        A face the table names that will not open is passed over for the
        next face the lookup would try: a copy of the same style that lost
        its key to it, or else the next style.  That is the answer a table
        without that face would give.  The enumeration reads only names
        and style bits, so the table holds a face whose character map
        is damaged, and this is where it is refused.

        A face still refused after :meth:`retake` is recorded on the kept
        table, and later builds pass it over without opening it.
        A file that would not read is not recorded: that may pass,
        and nothing in a stamp moves when it does.

        Args:
            font: The node, for the style it declares.
            family: The family to look for:
                the typeface itself at step 2, an alias at step 3.
            step: Which of :data:`STEPS` this call is.

        """
        table = self.host()
        for entry in table.candidates(family, font.bold, font.italic):
            known = table.refusals.get(entry.origin)
            if known is not None:
                self.refused.append(known)
                continue
            try:
                face = self.face_of(entry)
            except FontError as refused:
                if self.retake():
                    return self.from_host(font, family, step)
                if self.kept and not isinstance(refused, UnreadableFont):
                    table.refuse(entry.origin, str(refused))
                self.refused.append(str(refused))
                continue
            return Resolution(font, face, step)
        return None

    def face_of(self, entry: Entry) -> Face:
        """Return the face a table entry names.

        Args:
            entry: The entry, with the file and index it was read from.

        Raises:
            FontError: The file has gone since it was enumerated,
                or the face is damaged past what enumeration reads.

        """
        return kept_file(Path(str(entry.origin.path))).face(entry.origin.index)

    # -- step 4 --------------------------------------------------------

    def substituted(self, font: Font, typeface: str) -> Resolution:
        """Return the last-resort face, with the warning that names it.

        Args:
            font: The node.
            typeface: The family that was not found, for the warning.

        Raises:
            FontError: Every candidate was missing.

        """
        first = self.substitute is None
        face = self.find_substitute()
        warnings: tuple[BuildWarning, ...] = (
            BuildWarning(
                "font",
                f"typeface {quote(typeface)} was not found; text is set in "
                f"the substitute face {quote(face.family)} and may overflow "
                "or overlap",
                node=str(font.path),
            ),
        )
        if first:
            warnings += self.substitute_warnings
        return Resolution(font, face, "substitute", warnings)

    def find_substitute(self) -> Face:
        """Return the substitute face, looking for it once per build.

        `bold` and `italic` are ignored here, since only regular faces
        are named.  A collection resolves to the face whose style bits
        say neither bold nor slanted -- not to face 0, which is the same
        face in `Menlo.ttc` but is not a rule collections keep.

        Each candidate is named in the failure with why it was refused.
        A candidate that is not installed and one that is there and will
        not open are different things to be told, and a reader of that
        message has no other record of either: what is tried here leaves
        no diagnostic behind it.

        Raises:
            FontError: Every candidate was missing or would not open.

        """
        if self.substitute is not None:
            return self.substitute
        tried: list[str] = []
        for candidate in substitute_candidates(self.platform):
            path = self.substitute_path(candidate)
            if path is None:
                tried.append(f"{candidate} (not found)")
                continue
            try:
                source = kept_file(path)
                face = source.face(regular(source))
            except FontError as refused:
                tried.append(f"{candidate} ({refused})")
                continue
            self.substitute = face
            self.substitute_warnings = monospace_warning(face)
            return face
        raise FontError(
            "no substitute face was found; tried " + ", ".join(tried or ["nothing"])
        )

    def substitute_path(self, candidate: str) -> Path | None:
        """Return where a substitute candidate is, or ``None`` if nowhere.

        A candidate with a separator in it is a path.  A bare filename
        is looked for among the files the host enumeration found, which
        is the same set of directories doc/template.md#the-substitute-face
        says to look in.

        Args:
            candidate: One row of the platform's table.

        """
        path = Path(candidate)
        if len(path.parts) > 1:
            return path if path.exists() else None
        return self.host().files.get(candidate.casefold())

    # -- what the template said about the face -------------------------

    def declared_style(self, font: Font, face: Face) -> tuple[BuildWarning, ...]:
        """Return the warning for a declared style the face does not carry.

        Only the one direction is reported.  The printout's font entry is
        read as a description of the face, so a `font` node declaring bold
        over a regular face is a claim that is not true; the reverse only
        leaves out what the file already says.

        Args:
            font: The node.
            face: The face it resolved to.

        """
        declared = [
            word
            for word, on, has in (
                ("bold", font.bold, face.bold),
                ("italic", font.italic, face.italic),
            )
            if on and not has
        ]
        if not declared:
            return ()
        return (
            BuildWarning(
                "font",
                f"font {quote(font.name)} declares {' and '.join(declared)}, "
                f"and the face taken from {face.origin} is not; no weight or "
                "slant is synthesized, and the printout records the "
                "declaration as it stands",
                node=str(font.path),
            ),
        )


def tidy(path: Path) -> Path:
    """Return a path with its ``.`` and ``..`` segments taken out.

    Not :meth:`~pathlib.Path.resolve`, which would make the path
    absolute and follow symbolic links.  A `font file=` is joined
    to the report's ``basedir``, and a template that reaches up out
    of its own directory produces `example/sakila/../fonts/Go-Bold.ttf` --
    which names the right file and reads as though it were two.  The path
    is recorded in the printout as well as shown, so tidying it here means
    tidying it once.

    Args:
        path: The joined path.

    """
    return Path(os.path.normpath(path))


def monospace_warning(face: Face) -> tuple[BuildWarning, ...]:
    """Return the warning for a substitute face that is not monospaced.

    Every candidate in doc/template.md#the-substitute-face is meant to be
    monospaced and the engine verifies it rather than trusting the list.
    A face that fails still stands in -- there is nothing better to reach
    for -- so this is a warning and not an error, and it goes in the
    printout rather than among the enumeration diagnostics because
    this face is one the report used.

    Args:
        face: The substitute that was opened.

    """
    uneven = face.uneven_advances()
    if not uneven:
        return ()
    widths = ", ".join(str(one) for one in uneven)
    return (
        BuildWarning(
            "font",
            f"the substitute face {quote(face.family)} is not monospaced; its "
            f"Latin-1 characters advance by {widths} units of "
            f"{face.units_per_em}",
        ),
    )


def regular(source: Opened) -> int:
    """Return the index of the unstyled face in a font file.

    A face that will not parse is passed over, for the reason
    :meth:`Resolver.face_in` passes one over: face 0 is the fallback,
    and a damaged face somewhere in a collection is not a reason to
    refuse the file.

    Args:
        source: The file, as read.  Its faces are built under its
            origin, so that a refusal raised in here names its file.
            Nothing prints those today, since the loop below passes
            them over, and an origin built without a file spells
            itself `data None`.

    Raises:
        FontError: The collection header is damaged.

    """
    count = faces_in(source.data)
    if count == 1:
        return 0
    for index in range(count):
        try:
            face = source.face(index)
        except FontError:
            continue
        if not face.bold and not face.italic:
            return index
    return 0
