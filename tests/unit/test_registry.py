"""Typefaces a program registered, looked up instead of on the host.

doc/template.md#registered-typefaces.  Most tests here take the host
away, so that a lookup reaching it fails the test rather than finding
the same face there by another route.  Where the host is part of the question,
it is a table of the two Go faces this repository carries, and the registered
face is a copy of one of them elsewhere, so that which of the two answered
is told by the path.

"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fontTools.ttLib import TTCollection, TTFont

from sr import api
from sr.errors import FontError
from sr.fonts.hostenum import Catalog, Source, enumerate_faces
from sr.fonts.registry import (
    Registry,
    forget_typefaces,
    register_typeface,
    registered_typefaces,
)
from sr.fonts.resolve import ALIASES, Resolver
from sr.printout.write import write_jsonl
from tests.unit.test_resolve import font, renamed

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "example" / "fonts"
REGULAR = FONTS / "Go-Regular.ttf"
BOLD = FONTS / "Go-Bold.ttf"


@pytest.fixture
def no_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if a lookup asks for the host's fonts."""

    def refused(*_: object) -> None:
        raise AssertionError("a lookup asked for the host's fonts")

    monkeypatch.setattr("sr.fonts.resolve.host_sources", refused)
    monkeypatch.setattr("sr.fonts.resolve.host_catalog", refused)


@pytest.fixture
def host() -> Catalog:
    """Return a host table holding Go in regular and in bold."""
    return enumerate_faces((Source(directory=FONTS),))


def copied(source: Path, directory: Path) -> Path:
    """Return a copy of a font file in another directory."""
    path = directory / source.name
    path.write_bytes(source.read_bytes())
    return path


@pytest.fixture
def two_families(tmp_path: Path) -> Path:
    """Return a collection of Go Regular, then the same face named Other."""
    holder = TTCollection()
    holder.fonts = [TTFont(REGULAR), TTFont(io.BytesIO(renamed("Other")))]
    buffer = io.BytesIO()
    holder.save(buffer)
    path = tmp_path / "Two.ttc"
    path.write_bytes(buffer.getvalue())
    return path


# -- what a lookup finds ----------------------------------------------


@pytest.mark.usefixtures("no_host")
def test_a_registered_typeface_resolves_without_the_host() -> None:
    register_typeface("Body", REGULAR)
    resolver = Resolver()
    found = resolver.resolve(font(typeface="Body"))
    assert found.step == "host"
    assert found.requested == "Body"
    assert found.face.family == "Go"
    assert found.origin.path == REGULAR
    assert resolver.catalog is None
    assert resolver.diagnostics == ()


@pytest.mark.usefixtures("no_host")
def test_each_file_is_registered_under_its_own_style() -> None:
    register_typeface("Body", REGULAR)
    register_typeface("Body", BOLD)
    resolver = Resolver()
    assert resolver.resolve(font(typeface="Body")).origin.path == REGULAR
    found = resolver.resolve(font(typeface="Body", bold=True))
    assert found.origin.path == BOLD
    assert found.face.bold


@pytest.mark.usefixtures("no_host")
def test_a_registered_typeface_is_matched_without_regard_to_case() -> None:
    register_typeface("Corporate Sans", REGULAR)
    found = Resolver().resolve(font(typeface="CORPORATE sans"))
    assert found.origin.path == REGULAR


def test_the_style_relaxes_within_the_registered_faces(
    host: Catalog, tmp_path: Path
) -> None:
    # The host has a bold Go, and the program registered the regular one
    # alone.  A bold node is set in the registered face, as a machine
    # holding only that face would set it.
    registered = copied(REGULAR, tmp_path)
    register_typeface("Go", registered)
    found = Resolver(catalog=host).resolve(font(typeface="Go", bold=True))
    assert (found.step, found.origin.path) == ("host", registered)
    assert not found.face.bold


def test_a_registered_family_is_not_completed_from_the_host(
    host: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Registered in bold alone, Go has no face a regular node relaxes to,
    # and the host's regular Go is not taken in its place: the registered
    # faces are the whole family, so the lookup misses.
    monkeypatch.setattr(
        "sr.fonts.resolve.substitute_candidates",
        lambda platform: (BOLD.as_posix(),),
    )
    register_typeface("Go", BOLD)
    found = Resolver(catalog=host).resolve(font(typeface="Go"))
    assert found.step == "substitute"


def test_a_registered_alias_resolves_at_the_alias_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(ALIASES, "helvetica", ("Body",))
    register_typeface("Body", REGULAR)
    found = Resolver(catalog=Catalog()).resolve(font(typeface="Helvetica"))
    assert (found.step, found.requested) == ("alias", "Helvetica")
    assert found.origin.path == REGULAR


def test_the_host_is_asked_for_the_typeface_before_a_registered_alias(
    host: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A program that registered Arial has said nothing about Helvetica,
    # and a machine that has Helvetica must still win.
    monkeypatch.setitem(ALIASES, "go", ("Body",))
    register_typeface("Body", BOLD)
    found = Resolver(catalog=host).resolve(font(typeface="Go"))
    assert (found.step, found.origin.path) == ("host", REGULAR)


@pytest.mark.usefixtures("no_host")
def test_a_later_registration_of_a_style_replaces_the_earlier(
    tmp_path: Path,
) -> None:
    again = copied(REGULAR, tmp_path)
    register_typeface("Body", REGULAR)
    register_typeface("Body", BOLD)
    register_typeface("Body", again)
    resolver = Resolver()
    assert resolver.resolve(font(typeface="Body")).origin.path == again
    found = resolver.resolve(font(typeface="Body", bold=True))
    assert found.origin.path == BOLD


@pytest.mark.usefixtures("no_host")
def test_a_relative_path_is_taken_from_where_it_was_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(FONTS)
    register_typeface("Body", "Go-Regular.ttf")
    monkeypatch.chdir(tmp_path)
    assert Resolver().resolve(font(typeface="Body")).origin.path == REGULAR


# -- collections ------------------------------------------------------


@pytest.mark.usefixtures("no_host")
def test_a_collection_registers_each_face_under_its_style(
    collection: Path,
) -> None:
    register_typeface("Go", collection)
    resolver = Resolver()
    assert resolver.resolve(font(typeface="Go")).origin.index == 0
    found = resolver.resolve(font(typeface="Go", bold=True))
    assert (found.origin.index, found.face.bold) == (1, True)


@pytest.mark.usefixtures("no_host")
def test_a_collection_registers_the_faces_of_the_family_named(
    two_families: Path,
) -> None:
    register_typeface("other", two_families)
    found = Resolver().resolve(font(typeface="Other"))
    assert (found.origin.index, found.face.family) == (1, "Other")


@pytest.mark.usefixtures("no_host")
def test_a_collection_with_none_of_the_family_registers_its_first_face(
    two_families: Path,
) -> None:
    register_typeface("Body", two_families)
    found = Resolver().resolve(font(typeface="Body"))
    assert (found.origin.index, found.face.family) == (0, "Go")


# -- what is refused --------------------------------------------------


def test_a_file_that_is_not_a_font_is_refused_when_registered(
    tmp_path: Path,
) -> None:
    junk = tmp_path / "notes.ttf"
    junk.write_bytes(b"this is not a font at all\n")
    with pytest.raises(FontError, match="not an sfnt font"):
        register_typeface("Body", junk)
    assert registered_typefaces() == Registry()


def test_a_file_that_is_not_there_is_refused_when_registered(
    tmp_path: Path,
) -> None:
    with pytest.raises(FontError, match="cannot read"):
        register_typeface("Body", tmp_path / "absent.ttf")


def test_a_face_the_host_would_list_is_refused_when_it_will_not_open(
    tmp_path: Path, unmapped_bytes: bytes
) -> None:
    # Its names and style bits are whole, which is all the host table
    # reads.  Registering opens the face as a build does.
    path = tmp_path / "Unmapped.ttf"
    path.write_bytes(unmapped_bytes)
    with pytest.raises(FontError, match="no character map"):
        register_typeface("Body", path)
    assert not registered_typefaces().holds("Body")


def test_a_collection_that_holds_no_faces_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "Empty.ttc"
    path.write_bytes(b"ttcf\x00\x01\x00\x00\x00\x00\x00\x00")
    with pytest.raises(FontError, match=r"Empty\.ttc: .*holds no faces"):
        register_typeface("Body", path)


def test_a_typeface_with_no_name_is_refused() -> None:
    with pytest.raises(ValueError, match="under a name"):
        register_typeface("", REGULAR)


def test_a_registered_face_that_will_not_open_now_is_an_error(
    host: Catalog, tmp_path: Path
) -> None:
    # The host has Go too, and is not asked: the program named this file,
    # and a face it did not name is not what either it or the template
    # asked for.
    registered = copied(REGULAR, tmp_path)
    register_typeface("Go", registered)
    registered.unlink()
    with pytest.raises(FontError, match='typeface "Go" is registered to'):
        Resolver(catalog=host).resolve(font(typeface="Go"))


def test_strict_mode_still_refuses_a_registered_typeface() -> None:
    register_typeface("Body", REGULAR)
    with pytest.raises(FontError, match="strict mode"):
        Resolver(strict=True).resolve(font(typeface="Body"))


# -- how long a registration lasts ------------------------------------


@pytest.mark.usefixtures("no_host")
def test_a_build_reads_the_registrations_made_before_it_began() -> None:
    before = Resolver(catalog=Catalog())
    register_typeface("Body", REGULAR)
    assert not before.registry.holds("Body")
    assert Resolver().resolve(font(typeface="Body")).origin.path == REGULAR


def test_forgetting_drops_every_registration() -> None:
    register_typeface("Body", REGULAR)
    register_typeface("Other", BOLD)
    forget_typefaces()
    assert registered_typefaces() == Registry()


# -- through the library ----------------------------------------------

TEMPLATE = """
report name="Registered" {
  font "body" typeface="Body" size=10
  layout width=300 height=200 {
    style font="body" color="black"
    detail height=20 { field text="row" left=0 top=0 width=50 }
  }
}
"""


@pytest.mark.usefixtures("no_host")
def test_a_build_records_a_registered_face_as_one_found_on_the_host(
    tmp_path: Path,
) -> None:
    # Written beside the font, the file would be recorded relative to the
    # printout if it were the template's.  It is the program's, and is
    # recorded as it was opened.
    template = tmp_path / "registered.kdl"
    template.write_text(TEMPLATE, encoding="utf-8")
    api.register_typeface("Body", REGULAR)
    built = api.build_records(
        template,
        [{"n": 1}],
        api.Options(build_time="2026-08-04T09:12:44Z"),
    )
    out = io.StringIO()
    write_jsonl(built.printout, out, FONTS)
    header = json.loads(out.getvalue().splitlines()[0])
    (entry,) = header["fonts"]
    assert entry["requested"] == "Body"
    assert entry["resolvedBy"] == "host"
    assert entry["resolvedFace"] == "Go"
    assert entry["resolvedFile"] == REGULAR.as_posix()
    assert built.printout.warnings == ()
