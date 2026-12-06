"""One face: what it is called, what style it is, and what it measures."""

from __future__ import annotations

import io
import struct
import tracemalloc
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from sr.errors import FontError
from sr.fonts.face import (
    LATIN1,
    Description,
    Origin,
    UnreadableFont,
    UnsupportedFont,
    describe,
    faces_in,
    open_bytes,
    open_face,
    read_faces,
    reading,
    sniff,
)

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "example" / "fonts"
REGULAR = FONTS / "Go-Regular.ttf"
BOLD = FONTS / "Go-Bold.ttf"

# Go-Regular, in font units at 2048 to the em.  Read out of `hmtx`,
# and the numbers the probes in tests/differential/probes/breaking/
# were written around.
ADVANCES = {"x": 1024, "q": 1139, "m": 1706, "W": 1933, " ": 569}
NOTDEF = 1536


# -- names and style --------------------------------------------------


def test_the_family_is_the_name_record_not_the_filename() -> None:
    assert open_face(REGULAR).family == "Go"
    assert open_face(BOLD).family == "Go"


def test_the_subfamily_says_what_the_family_does_not() -> None:
    assert open_face(REGULAR).subfamily == "Regular"
    assert open_face(BOLD).subfamily == "Bold"


def test_style_comes_from_the_style_bits() -> None:
    regular, bold = open_face(REGULAR), open_face(BOLD)
    assert (regular.bold, regular.italic) == (False, False)
    assert (bold.bold, bold.italic) == (True, False)


def test_the_em_is_read_from_head() -> None:
    assert open_face(REGULAR).units_per_em == 2048


def test_a_face_names_itself_in_a_repr_a_failure_can_be_read_from() -> None:
    assert "'Go'" in repr(open_face(BOLD))
    assert "bold" in repr(open_face(BOLD))
    assert "regular" in repr(open_face(REGULAR))


# -- advances ---------------------------------------------------------


@pytest.mark.parametrize(("character", "units"), sorted(ADVANCES.items()))
def test_an_advance_is_what_hmtx_says(character: str, units: int) -> None:
    assert open_face(REGULAR).advance(ord(character)) == units


def test_a_character_the_face_lacks_advances_by_notdef() -> None:
    face = open_face(REGULAR)
    assert not face.covers(ord("\t"))
    assert face.advance(ord("\t")) == NOTDEF
    assert face.advance(ord("\u4e2d")) == NOTDEF


def test_coverage_is_what_the_character_map_holds() -> None:
    face = open_face(REGULAR)
    assert face.covers(ord("\r"))  # a glyph, though not a printing one
    assert face.covers(ord("\u00a0"))
    assert face.covers(ord("\u00ad"))
    assert not face.covers(ord("\u200b"))
    assert not face.covers(ord("\U0001f600"))


def test_an_advance_is_cached_and_the_cache_does_not_change_the_answer() -> None:
    face = open_face(REGULAR)
    first = face.advance(ord("x"))
    assert face.advance(ord("x")) == first
    assert len(face.widths) == 1


def test_the_cache_holds_only_characters_the_face_maps() -> None:
    # A face may be kept for the life of the process, and text may carry
    # any codepoint at all, so one the face lacks is measured each time.
    face = open_face(REGULAR)
    for codepoint in (0x09, 0x4E2D, 0x10FFFF):
        assert face.advance(codepoint) == NOTDEF
    assert face.widths == {}


# -- the monospace check ----------------------------------------------


def test_a_proportional_face_fails_the_monospace_check() -> None:
    uneven = open_face(REGULAR).uneven_advances()
    assert len(uneven) > 1
    assert uneven == tuple(sorted(uneven))


def test_the_check_covers_latin_1_and_no_more() -> None:
    assert list(LATIN1) == list(range(256))


# -- collections ------------------------------------------------------


def test_a_plain_file_holds_one_face() -> None:
    assert faces_in(REGULAR.read_bytes()) == 1


def test_a_collection_says_how_many_faces_it_holds(collection_bytes: bytes) -> None:
    assert faces_in(collection_bytes) == 2


def test_each_face_of_a_collection_is_read_separately(collection: Path) -> None:
    faces = list(read_faces(collection.read_bytes(), Origin(path=collection)))
    assert [one.subfamily for one in faces] == ["Regular", "Bold"]
    assert [one.origin.index for one in faces] == [0, 1]


def test_a_face_beyond_the_end_of_a_collection_is_refused(collection: Path) -> None:
    with pytest.raises(FontError, match="holds 2 faces"):
        open_face(collection, 2)


# -- where a face came from -------------------------------------------


def test_an_origin_shows_its_index_only_when_it_is_not_zero() -> None:
    assert str(Origin(path=Path("/fonts/Go.ttc"))) == "/fonts/Go.ttc"
    assert str(Origin(path=Path("/fonts/Go.ttc"), index=3)) == "/fonts/Go.ttc face 3"


def test_an_origin_in_a_blob_names_the_blob() -> None:
    assert str(Origin(data="face")) == "data face"


def test_a_face_read_from_bytes_knows_it_came_from_a_blob() -> None:
    face = open_bytes(REGULAR.read_bytes(), "body")
    assert face.origin.data == "body"
    assert face.origin.path is None
    assert face.family == "Go"


# -- classifying a file -----------------------------------------------


@pytest.mark.parametrize(
    ("head", "kind"),
    [
        (b"\x00\x01\x00\x00", "truetype"),
        (b"true", "truetype"),
        (b"OTTO", "opentype"),
        (b"ttcf", "collection"),
    ],
)
def test_an_sfnt_is_recognised_by_its_first_bytes(head: bytes, kind: str) -> None:
    assert sniff(head) == (kind, "")


@pytest.mark.parametrize(
    ("head", "says"),
    [
        (b"wOFF\x00\x01", "WOFF"),
        (b"wOF2\x00\x01", "WOFF2"),
        (b"%!PS-AdobeFont-1.0", "Type 1"),
        (b"\x80\x01\x00\x00", "Type 1"),
        (b"MZ\x90\x00", "bitmap"),
        (b"STARTFONT 2.1", "BDF"),
        (b"\x1f\x8b\x08\x00", "gzip"),
        (b"\x00\x00\x01\x00", "datafork"),
        (b"nothing at all", "not an sfnt"),
    ],
)
def test_anything_else_is_classified_rather_than_dropped(
    head: bytes, says: str
) -> None:
    kind, description = sniff(head)
    assert kind is None
    assert says in description


def test_a_face_with_no_readable_character_map_names_the_file(
    tmp_path: Path,
) -> None:
    # Every refusal in here has to name the file it is about.
    # This one comes from three calls down and used to arrive bare,
    # which in an enumeration report reads as a complaint about
    # no font in particular.
    path = tmp_path / "macroman.ttf"
    font = TTFont(str(REGULAR))
    keep = font["cmap"].tables[0]
    keep.platformID, keep.platEncID = 1, 0
    font["cmap"].tables = [keep]
    font.save(str(path))
    with pytest.raises(FontError, match="no character map") as refused:
        open_face(path)
    assert "macroman.ttf" in str(refused.value)


# -- a face described, as the host enumeration reads one --------------


def described(path: Path, index: int = 0) -> Description:
    """Return a face's description, read from its file as enumeration does.

    Args:
        path: The file.
        index: Which face, for a collection.

    """
    with reading(path) as stream:
        return describe(stream, Origin(path=path, index=index))


def with_length(data: bytes, tag: bytes, length: int) -> bytes:
    """Return a font file with one table's length rewritten.

    Args:
        data: A file holding one face.
        tag: The table, as its directory entry names it.
        length: The length to give it.

    """
    raw = bytearray(data)
    for index in range(struct.unpack(">H", raw[4:6])[0]):
        at = 12 + index * 16
        if bytes(raw[at : at + 4]) == tag:
            struct.pack_into(">I", raw, at + 12, length)
            return bytes(raw)
    raise AssertionError(f"no {tag!r} table to rewrite")


def test_a_description_is_the_family_and_style_the_face_has(
    collection: Path,
) -> None:
    faces = ((REGULAR, 0), (BOLD, 0), (collection, 0), (collection, 1))
    for path, index in faces:
        face = open_face(path, index)
        expected = Description(face.family, face.bold, face.italic)
        assert described(path, index) == expected


def test_bytes_in_memory_are_described_as_the_file_is(
    collection: Path,
) -> None:
    origin = Origin(path=collection, index=1)
    in_memory = describe(io.BytesIO(collection.read_bytes()), origin)
    assert in_memory == described(collection, 1)


def test_a_description_does_not_read_the_character_map(
    tmp_path: Path, unmapped_bytes: bytes
) -> None:
    path = tmp_path / "Unmapped.ttf"
    path.write_bytes(unmapped_bytes)
    assert described(path) == Description("Go", bold=True, italic=False)
    with pytest.raises(FontError, match="no character map"):
        open_face(path)


def test_a_description_is_refused_as_a_face_is(bitmap_sfnt: Path) -> None:
    # Named by its file, and a format this engine does not read
    # is still told apart from a file that would not parse.
    with pytest.raises(UnsupportedFont, match="bitmap-only sfnt") as refused:
        described(bitmap_sfnt)
    assert "Bitmapped.ttf" in str(refused.value)


def test_a_table_longer_than_its_file_is_not_read_for(tmp_path: Path) -> None:
    # A file object makes a buffer as large as a read asks for before
    # it reads, and a table's length is four bytes of a file that may
    # be damaged.  This one says its names take four gigabytes.
    path = tmp_path / "Overlong.ttf"
    path.write_bytes(with_length(REGULAR.read_bytes(), b"name", 0xFFFFFFF0))
    tracemalloc.start()
    try:
        with pytest.raises(FontError, match="'name' table") as refused:
            described(path)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert "Overlong.ttf" in str(refused.value)
    assert peak < 1 << 24


def test_a_collection_claiming_more_faces_than_are_admitted_is_refused(
    tmp_path: Path,
) -> None:
    # The count is four bytes of a file that may be damaged,
    # and each face it claims is one parse, so an unbounded count
    # is not a wrong answer but an absent one.
    path = tmp_path / "huge.ttc"
    path.write_bytes(b"ttcf" + struct.pack(">II", 0x00010000, 0xFFFFFF00) + bytes(64))
    with pytest.raises(FontError, match="implementation limit"):
        open_face(path)


def test_a_collection_within_the_limit_is_read(collection: Path) -> None:
    assert faces_in(collection.read_bytes()) == 2


def test_a_file_that_is_not_there_is_a_font_error(tmp_path: Path) -> None:
    with pytest.raises(FontError, match="cannot read"):
        open_face(tmp_path / "absent.ttf")


def test_a_file_that_will_not_read_is_told_from_a_broken_one(
    tmp_path: Path,
) -> None:
    # The first may pass, and the second will not until the file changes,
    # so only the second is worth remembering past the build that met it.
    with pytest.raises(UnreadableFont):
        open_face(tmp_path / "absent.ttf")
    path = tmp_path / "broken.ttf"
    path.write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 20)
    with pytest.raises(FontError) as refused:
        open_face(path)
    assert not isinstance(refused.value, UnreadableFont)


def test_a_file_that_is_not_a_font_is_a_font_error(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_bytes(b"this is not a font")
    with pytest.raises(FontError, match="not an sfnt"):
        open_face(path)


def test_a_file_that_claims_to_be_an_sfnt_and_is_not_is_a_font_error(
    tmp_path: Path,
) -> None:
    path = tmp_path / "broken.ttf"
    path.write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 20)
    with pytest.raises(FontError):
        open_face(path)


# -- a font this engine declines to read ------------------------------
#
# doc/template.md#font: a bitmap-only sfnt carries `bhed` where a face
# this engine can draw carries `head`.  It is refused for its format
# and not for its condition, which is a distinction the enumerator spells
# out and therefore one that has to survive as far as the enumerator.


def test_a_bitmap_only_sfnt_is_refused_as_a_format(bitmap_sfnt: Path) -> None:
    with pytest.raises(UnsupportedFont, match="bitmap-only sfnt") as refused:
        open_face(bitmap_sfnt)
    assert "Bitmapped.ttf" in str(refused.value)


def test_a_bitmap_only_sfnt_is_not_reported_as_a_missing_table(
    bitmap_sfnt: Path,
) -> None:
    # `bhed` holds the same twelve fields as `head`, so the file is
    # not damaged and a message about an absent table sends the reader
    # looking for damage that is not there.
    with pytest.raises(FontError) as refused:
        open_face(bitmap_sfnt)
    assert "table" not in str(refused.value)


def test_a_face_that_will_not_parse_is_not_an_unsupported_format(
    tmp_path: Path,
) -> None:
    # The other side of the same line: a broken file is a broken file,
    # and classifying it as a format would file it under `skipped`.
    path = tmp_path / "broken.ttf"
    path.write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 20)
    with pytest.raises(FontError) as refused:
        open_face(path)
    assert not isinstance(refused.value, UnsupportedFont)


def test_a_file_that_is_not_an_sfnt_is_an_unsupported_format(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_bytes(b"this is not a font")
    with pytest.raises(UnsupportedFont):
        open_face(path)
