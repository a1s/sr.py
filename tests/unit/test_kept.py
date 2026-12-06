"""Faces opened by one build and taken by the builds after it.

Each test counts the faces built, by a stub around the one call that
builds them, and asks the question a program printing many jobs asks:
what does the next build open?  The answer is nothing, unless the bytes
it read differ, the file will not read, or the face was dropped.

"""

from __future__ import annotations

import inspect
import io
import os
import shutil
import struct
import sys
from collections.abc import Iterator
from pathlib import Path
from types import FrameType
from typing import Any

import pytest

from sr import api
from sr.errors import FontError, NodePath
from sr.fonts.face import Face, Origin, build, cannot_read
from sr.fonts.hostenum import Catalog, Source, enumerate_faces
from sr.fonts.kept import Opened, forget_opened_faces, kept_blob, kept_file
from sr.fonts.registry import register_typeface
from sr.fonts.resolve import ALIASES, Resolver
from sr.printout.write import write_jsonl
from sr.template.model import Font

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "example" / "fonts"
REGULAR = FONTS / "Go-Regular.ttf"
BOLD = FONTS / "Go-Bold.ttf"

THREE_SIZES = """
report name="Sizes" {
  font "small" file="FACE" size=10
  font "body" file="FACE" size=12
  font "large" file="FACE" size=14
  records {
    member "name" type="string"
  }
  layout width=300 height=200 {
    style font="body" color="black"
    detail height=40 {
      field expr="name" left=0 top=0 width=250 height=12 {
        style font="small"
      }
      field expr="name" left=0 top=12 width=250 height=12
      field expr="name" left=0 top=24 width=250 height=14 {
        style font="large"
      }
    }
  }
}
"""


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Origin]]:
    """Return the origins of the faces built, as they are built."""
    seen: list[Origin] = []

    def counted(data: bytes, origin: Origin) -> Face:
        seen.append(origin)
        return build(data, origin)

    monkeypatch.setattr("sr.fonts.kept.build", counted)
    yield seen


def font(
    name: str = "body",
    *,
    typeface: str | None = None,
    file: str | None = None,
    data: str | None = None,
    size: int = 10,
    bold: bool = False,
) -> Font:
    """Return a `font` node as the template model holds one.

    Args:
        name: The name ``style font=`` reaches it by.
        typeface: The family to resolve, where resolution is by family.
        file: A path relative to the report's ``basedir``.
        data: The name of a ``data`` node holding a face.
        size: Points.
        bold: The declared weight.

    """
    return Font(
        name=name,
        typeface=typeface,
        file=file,
        data=data,
        has_file=file is not None,
        size=size,
        bold=bold,
        italic=False,
        underline=False,
        path=NodePath().child("report").child("font", name),
    )


def copied(source: Path, directory: Path, name: str | None = None) -> Path:
    """Return a copy of a font file in another directory.

    Args:
        source: The file.
        directory: Where to put the copy.
        name: The copy's name; the file's own by default.

    """
    target = directory / (name or source.name)
    shutil.copyfile(source, target)
    return target


def embolden_in_place(path: Path) -> None:
    """Set a face's bold bit, keeping its size and its modification time.

    The edit `stat` cannot see on Windows, which records no time
    for a change to a file and calls the creation time its change time.
    The bit is `OS/2.fsSelection`'s, which decides the face's weight.

    Args:
        path: A file holding one face, with an `OS/2` table.

    """
    before = path.stat()
    data = bytearray(path.read_bytes())
    for index in range(struct.unpack(">H", data[4:6])[0]):
        record = 12 + index * 16
        if bytes(data[record : record + 4]) == b"OS/2":
            (table,) = struct.unpack(">I", data[record + 8 : record + 12])
            (bits,) = struct.unpack(">H", data[table + 62 : table + 64])
            struct.pack_into(">H", data, table + 62, bits | 1 << 5)
            break
    else:
        raise AssertionError(f"{path} has no OS/2 table")
    path.write_bytes(bytes(data))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns) == (
        before.st_size,
        before.st_mtime_ns,
    )


# -- builds -----------------------------------------------------------


def serialized(result: api.Result, directory: Path) -> str:
    """Return a printout as the bytes its NDJSON form holds."""
    out = io.StringIO()
    write_jsonl(result.printout, out, directory)
    return out.getvalue()


def test_a_second_build_opens_no_face(
    tmp_path: Path,
    built: list[Origin],
) -> None:
    # Three `font` nodes over one file are one face at three sizes,
    # so the first build opens it once and the second not at all.
    # Both print what a build in a fresh process prints.
    template = tmp_path / "sizes.kdl"
    template.write_text(
        THREE_SIZES.replace("FACE", REGULAR.as_posix()), encoding="utf-8"
    )
    asked = api.Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    records = [{"name": "Abc"}, {"name": "xyz"}]
    first = serialized(api.build_records(template, records, asked), tmp_path)
    assert built == [Origin(path=REGULAR)]
    again = serialized(api.build_records(template, records, asked), tmp_path)
    assert built == [Origin(path=REGULAR)]
    api.forget_opened_faces()
    fresh = serialized(api.build_records(template, records, asked), tmp_path)
    assert len(built) == 2
    assert first == again == fresh


def test_font_nodes_at_different_sizes_share_one_face() -> None:
    resolver = Resolver(basedir=FONTS)
    small = resolver.resolve(font("small", file=REGULAR.name, size=8))
    large = resolver.resolve(font("large", file=REGULAR.name, size=14))
    assert small.face is large.face


def test_each_step_of_the_chain_opens_its_face_once(
    font_directory: Path,
    built: list[Origin],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The host, an alias, and the substitute, each asked for by
    # two builds.  Only the first opens anything.
    monkeypatch.setattr(
        "sr.fonts.resolve.substitute_candidates",
        lambda platform: (BOLD.as_posix(),),
    )
    monkeypatch.setitem(ALIASES, "nothing", ("Go",))
    machine = enumerate_faces((Source(directory=font_directory),))
    asked = (
        font("host", typeface="Go"),
        font("alias", typeface="Nothing", bold=True),
        font("substitute", typeface="Nothing At All"),
    )
    for _ in range(2):
        resolver = Resolver(catalog=machine)
        steps = [resolver.resolve(one).step for one in asked]
        assert steps == ["host", "alias", "substitute"]
    assert sorted(str(one.path) for one in built) == sorted(
        [
            str(font_directory / "Go-Regular.ttf"),
            str(font_directory / "Go-Bold.ttf"),
            str(BOLD),
        ]
    )


def test_a_registered_face_is_opened_by_the_first_build_only(
    built: list[Origin],
) -> None:
    # Registering opens every face of the file to check it, and keeps
    # none of them: a collection may hold faces nobody registered.
    # So the first build opens the face it asks for, and keeps that.
    register_typeface("Body", REGULAR)
    for _ in range(2):
        found = Resolver(catalog=Catalog()).resolve(font(typeface="Body"))
        assert found.origin == Origin(path=REGULAR)
    assert built == [Origin(path=REGULAR)]


def test_a_collection_keeps_only_the_face_chosen(
    collection: Path,
    built: list[Origin],
) -> None:
    # Choosing the bold face of a collection builds every face up to it,
    # to compare their style bits.  The bits are kept, and the faces
    # are not, but for the one chosen.  The next build compares nothing.
    for _ in range(2):
        resolver = Resolver(basedir=collection.parent)
        found = resolver.resolve(font(file=collection.name, bold=True))
        assert found.origin.index == 1
    assert [one.index for one in built] == [0, 1, 1]
    assert set(kept_file(collection).faces) == {1}


# -- what makes a build open a face again ------------------------------


def test_an_edited_font_file_is_opened_again(
    tmp_path: Path,
    built: list[Origin],
) -> None:
    path = copied(REGULAR, tmp_path, "Body.ttf")
    resolver = Resolver(basedir=tmp_path)
    assert not resolver.resolve(font(file=path.name)).face.bold
    path.write_bytes(BOLD.read_bytes())
    found = Resolver(basedir=tmp_path).resolve(font(file=path.name))
    assert found.face.bold
    assert len(built) == 2


def test_an_edit_that_keeps_the_size_and_times_is_seen(tmp_path: Path) -> None:
    # A `file=` font was read by every build before faces were kept,
    # so no edit escaped it, and none escapes the bytes compared now.
    path = copied(REGULAR, tmp_path)
    asked = font(file=path.name)
    assert not Resolver(basedir=tmp_path).resolve(asked).face.bold
    embolden_in_place(path)
    assert Resolver(basedir=tmp_path).resolve(asked).face.bold


def test_forgetting_the_host_table_still_shows_such_an_edit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # doc/template.md#host-enumeration has a program that edits a host
    # font past what `stat` shows forget the kept table.  No kept face
    # outlives that: the bold face is opened from the file as it is now.
    directory = tmp_path / "fonts"
    directory.mkdir()
    path = copied(REGULAR, directory)
    monkeypatch.setattr(
        "sr.fonts.resolve.host_sources",
        lambda platform: (Source(directory=directory),),
    )
    assert not Resolver().resolve(font(typeface="Go")).face.bold
    embolden_in_place(path)
    api.forget_host_catalog()
    found = Resolver().resolve(font(typeface="Go", bold=True))
    assert (found.step, found.origin, found.face.bold) == (
        "host",
        Origin(path=path),
        True,
    )


def test_a_file_that_will_not_read_is_refused_though_its_face_is_kept(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Read access taken away on Windows moves nothing `stat` gives.
    # A fresh process would refuse the file, and so does this one,
    # rather than set the text in the face it read before.
    path = copied(REGULAR, tmp_path)
    Resolver(basedir=tmp_path).resolve(font(file=path.name))
    refused = PermissionError(13, "Permission denied")

    def guarded(target: Path) -> bytes:
        raise cannot_read(target, refused)

    monkeypatch.setattr("sr.fonts.kept.read_bytes", guarded)
    with pytest.raises(FontError, match="cannot read"):
        Resolver(basedir=tmp_path).resolve(font(file=path.name))


def test_a_file_gone_since_it_was_read_is_refused_as_before(
    tmp_path: Path,
) -> None:
    path = copied(REGULAR, tmp_path)
    Resolver(basedir=tmp_path).resolve(font(file=path.name))
    path.unlink()
    with pytest.raises(FontError, match="cannot read"):
        Resolver(basedir=tmp_path).resolve(font(file=path.name))


def test_a_face_that_will_not_open_is_opened_again_by_the_next_build(
    tmp_path: Path,
    unmapped_bytes: bytes,
    built: list[Origin],
) -> None:
    (tmp_path / "Broken.ttf").write_bytes(unmapped_bytes)
    for _ in range(2):
        with pytest.raises(FontError, match="no character map"):
            Resolver(basedir=tmp_path).resolve(font(file="Broken.ttf"))
    assert len(built) == 2


def test_forgetting_the_faces_makes_the_next_build_open_them(
    built: list[Origin],
) -> None:
    Resolver(basedir=FONTS).resolve(font(file=REGULAR.name))
    forget_opened_faces()
    Resolver(basedir=FONTS).resolve(font(file=REGULAR.name))
    assert built == [Origin(path=REGULAR)] * 2


# -- blobs ------------------------------------------------------------


def test_a_blob_is_kept_while_its_bytes_are_the_same(
    built: list[Origin],
) -> None:
    # The bytes are a new object each build, as a `data` node's
    # decoded content is, and are compared rather than the object.
    for _ in range(2):
        blobs = {"face": bytes(bytearray(REGULAR.read_bytes()))}
        resolver = Resolver(blobs=blobs)
        found = resolver.resolve(font(data="face"))
        assert found.origin == Origin(data="face")
    assert built == [Origin(data="face")]


def test_a_blob_with_other_bytes_under_the_same_name_is_opened(
    built: list[Origin],
) -> None:
    first = Resolver(blobs={"face": REGULAR.read_bytes()})
    assert not first.resolve(font(data="face")).face.bold
    second = Resolver(blobs={"face": BOLD.read_bytes()})
    assert second.resolve(font(data="face")).face.bold
    assert len(built) == 2


def test_two_templates_holding_one_blob_name_keep_both_faces(
    built: list[Origin],
) -> None:
    # Two templates that each embed a font as `face`, built in turn,
    # as a program printing two kinds of job does.
    for _ in range(2):
        for path in (REGULAR, BOLD):
            resolver = Resolver(blobs={"face": path.read_bytes()})
            resolver.resolve(font(data="face"))
    assert len(built) == 2


def test_a_blob_and_a_file_of_one_spelling_are_kept_apart() -> None:
    data = REGULAR.read_bytes()
    assert kept_blob(str(REGULAR), data) is not kept_file(REGULAR)


# -- the key ----------------------------------------------------------


def test_two_spellings_of_one_file_are_kept_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The printout records the path a face was opened by, so a face kept
    # under one spelling is not handed to a build that used another.
    monkeypatch.chdir(ROOT)
    relative = Path("example") / "fonts" / REGULAR.name
    near = kept_file(relative).face(0)
    far = kept_file(REGULAR).face(0)
    assert near is not far
    assert (near.origin.path, far.origin.path) == (relative, REGULAR)


# -- the limits -------------------------------------------------------


def copies(directory: Path, count: int) -> list[Path]:
    """Return copies of Go Regular, each a file of its own.

    Args:
        directory: Where to put them.
        count: How many.

    """
    names = (f"Copy{number}.ttf" for number in range(count))
    return [copied(REGULAR, directory, name) for name in names]


def test_past_the_face_limit_the_face_used_least_recently_goes(
    tmp_path: Path,
    built: list[Origin],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sr.fonts.kept.FACE_LIMIT", 2)
    first, second, third = copies(tmp_path, 3)
    for path in (first, second, first, third):
        kept_file(path).face(0)
    assert [one.path for one in built] == [first, second, third]
    kept_file(first).face(0)
    kept_file(second).face(0)
    assert [one.path for one in built] == [first, second, third, second]


def test_past_the_byte_limit_the_file_used_least_recently_goes(
    tmp_path: Path,
    built: list[Origin],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    size = REGULAR.stat().st_size
    monkeypatch.setattr("sr.fonts.kept.BYTE_LIMIT", size * 2)
    first, second, third = copies(tmp_path, 3)
    for path in (first, second, third, second, first):
        kept_file(path).face(0)
    assert [one.path for one in built] == [first, second, third, first]


def test_a_file_larger_than_the_byte_limit_is_not_kept(
    built: list[Origin],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Kept, it would be the file used most recently, and every
    # other file would go to make room for it before it went itself.
    limit = REGULAR.stat().st_size
    assert BOLD.stat().st_size > limit
    monkeypatch.setattr("sr.fonts.kept.BYTE_LIMIT", limit)
    kept_file(REGULAR).face(0)
    for _ in range(2):
        assert kept_file(BOLD).face(0).bold
    kept_file(REGULAR).face(0)
    assert [one.path for one in built] == [REGULAR, BOLD, BOLD]


# -- another thread ---------------------------------------------------


def test_a_file_dropped_as_its_face_is_added_still_gives_the_face(
    built: list[Origin],
) -> None:
    """Another thread may drop the file between any two steps of a build.

    A trace stands in for that thread.  It drops every kept file
    just before the build tells the shelf of the face it added,
    which once read again the shelf the line before had found set.

    """
    lines, first = inspect.getsourcelines(Opened.face)
    told = first + next(
        number for number, line in enumerate(lines) if ".trim()" in line
    )

    def stepped(frame: FrameType, event: str, arg: object) -> Any:
        if event == "line" and frame.f_lineno == told:
            forget_opened_faces()
        return stepped

    def called(frame: FrameType, event: str, arg: object) -> Any:
        return stepped if frame.f_code is Opened.face.__code__ else None

    opened = kept_file(REGULAR)
    previous = sys.gettrace()
    sys.settrace(called)
    try:
        face = opened.face(0)
    finally:
        sys.settrace(previous)
    assert face.origin.path == REGULAR
    assert kept_file(REGULAR).face(0) is not face
    assert len(built) == 2
