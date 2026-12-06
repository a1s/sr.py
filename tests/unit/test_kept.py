"""Faces opened by one build and taken by the builds after it.

Each test counts the faces built, by a stub around the one call that
builds them, and asks the question a program printing many jobs asks:
what does the next build open?  The answer is nothing, unless the file
changed, will not open, or was dropped.

"""

from __future__ import annotations

import io
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from sr import api
from sr.errors import FontError, NodePath
from sr.fonts.face import Face, Origin, build, cannot_read, read_bytes
from sr.fonts.hostenum import Catalog, Source, enumerate_faces
from sr.fonts.kept import forget_opened_faces, kept_blob, kept_file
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


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Path]]:
    """Return the font files read, as they are read."""
    seen: list[Path] = []

    def counted(path: Path) -> bytes:
        seen.append(path)
        return read_bytes(path)

    monkeypatch.setattr("sr.fonts.kept.read_bytes", counted)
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


# -- builds -----------------------------------------------------------


def serialized(result: api.Result, directory: Path) -> str:
    """Return a printout as the bytes its NDJSON form holds."""
    out = io.StringIO()
    write_jsonl(result.printout, out, directory)
    return out.getvalue()


def test_a_second_build_opens_no_face(tmp_path: Path, built: list[Origin]) -> None:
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


def test_a_registered_face_is_opened_when_it_is_registered(
    built: list[Origin],
) -> None:
    register_typeface("Body", REGULAR)
    assert built == [Origin(path=REGULAR)]
    for _ in range(2):
        found = Resolver(catalog=Catalog()).resolve(font(typeface="Body"))
        assert found.origin == Origin(path=REGULAR)
    assert built == [Origin(path=REGULAR)]


def test_a_collection_opens_the_faces_it_compared_once(
    collection: Path, built: list[Origin]
) -> None:
    # Choosing the bold face of a collection builds every face up
    # to it, to compare their style bits.  The next build compares
    # the kept ones.
    for _ in range(2):
        resolver = Resolver(basedir=collection.parent)
        found = resolver.resolve(font(file=collection.name, bold=True))
        assert found.origin.index == 1
    assert [one.index for one in built] == [0, 1]


# -- what makes a build open a face again ------------------------------


def test_an_edited_font_file_is_read_again(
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


def test_a_file_that_no_longer_opens_is_refused_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Read access taken away on Windows moves nothing `stat` gives.
    # A fresh process would refuse the file, and so does this one,
    # rather than set the text in the face it read before.
    path = copied(REGULAR, tmp_path)
    Resolver(basedir=tmp_path).resolve(font(file=path.name))
    refused = PermissionError(13, "Permission denied")

    def guarded(target: Path) -> bytes:
        raise cannot_read(target, refused)

    monkeypatch.setattr("sr.fonts.kept.opens", lambda target: False)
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
    tmp_path: Path, unmapped_bytes: bytes, built: list[Origin]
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


def test_the_file_used_least_recently_goes_first(
    tmp_path: Path, reads: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sr.fonts.kept.LIMIT", 2)
    first, second, third = (
        copied(REGULAR, tmp_path, f"{name}.ttf")
        for name in ("First", "Second", "Third")
    )
    for path in (first, second, first, third):
        kept_file(path)
    assert reads == [first, second, third]
    kept_file(first)
    kept_file(second)
    assert reads == [first, second, third, second]
