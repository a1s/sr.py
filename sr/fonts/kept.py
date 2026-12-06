"""The faces builds opened, kept for the builds after them.

Opening a face is most of what resolving a `font` node costs.
:func:`sr.fonts.face.build` decodes the face's character map and
its advances, which is several milliseconds for a face with a large
character set, and a template with three `font` nodes opened three
faces on every build.  A program printing many small jobs from one
template paid that for every job, for faces that had not changed
since the job before.

So the faces a build opens are kept for the life of the process,
with the bytes they were built from, and a later build that reads
the same bytes from the same place takes the kept face rather than
building it again.  A face is a function of those bytes, of where
they were read from, and of its index, so a kept face is the face
building it again would give.

**The bytes are still read by every build.**  A build reads each font
file it uses, as it did before faces were kept, and looks the bytes up
among the kept ones.  That is about half a millisecond for a 1 MB file,
a fifteenth of what building one face of it costs, and it leaves nothing
to miss.  A font rewritten in place with its times and size kept, which
no comparison of what `stat` gives can see, reads as other bytes.
A file that will not read is refused as it always was.  So the blind
spots doc/template.md#host-enumeration lists for the host table are
not this keeper's, and :func:`sr.fonts.hostenum.forget_host_catalog`
still does all that it did.

Where a face was read from is part of the key, spelled exactly: a file
by its path as the build spells it, and a ``data`` blob by its node's
name.  The printout records the spelling, and Windows calls two paths
equal that the printout would write differently.  Two templates holding
different fonts under one ``data`` name are two keys, since the bytes
are part of it too.

`font` nodes that name one face at different sizes share it.
The size is applied when a face is measured with, and is not part
of the face.  A face's one mutable part is a cache of its advances,
which changes no measurement and holds only the characters the face maps.

**What is kept is bounded.**  At most :data:`FACE_LIMIT` faces are kept,
from at most :data:`BYTE_LIMIT` bytes of font files.  The file used least
recently goes first, with its faces.  A file larger than the byte limit
is not kept at all, and the files kept already stay.  A parsed face holds
more than its file's size: about 2.5 MB for Windows' Arial, a 1 MB file,
and about 50 MB for one face of MingLiU's 35 MB collection.  Only a face
a build asked for is kept.  Choosing a face of a collection by its style
builds the faces before it, and of those only the style bits are kept.

**A face that will not open is not kept**, and is opened again
by the next build that asks for it.  Its refusal names the file as the
working directory spells it, and a refusal kept from another directory
would spell it differently from the one a fresh process gives.

"""

from __future__ import annotations

import os
import sys
import threading
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path

from sr.errors import FontError
from sr.fonts.face import Face, Origin, build, read_bytes

__all__ = [
    "BYTE_LIMIT",
    "FACE_LIMIT",
    "Opened",
    "forget_opened_faces",
    "kept_blob",
    "kept_file",
]

# The most faces kept at once.  A family in four styles is four faces,
# so this holds four such templates' worth.
FACE_LIMIT = 16

# The most bytes of font files kept at once.  Two of the largest
# collections a stock Windows carries fit, at 35 MB and 20 MB.
BYTE_LIMIT = 64 * 1024 * 1024

# A kept file's key: whether it is a file or a blob, then its path
# as the build spells it or its `data` node's name, then its bytes.
Key = tuple[str, str, bytes]

# A face's style bits, as `bold` and `italic` declare them.
Style = tuple[bool, bool]


class Opened:
    """A font file or blob as it was read, and the faces taken from it.

    Attributes:
        data: The whole file.
        origin: Where it was read from, at index 0.
        faces: The faces a build asked for, by index.
        styles: The style bits of each face looked at, by index,
            or ``None`` for one that would not build.
        shelf: The shelf that took it, told when a face is added;
            ``None`` where none did.  It is set once and never cleared,
            because another thread may drop the file while a face
            of it is built.  A dropped file still tells the shelf,
            which then trims only what it holds.

    """

    def __init__(
        self,
        data: bytes,
        origin: Origin,
        shelf: Shelf | None = None,
    ) -> None:
        """Hold what was read, with no face built from it yet.

        Args:
            data: The whole file.
            origin: Where it was read from; its index is ignored.
            shelf: What keeps it, if anything does.

        """
        self.data = data
        self.origin = replace(origin, index=0)
        self.faces: dict[int, Face] = {}
        self.styles: dict[int, Style | None] = {}
        self.shelf = shelf

    def face(self, index: int) -> Face:
        """Return the face at an index, building it the first time.

        Two builds asking at once may both build it,
        and both are then handed the one kept first.

        Args:
            index: Which face, for a collection; 0 for a file of one.

        Raises:
            FontError: The face will not parse, or is not in the file.

        """
        found = self.faces.get(index)
        if found is None:
            built = build(self.data, replace(self.origin, index=index))
            found = self.faces.setdefault(index, built)
            shelf = self.shelf
            if shelf is not None:
                shelf.trim()
        return found

    def style(self, index: int) -> Style | None:
        """Return the style bits of the face at an index, without keeping it.

        For choosing a face of a collection, which looks at each face
        in turn.  Keeping every face looked at would keep faces
        no build sets text in, so only the answer is kept, and ``None``
        for a face that would not build.  Both are what the bytes say.

        Args:
            index: Which face.

        """
        kept = self.faces.get(index)
        if kept is not None:
            return kept.bold, kept.italic
        if index not in self.styles:
            try:
                built = build(self.data, replace(self.origin, index=index))
            except FontError:
                self.styles[index] = None
            else:
                self.styles[index] = (built.bold, built.italic)
        return self.styles[index]


class Shelf:
    """The font files kept for the life of the process.

    Attributes:
        lock: Held while the kept files are looked at or changed.
            Building a face happens outside it, so that builds
            on two threads do not wait on each other's fonts.
            Reentrant, because taking a file trims while holding it.
        held: The kept files, the one used least recently first.

    """

    def __init__(self) -> None:
        """Keep nothing yet."""
        self.lock = threading.RLock()
        self.held: OrderedDict[Key, Opened] = OrderedDict()

    def take(self, key: Key, origin: Origin) -> Opened:
        """Return the file kept under a key, keeping it first if it is not.

        A file larger than the byte limit is handed back unkept.
        Kept, it would be the file used most recently, and every
        other file would be dropped to make room before it was.

        Args:
            key: The file's key, which holds its bytes.
            origin: Where it was read from, for the faces built from it.

        """
        if len(key[2]) > BYTE_LIMIT:
            return Opened(key[2], origin)
        with self.lock:
            held = self.held.get(key)
            if held is None:
                held = self.held[key] = Opened(key[2], origin, self)
            else:
                self.held.move_to_end(key)
            self.trim()
        return held

    def trim(self) -> None:
        """Drop the files used least recently until the limits hold."""
        with self.lock:
            faces = sum(len(one.faces) for one in self.held.values())
            size = sum(len(one.data) for one in self.held.values())
            while self.held and (faces > FACE_LIMIT or size > BYTE_LIMIT):
                _, gone = self.held.popitem(last=False)
                faces -= len(gone.faces)
                size -= len(gone.data)

    def forget(self) -> None:
        """Drop every kept file, so that the next build opens each again."""
        with self.lock:
            self.held.clear()

    def forked(self) -> None:
        """Give a forked child a lock of its own.

        A child has only the thread that forked it, and a lock
        another thread held at the time would never be released in it.
        The files it inherits are the machine's as much as the parent's,
        and are kept.

        """
        self.lock = threading.RLock()


SHELF = Shelf()

# Windows has no fork, and no `register_at_fork` either.
if sys.platform != "win32":
    os.register_at_fork(after_in_child=SHELF.forked)


def kept_file(path: Path) -> Opened:
    """Return a font file as read, with the faces kept for its bytes.

    Args:
        path: The file, spelled as the faces it gives are to record it.

    Raises:
        UnreadableFont: The file could not be read.

    """
    data = read_bytes(path)
    return SHELF.take(("file", str(path), data), Origin(path=path))


def kept_blob(name: str, data: bytes) -> Opened:
    """Return a ``data`` blob, with the faces kept for its bytes.

    Args:
        name: The ``data`` node's name, which the faces record.
        data: Its bytes.

    """
    return SHELF.take(("data", name, data), Origin(data=name))


def forget_opened_faces() -> None:
    """Drop every kept face, and the memory it holds.

    Nothing a build resolves depends on it.  A kept face
    is taken only for the bytes it was built from,
    so the next build opens again what it would have taken.

    """
    SHELF.forget()
