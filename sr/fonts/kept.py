"""The font files builds opened, kept for the builds after them.

Opening a face is most of what resolving a `font` node costs.
:func:`sr.fonts.face.build` decodes the face's character map and
its advances, which is several milliseconds for a face with a large
character set, and a template with three `font` nodes opened three
faces on every build.  A program printing many small jobs from one
template paid that for every job, for faces that had not changed
since the job before.

So a file a build reads is kept for the life of the process, with the
faces built from it, and a later build that asks for one of those faces
takes the kept one.  A file is asked for by its path as the build spells
it, and a ``data`` blob by the name of its node.  The spelling is the key
rather than the file it names, because the printout records the path
a face was opened by: a face kept under one spelling would record it
for a build that used another, where Windows would call the two paths
equal.  A face is then asked for by its index within the file.

A face is a function of the file's bytes and of where it was read from,
and its one mutable part is a cache of the advances it has measured.
Sharing one between builds, and between the `font` nodes of one build
that name the same face at different sizes, therefore changes nothing
a printout holds.  The size is applied when a face is measured with,
and is not part of the face.

**A kept file is taken only while it is unchanged.**  Before handing one
out, the file is looked at again with `stat`, and its modification time,
change time, size, and inode compared with what `stat` said just before
it was read, as :func:`sr.fonts.hostenum.stamp_file` compares the files
the host offers.  Any difference, and the file is read again.  The file
is also opened and closed unread.  Read access taken away on Windows
moves none of those numbers, and a face whose file a fresh process
could not read would otherwise go on resolving in this one.  A blob
is compared by its bytes, since it has no stamp and two templates
may hold different fonts under one name.

What the stamp cannot see, it cannot see here either: a file whose
contents change while every number `stat` gives stays put.
doc/template.md lists those under host enumeration,
and :func:`forget_opened_faces` drops every kept file for them.

**A face that will not open is not kept**, and is opened again
by the next build that asks for it.  Its refusal names the file as the
working directory spells it, and a refusal kept from another directory
would spell it differently from the one a fresh process gives.

**At most :data:`LIMIT` files are kept**, and the one used least recently
goes first.  A parsed face holds several times its file's size, about
7 MB for Windows' Arial, and a process building templates it was handed
may be asked for any face the machine has.

"""

from __future__ import annotations

import os
import sys
import threading
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path

from sr.fonts.face import Face, Origin, build, read_bytes

__all__ = [
    "LIMIT",
    "Opened",
    "forget_opened_faces",
    "kept_blob",
    "kept_file",
]

# The most font files kept at once.  A family in four styles
# is four files, so this holds four such templates' worth.
LIMIT = 16

# What `stat` says of a file that may move when its contents do:
# the modification time, the change time, the size, and the inode.
Stamp = tuple[int, int, int, int]

# A kept file's key: whether it is a file or a blob, then its path
# as the build spells it or its `data` node's name.
Key = tuple[str, str]


class Opened:
    """A font file or blob as it was read, and the faces built from it.

    Attributes:
        data: The whole file.
        origin: Where it was read from, at index 0.
        stamp: What `stat` said of the file just before it was read;
            ``None`` for a blob.
        faces: The faces built from it so far, by index.

    """

    def __init__(self, data: bytes, origin: Origin, stamp: Stamp | None = None) -> None:
        """Hold what was read, with no face built from it yet.

        Args:
            data: The whole file.
            origin: Where it was read from; its index is ignored.
            stamp: What `stat` said of the file before it was read;
                ``None`` for a blob.

        """
        self.data = data
        self.origin = replace(origin, index=0)
        self.stamp = stamp
        self.faces: dict[int, Face] = {}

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
        return found


class Shelf:
    """The font files kept for the life of the process.

    Attributes:
        lock: Held while the kept files are looked at or changed.
            Reading a file and building its faces happen outside it,
            so that builds on two threads do not wait on each other's
            fonts.
        held: The kept files, the one used least recently first.

    """

    def __init__(self) -> None:
        """Keep nothing yet."""
        self.lock = threading.Lock()
        self.held: OrderedDict[Key, Opened] = OrderedDict()

    def file(self, path: Path) -> Opened:
        """Return a font file as read, taking the kept one where it is unchanged.

        Args:
            path: The file, spelled as the face it gives is to record it.

        Raises:
            UnreadableFont: The file could not be read.

        """
        key = ("file", str(path))
        stamp = stamp_of(path)
        held = self.taken(key)
        if held is not None:
            if stamp is not None and held.stamp == stamp and opens(path):
                return held
            self.dropped(key, held)
        return self.kept(key, Opened(read_bytes(path), Origin(path=path), stamp))

    def blob(self, name: str, data: bytes) -> Opened:
        """Return a ``data`` blob as read, taking the kept one for the same bytes.

        Args:
            name: The ``data`` node's name, which the face records.
            data: Its bytes.

        """
        key = ("data", name)
        held = self.taken(key)
        if held is not None and held.data == data:
            return held
        return self.kept(key, Opened(data, Origin(data=name)))

    def taken(self, key: Key) -> Opened | None:
        """Return the file kept under a key, as the one used last.

        Args:
            key: The file's key.

        """
        with self.lock:
            held = self.held.get(key)
            if held is not None:
                self.held.move_to_end(key)
            return held

    def dropped(self, key: Key, stale: Opened) -> None:
        """Stop keeping a file that has changed since it was read.

        Another build may have read it again meanwhile,
        and what it kept is left as it is.

        Args:
            key: The file's key.
            stale: What was kept, and is no longer what the file holds.

        """
        with self.lock:
            if self.held.get(key) is stale:
                del self.held[key]

    def kept(self, key: Key, opened: Opened) -> Opened:
        """Keep a file just read, and return it.

        Args:
            key: The file's key.
            opened: What was read.

        """
        with self.lock:
            self.held[key] = opened
            self.held.move_to_end(key)
            while len(self.held) > LIMIT:
                self.held.popitem(last=False)
        return opened

    def forget(self) -> None:
        """Drop every kept file, so that the next build reads each again."""
        with self.lock:
            self.held.clear()

    def forked(self) -> None:
        """Give a forked child a lock of its own.

        A child has only the thread that forked it, and a lock
        another thread held at the time would never be released in it.
        The files it inherits are the machine's as much as the parent's,
        and are kept.

        """
        self.lock = threading.Lock()


SHELF = Shelf()

# Windows has no fork, and no `register_at_fork` either.
if sys.platform != "win32":
    os.register_at_fork(after_in_child=SHELF.forked)


def kept_file(path: Path) -> Opened:
    """Return a font file as read, reading it only where it changed.

    Args:
        path: The file, spelled as the faces it gives are to record it.

    Raises:
        UnreadableFont: The file could not be read.

    """
    return SHELF.file(path)


def kept_blob(name: str, data: bytes) -> Opened:
    """Return a ``data`` blob as read, keeping it for the same bytes.

    Args:
        name: The ``data`` node's name, which the faces record.
        data: Its bytes.

    """
    return SHELF.blob(name, data)


def forget_opened_faces() -> None:
    """Drop every kept face, so that the next build opens each again.

    For a change to a font file that the comparison of its `stat`
    numbers cannot see, which doc/template.md#host-enumeration lists.

    """
    SHELF.forget()


def stamp_of(path: Path) -> Stamp | None:
    """Return what `stat` says of a file that moves when its contents may.

    Args:
        path: The file.

    Returns:
        The modification time, change time, size, and inode, or ``None``
        where the file will not `stat`, which no kept file matches.

    """
    try:
        found = path.stat()
    except (OSError, ValueError):
        return None
    return (found.st_mtime_ns, found.st_ctime_ns, found.st_size, found.st_ino)


def opens(path: Path) -> bool:
    """Report whether a file still opens for reading.

    Args:
        path: The file.

    """
    try:
        os.close(os.open(path, os.O_RDONLY))
    except OSError:
        return False
    return True
