"""Font fixtures the unit tests share.

The two committed faces in `example/fonts/` are the only real fonts
this repository carries, and between them they answer most questions:
one regular, one bold, both TrueType, both 2048 units to the em.
What they cannot answer is anything about collections, about files
that are not fonts, or about a font this engine declines to read,
so those are built here at test time rather than committed.

A generated `.ttc` is better than a committed one for the same reason
a generated fixture usually is: the two faces inside it are the ones
beside it in the tree, so a reader can see what the collection is made of,
and there is no binary in the history that has to be taken on trust.

"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest
from fontTools.ttLib import TTCollection, TTFont

from sr.fonts.hostenum import Held, Keeper, Source

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "example" / "fonts"
REGULAR = FONTS / "Go-Regular.ttf"
BOLD = FONTS / "Go-Bold.ttf"

# Files that are not sfnt fonts, as their first bytes give them away.
# Each is one row of :data:`sr.fonts.face.OTHER_FORMATS`, plus one file
# that claims to be an sfnt and is not one.
NOT_FONTS = {
    "bitmap.fon": b"MZ\x90\x00" + b"\x00" * 60,
    "postscript.pfb": b"\x80\x01\x00\x00" + b"\x00" * 32,
    "type1.pfa": b"%!PS-AdobeFont-1.0: Nothing\n",
    "webfont.woff": b"wOFF\x00\x01\x00\x00" + b"\x00" * 32,
    "notes.txt": b"this is not a font at all\n",
    "truncated.ttf": b"\x00\x01\x00\x00" + b"\x00" * 20,
}


@pytest.fixture(scope="session")
def collection_bytes() -> bytes:
    """Return a two-face collection: Go Regular, then Go Bold."""
    holder = TTCollection()
    holder.fonts = [TTFont(REGULAR), TTFont(BOLD)]
    buffer = io.BytesIO()
    holder.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def collection(collection_bytes: bytes, tmp_path: Path) -> Path:
    """Return a two-face collection on disk."""
    path = tmp_path / "Go.ttc"
    path.write_bytes(collection_bytes)
    return path


@pytest.fixture(scope="session")
def bitmap_sfnt_bytes() -> bytes:
    """Return a bitmap-only sfnt: Go Regular with `head` retagged `bhed`.

    A real one carries strikes and no outlines, and this one carries
    outlines nothing will look at.  The tag is the whole of what the
    engine classifies on, and retagging is what makes the fixture
    a four-byte edit of a face already in the tree rather than a binary
    a reader has to take on trust.

    """
    raw = bytearray(REGULAR.read_bytes())
    for index in range(struct.unpack(">H", raw[4:6])[0]):
        at = 12 + index * 16
        if bytes(raw[at : at + 4]) == b"head":
            raw[at : at + 4] = b"bhed"
            return bytes(raw)
    raise AssertionError(f"{REGULAR} has no head table to retag")


@pytest.fixture
def bitmap_sfnt(bitmap_sfnt_bytes: bytes, tmp_path: Path) -> Path:
    """Return a bitmap-only sfnt on disk."""
    path = tmp_path / "Bitmapped.ttf"
    path.write_bytes(bitmap_sfnt_bytes)
    return path


@pytest.fixture(scope="session")
def unmapped_bytes() -> bytes:
    """Return Go Bold with no character map this engine reads.

    Its one `cmap` subtable is moved to the Macintosh Roman encoding,
    which :data:`sr.fonts.face.CMAP_PREFERENCE` does not list.
    The names and style bits are untouched, so the host enumeration lists
    the face as Go bold, and it is refused only when a build opens it.

    """
    font = TTFont(BOLD)
    keep = font["cmap"].tables[0]
    keep.platformID, keep.platEncID = 1, 0
    font["cmap"].tables = [keep]
    buffer = io.BytesIO()
    font.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def font_directory(
    tmp_path: Path, collection_bytes: bytes, bitmap_sfnt_bytes: bytes
) -> Path:
    """Return a directory holding two faces, a collection, and seven refusals.

    Six of the refusals are not sfnt files at all.  The seventh is:
    a bitmap-only sfnt is a valid font that this engine declines to read,
    and it is here because it is the one unsupported format that the
    first bytes of a file do not give away.

    """
    directory = tmp_path / "fonts"
    directory.mkdir()
    (directory / "Go-Regular.ttf").write_bytes(REGULAR.read_bytes())
    (directory / "Go-Bold.ttf").write_bytes(BOLD.read_bytes())
    (directory / "Go.ttc").write_bytes(collection_bytes)
    (directory / "Bitmapped.ttf").write_bytes(bitmap_sfnt_bytes)
    for name, content in NOT_FONTS.items():
        (directory / name).write_bytes(content)
    return directory


@pytest.fixture
def enumerations(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Source, ...]]:
    """Return the sources of each host table kept, in the order kept.

    The keeper keeps a table only after enumerating for it, so this
    counts the enumerations that builds asked for.  A test's own call
    to `enumerate_faces`, made to have something to compare with,
    keeps nothing and is not counted, whether it comes first or last.

    The suite's root conftest drops the kept table around every test,
    so the count starts from nothing kept.

    """
    kept: list[tuple[Source, ...]] = []

    def keeping(keeper: Keeper, name: str, value: object) -> None:
        if isinstance(value, Held):
            kept.append(value.sources)
        object.__setattr__(keeper, name, value)

    monkeypatch.setattr(Keeper, "__setattr__", keeping)
    return kept
