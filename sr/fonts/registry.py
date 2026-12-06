"""Typefaces a program registered, so a build need not look at the host.

Step 2 of doc/template.md#font-resolution looks a `typeface` up among
the faces the machine has.  The table of them is kept between builds,
but every build that needs it still checks that it is current, which
is a walk of the font directories and a `stat` of every file in them.
A program that builds many documents from a handful of templates
knows which files its typefaces are, and pays that on every build
for an answer it could have given.

:func:`register_typeface` is how it gives it.  A family with a face
registered is looked up among its registered faces wherever the chain
would look it up on the host, as the typeface at step 2 or as an alias
at step 3, and the host is not consulted for it at all.  The rest
of doc/template.md#registered-typefaces is what follows from that:

* **The lookup is the host's.**  The typeface is matched with case
  folded, and the style relaxes as :func:`sr.fonts.hostenum.relaxations`
  orders it.  It relaxes within the registered faces, never to the
  host's, so the faces a program registers for a family are the whole
  of that family, and a build sets it in the same faces on any machine.
* **A face is registered under its own style bits**, whatever the
  program calls it, as the host table keys a face by its own.
  Its family name is read only to choose among the faces
  of a collection, which may hold several families.
* **Registering reads the file**, and opens every face in it,
  so a file that will not serve is refused when the program names it
  rather than by the first build that asks for it.  The faces are
  kept, and a build takes them while the file is unchanged.
* **A build reads the registrations made before it began**, and holds
  them for the whole tree of documents it builds, as it holds the host
  table: see :class:`sr.fonts.resolve.Resolver`.

"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from sr.errors import FontError
from sr.fonts.face import Face, Origin, faces_in
from sr.fonts.hostenum import Key, relaxations
from sr.fonts.kept import kept_file

__all__ = [
    "Registry",
    "forget_typefaces",
    "register_typeface",
    "registered_typefaces",
]


@dataclass(frozen=True)
class Registry:
    """The faces registered for each typeface, as one build reads them.

    Never changed once made.  A registration makes a new one,
    so a build holding this one reads the same faces until it ends.

    Attributes:
        faces: Where each registered face is, by the key the host table
            would give it: the typeface case folded, then the style bits.

    """

    faces: Mapping[Key, Origin] = field(default_factory=dict)

    def holds(self, family: str) -> bool:
        """Report whether any face is registered for a family.

        Args:
            family: The typeface the template named, or an alias of it.

        """
        name = family.casefold()
        return any(
            (name, bold, italic) in self.faces
            for bold in (False, True)
            for italic in (False, True)
        )

    def lookup(self, family: str, bold: bool, italic: bool) -> Origin | None:
        """Return the registered face a lookup answers with, if any.

        The style relaxes as the host table's lookup relaxes it,
        and only within the faces registered for the family.

        Args:
            family: The typeface the template named, or an alias of it.
            bold: Whether the `font` node declared bold.
            italic: Whether it declared italic.

        Returns:
            Where the face is, or ``None`` where no registered face
            of the family has a style the lookup relaxes to.

        """
        name = family.casefold()
        for weight, slant in relaxations(bold, italic):
            found = self.faces.get((name, weight, slant))
            if found is not None:
                return found
        return None


class Registrar:
    """The registrations, kept for the life of the process.

    Attributes:
        lock: Held while a registration replaces the registry,
            so that two made at once on two threads both stay.
        registry: What the registrations so far come to.

    """

    def __init__(self) -> None:
        """Hold no registration yet."""
        self.lock = threading.Lock()
        self.registry = Registry()

    def add(self, faces: Mapping[Key, Origin]) -> None:
        """Register faces, each replacing any held under its key.

        Args:
            faces: Where each face is, by its key.

        """
        with self.lock:
            self.registry = Registry({**self.registry.faces, **faces})

    def forget(self) -> None:
        """Drop every registration."""
        with self.lock:
            self.registry = Registry()

    def forked(self) -> None:
        """Give a forked child a lock of its own.

        A child has only the thread that forked it, and a lock
        another thread held at the time would never be released in it.
        The registrations are the program's, and are kept.

        """
        self.lock = threading.Lock()


REGISTRAR = Registrar()

# Windows has no fork, and no `register_at_fork` either.
if sys.platform != "win32":
    os.register_at_fork(after_in_child=REGISTRAR.forked)


def register_typeface(typeface: str, path: Path | str) -> None:
    """Register a font file as faces of a typeface, for every later build.

    Each face in the file is registered under its own style bits,
    so a typeface's four styles are four calls, one per file.
    A face replaces the one an earlier call registered
    for the same typeface and style.

    A collection may hold faces of several families.  Where some of its
    faces are of the family the typeface names, only those are registered;
    where none is, all of them are.  Of the faces registered from one file
    that share a style, the first in the file is the one kept.

    A relative path is taken from the working directory at the time of
    the call, and a build records the file by its absolute path, as it
    records a face it found on the host.

    Registering changes no build that has begun, and leaves strict mode
    as it was: a strict build still refuses a `typeface`, registered or not.

    Args:
        typeface: The name templates give it in `typeface=`.
            Matched with case folded and nothing else normalised,
            as the host is.
        path: The font file.

    Raises:
        ValueError: The typeface has no name.
        FontError: The file will not read, or a face in it will not open.
            Nothing of the file is registered then.

    """
    if not typeface:
        raise ValueError("a typeface is registered under a name")
    file = Path(os.path.abspath(path))
    opened = faces_of(file)
    name = typeface.casefold()
    named = [one for one in opened if one.family.casefold() == name]
    faces: dict[Key, Origin] = {}
    for face in named or opened:
        faces.setdefault((name, face.bold, face.italic), face.origin)
    REGISTRAR.add(faces)


def faces_of(file: Path) -> list[Face]:
    """Return every face in a font file, each opened as a build opens it.

    The faces are kept as a build's are, so a build that
    asks for one later takes it without opening the file again:
    see :mod:`sr.fonts.kept`.

    Args:
        file: The font file.

    Raises:
        FontError: The file will not read, or a face in it will not open,
            or it is a collection that holds no faces.

    """
    source = kept_file(file)
    try:
        count = faces_in(source.data)
    except FontError as refused:
        raise FontError(f"{source.origin}: {refused}") from None
    if count == 0:
        raise FontError(f"{source.origin}: the font collection holds no faces")
    return [source.face(index) for index in range(count)]


def registered_typefaces() -> Registry:
    """Return the registrations made so far, as a build reads them."""
    return REGISTRAR.registry


def forget_typefaces() -> None:
    """Drop every registered typeface, so later builds look on the host."""
    REGISTRAR.forget()
