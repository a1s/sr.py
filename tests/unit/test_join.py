"""Printouts joined into one document.

doc/printout.md#joining-printouts is the contract: the pages follow
one another, numbered anew, the header is the first printout's but
for what it counts or collects, and a later printout's name that
the document holds for something else is renamed, with every field
that names it.  The printouts here are made by hand, so that each
collision is the only thing a test is about.  The last test builds
two printouts from templates, joins them, and renders the result.

"""

from __future__ import annotations

import copy
import io
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image as Picture

from sr.api import Options, build_records
from sr.errors import BuildWarning
from sr.fonts.text import missing_glyph
from sr.pdf import render
from sr.printout.join import join
from sr.printout.model import (
    Box,
    Image,
    Mark,
    Outline,
    Page,
    Paper,
    Printout,
    Report,
    Text,
    Xref,
)
from sr.printout.verify import check
from tests.pdfcheck import check as check_pdf
from tests.unit.documents import PAPER, REGULAR, document, entry, text

LOGO = b"logo bytes"
SEAL = b"seal bytes"
EARLY = "2026-08-04T09:12:44Z"
LATE = "2026-09-01T00:00:00Z"


def image(data: str) -> Image:
    """Return an image mark showing a data entry."""
    return Image(Box(0, 20, 10, 10), data=data)


def outline(name: str) -> Outline:
    """Return an outline entry carrying a name, at the top of the page."""
    return Outline(
        Box(0, 0, 0, 0),
        title=name,
        level=1,
        name=name,
        closed=False,
    )


def link(target: str, *marks: Mark, kind: str = "outline") -> Xref:
    """Return an xref to a target, holding these marks."""
    return Xref(
        Box(0, 40, 300, 12),
        link=kind,
        target=target,
        caption=None,
        marks=marks,
    )


def flat(marks: tuple[Mark, ...]) -> list[Mark]:
    """Return marks with an xref's marks after it, in paint order."""
    found: list[Mark] = []
    for mark in marks:
        found.append(mark)
        if isinstance(mark, Xref):
            found.extend(flat(mark.marks))
    return found


def fonts_of(printout: Printout) -> list[list[str]]:
    """Return the font each text mark names, page by page."""
    return [
        [one.font for one in flat(page.marks) if isinstance(one, Text)]
        for page in printout.pages
    ]


def data_of(printout: Printout) -> list[list[str | None]]:
    """Return the data entry each image mark names, page by page."""
    return [
        [one.data for one in flat(page.marks) if isinstance(one, Image)]
        for page in printout.pages
    ]


def names_of(printout: Printout) -> list[list[str | None]]:
    """Return each outline entry's name and xref's target, page by page."""
    return [
        [
            one.name if isinstance(one, Outline) else one.target
            for one in flat(page.marks)
            if isinstance(one, Outline | Xref)
        ]
        for page in printout.pages
    ]


# -- pages and the header ---------------------------------------------


def test_the_pages_follow_one_another_numbered_anew() -> None:
    one = document(pages=(Page(1, (text("a"),)), Page(2, (text("b"),))))
    two = document(pages=(Page(1, (text("c"),)), Page(1, (text("d"),))))
    joined = join([one, two])
    assert [page.number for page in joined.pages] == [1, 2, 3, 4]
    assert [
        [mark.lines[0] for mark in page.marks if isinstance(mark, Text)]
        for page in joined.pages
    ] == [["a"], ["b"], ["c"], ["d"]]
    assert check(joined) == []


def test_the_header_is_the_first_printouts_but_for_what_it_collects() -> None:
    one = replace(
        document(text("a"), report=Report(name="One"), built=EARLY),
        warnings=(BuildWarning("unknown", "first"),),
        group_runs={"g": 2, "h": 1},
        group_keys={"g": 2, "h": 1},
    )
    two = replace(
        document(text("b"), report=Report(name="Two"), built=LATE),
        engine="sr 0.0.1",
        warnings=(BuildWarning("unknown", "second", record=3),),
        group_runs={"g": 3, "k": 4},
        group_keys={"g": 1, "k": 4},
    )
    joined = join([one, two])
    assert joined.report == Report(name="One")
    assert joined.built == EARLY
    assert joined.engine == one.engine
    assert joined.paper == one.paper
    assert joined.warnings == one.warnings + two.warnings
    assert joined.group_runs == {"g": 5, "h": 1, "k": 4}
    assert joined.group_keys == {"g": 3, "h": 1, "k": 4}


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
def test_fonts_are_strict_only_where_every_printouts_are(
    first: bool, second: bool, expected: bool
) -> None:
    one = replace(document(text("a")), strict_fonts=first)
    two = replace(document(text("b")), strict_fonts=second)
    assert join([one, two]).strict_fonts is expected


def test_a_page_of_another_geometry_carries_its_own() -> None:
    wide = Paper(841.89, 595.276, 0, 0, 0, 0)
    narrow = Paper(300, 400, 0, 0, 0, 0)
    one = document(text("a"))
    two = replace(
        document(
            pages=(
                Page(1, (text("b"),)),
                Page(2, (text("c"),), PAPER),
                Page(3, (text("d"),), narrow),
            )
        ),
        paper=wide,
    )
    joined = join([one, two])
    assert joined.paper == PAPER
    assert [page.paper for page in joined.pages] == [None, wide, None, narrow]
    assert check(joined) == []


def test_there_is_nothing_to_join_without_a_printout() -> None:
    with pytest.raises(ValueError, match="no printouts"):
        join([])


def test_one_printout_joins_to_itself_numbered_anew() -> None:
    one = document(pages=(Page(1, (text("a"),)), Page(1, (text("b"),))))
    joined = join(iter([one]))
    numbered = (Page(1, (text("a"),)), Page(2, (text("b"),)))
    assert joined == replace(one, pages=numbered)


def test_the_printouts_given_are_not_changed() -> None:
    one = document(
        text("a"), image("logo.png"), outline("top"), data={"logo.png": LOGO}
    )
    two = document(
        text("b"),
        image("logo.png"),
        outline("top"),
        link("top", text("up", y=40)),
        fonts=(entry("body", size=12),),
        data={"logo.png": SEAL},
    )
    before = copy.deepcopy([one, two])
    joined = join([one, two])
    assert [one, two] == before
    assert joined.data is not one.data
    joined.data["extra"] = b""
    joined.group_runs["extra"] = 1
    assert [one, two] == before


# -- fonts ------------------------------------------------------------


def test_a_font_two_printouts_share_is_kept_once() -> None:
    joined = join([document(text("a")), document(text("b"))])
    assert joined.fonts == (entry("body"),)
    assert fonts_of(joined) == [["body"], ["body"]]


def test_a_font_a_later_printout_gives_another_entry_is_renamed() -> None:
    one = document(text("a"))
    two = document(text("b"), fonts=(entry("body", size=12),))
    joined = join([one, two])
    assert joined.fonts == (entry("body"), entry("body-2", size=12))
    assert fonts_of(joined) == [["body"], ["body-2"]]
    assert check(joined) == []


def test_a_font_of_another_name_is_never_merged_however_alike() -> None:
    one = document(text("a"))
    two = document(text("b", "copy"), fonts=(entry("copy"),))
    joined = join([one, two])
    assert joined.fonts == (entry("body"), entry("copy"))
    assert fonts_of(joined) == [["body"], ["copy"]]


def test_a_suffix_steps_around_the_later_printouts_own_names() -> None:
    one = document(text("a"))
    two = document(
        text("b"),
        text("c", "body-2", y=20),
        fonts=(entry("body", size=12), entry("body-2", size=14)),
    )
    joined = join([one, two])
    assert sorted(joined.fonts, key=lambda one: one.name) == [
        entry("body"),
        entry("body-2", size=14),
        entry("body-3", size=12),
    ]
    assert fonts_of(joined) == [["body"], ["body-3", "body-2"]]


def test_a_suffix_steps_around_the_names_the_document_holds() -> None:
    one = document(
        text("a"),
        text("b", "body-2", y=20),
        fonts=(entry("body"), entry("body-2", size=12)),
    )
    two = document(text("c"), fonts=(entry("body", size=14),))
    joined = join([one, two])
    assert joined.fonts == (*one.fonts, entry("body-3", size=14))
    assert fonts_of(joined) == [["body", "body-2"], ["body-3"]]


def test_a_suffixed_font_may_be_an_entry_the_document_holds() -> None:
    one = document(
        text("a"),
        text("b", "body-2", y=20),
        fonts=(entry("body"), entry("body-2", size=12)),
    )
    two = document(text("c"), fonts=(entry("body", size=12),))
    joined = join([one, two])
    assert joined.fonts == one.fonts
    assert fonts_of(joined) == [["body", "body-2"], ["body-2"]]


def test_a_glyph_warning_names_its_font_by_the_new_name() -> None:
    declared = BuildWarning("font", 'font "body" declares bold', node="report")
    one = document(text("a"))
    two = replace(
        document(
            text("b"),
            text("c", "bold", y=20),
            fonts=(entry("body", size=12), entry("bold")),
        ),
        warnings=(
            missing_glyph("body", "中", "report > layout", 2),
            missing_glyph("bold", "中"),
            declared,
        ),
    )
    joined = join([one, two])
    assert joined.warnings == (
        missing_glyph("body-2", "中", "report > layout", 2),
        missing_glyph("bold", "中"),
        declared,
    )


def test_a_glyph_warning_two_printouts_raise_is_kept_once() -> None:
    one = replace(
        document(text("a")),
        warnings=(missing_glyph("body", "中", "report > layout", 1),),
    )
    joined = join([one, one])
    assert joined.warnings == one.warnings


def test_a_glyph_warning_of_a_font_renamed_onto_one_is_kept_once() -> None:
    one = replace(
        document(
            text("a"),
            text("b", "body-2", y=20),
            fonts=(entry("body"), entry("body-2", size=12)),
        ),
        warnings=(missing_glyph("body-2", "中", "report > layout", 1),),
    )
    two = replace(
        document(
            text("c"),
            text("d", "body-2", y=20),
            fonts=(entry("body", size=12), entry("body-2", size=12)),
        ),
        warnings=(
            missing_glyph("body", "中", "report > detail", 3),
            missing_glyph("body", "丁", "report > detail", 4),
            missing_glyph("body-2", "中", "report > detail", 5),
        ),
    )
    joined = join([one, two])
    assert joined.fonts == one.fonts
    assert fonts_of(joined) == [["body", "body-2"], ["body-2", "body-2"]]
    assert joined.warnings == (
        missing_glyph("body-2", "中", "report > layout", 1),
        missing_glyph("body-2", "丁", "report > detail", 4),
    )
    assert check(joined) == []


# -- data -------------------------------------------------------------


def test_a_data_entry_two_printouts_share_is_kept_once() -> None:
    one = document(image("logo.png"), data={"logo.png": LOGO})
    joined = join([one, one])
    assert joined.data == {"logo.png": LOGO}
    assert data_of(joined) == [["logo.png"], ["logo.png"]]


def test_a_data_entry_a_later_printout_gives_other_bytes_is_renamed() -> None:
    one = document(image("logo.png"), data={"logo.png": LOGO})
    two = document(image("logo.png"), data={"logo.png": SEAL})
    joined = join([one, two])
    assert joined.data == {"logo.png": LOGO, "logo.png-2": SEAL}
    assert data_of(joined) == [["logo.png"], ["logo.png-2"]]
    assert check(joined) == []


def test_data_entries_are_shared_on_their_content() -> None:
    one = document(image("logo.png"), data={"logo.png": LOGO})
    two = document(image("seal"), data={"seal": LOGO})
    joined = join([one, two])
    assert joined.data == {"logo.png": LOGO}
    assert data_of(joined) == [["logo.png"], ["logo.png"]]


def test_a_data_entry_takes_the_name_its_content_has() -> None:
    one = document(
        image("logo.png"), image("seal"), data={"logo.png": LOGO, "seal": SEAL}
    )
    two = document(
        image("logo.png"),
        image("other"),
        data={"logo.png": SEAL, "other": LOGO},
    )
    joined = join([one, two])
    assert joined.data == {"logo.png": LOGO, "seal": SEAL}
    assert data_of(joined) == [["logo.png", "seal"], ["seal", "logo.png"]]


def test_text_and_bytes_are_different_entries_whatever_they_spell() -> None:
    one = document(image("note"), data={"note": "abc"})
    two = document(image("note"), data={"note": b"abc"})
    joined = join([one, two])
    assert joined.data == {"note": "abc", "note-2": b"abc"}
    assert data_of(joined) == [["note"], ["note-2"]]


def test_a_font_read_from_a_renamed_data_entry_names_it() -> None:
    one = document(
        text("a", "embedded"),
        fonts=(entry("embedded", data="face"),),
        data={"face": b"one"},
    )
    two = document(
        text("b", "embedded"),
        fonts=(entry("embedded", data="face"),),
        data={"face": b"two"},
    )
    joined = join([one, two])
    assert joined.data == {"face": b"one", "face-2": b"two"}
    assert joined.fonts == (
        entry("embedded", data="face"),
        entry("embedded-2", data="face-2"),
    )
    assert fonts_of(joined) == [["embedded"], ["embedded-2"]]
    assert check(joined) == []


def test_a_font_whose_data_is_shared_is_the_same_entry() -> None:
    one = document(
        text("a", "embedded"),
        fonts=(entry("embedded", data="first"),),
        data={"first": b"one"},
    )
    two = document(
        text("b", "embedded"),
        fonts=(entry("embedded", data="second"),),
        data={"second": b"one"},
    )
    joined = join([one, two])
    assert joined.data == {"first": b"one"}
    assert joined.fonts == (entry("embedded", data="first"),)
    assert fonts_of(joined) == [["embedded"], ["embedded"]]


# -- outline names ----------------------------------------------------


def test_an_outline_name_a_later_printout_uses_again_is_renamed() -> None:
    one = document(outline("top"), link("top", text("up", y=40)))
    joined = join([one, one])
    assert names_of(joined) == [["top", "top"], ["top-2", "top-2"]]
    assert check(joined) == []


def test_an_outline_name_steps_around_the_later_printouts_own_names() -> None:
    one = document(outline("top"), link("top", text("up", y=40)))
    two = document(
        outline("top"),
        outline("top-2"),
        link("top", text("up", y=40)),
        link("top-2", text("down", y=40)),
    )
    joined = join([one, two])
    assert names_of(joined) == [
        ["top", "top"],
        ["top-3", "top-2", "top-3", "top-2"],
    ]


def test_marks_inside_an_xref_are_renamed_too() -> None:
    one = document(outline("top"), link("top", text("up", y=40)))
    inner = link("top", text("up", y=40))
    two = document(
        outline("top"),
        link("https://example.com/", inner, kind="url"),
        fonts=(entry("body", size=12),),
    )
    joined = join([one, two])
    assert names_of(joined) == [
        ["top", "top"],
        ["top-2", "https://example.com/", "top-2"],
    ]
    assert fonts_of(joined) == [["body"], ["body-2"]]
    assert check(joined) == []


def test_a_url_keeps_its_target_whatever_it_spells() -> None:
    one = document(outline("top"), link("top", text("up", y=40)))
    two = document(outline("top"), link("top", text("up", y=40), kind="url"))
    joined = join([one, two])
    assert names_of(joined) == [["top", "top"], ["top-2", "top"]]


# -- three printouts --------------------------------------------------


def section(size: int, logo: bytes) -> Printout:
    """Return a printout with a font, an image, and an outline entry."""
    return document(
        text("a"),
        image("logo.png"),
        outline("top"),
        link("top", text("up", y=40)),
        fonts=(entry("body", size=size),),
        data={"logo.png": logo},
    )


def test_a_third_printout_steps_past_the_names_the_second_one_took() -> None:
    third = b"third bytes"
    joined = join([section(10, LOGO), section(12, SEAL), section(14, third)])
    assert joined.fonts == (
        entry("body"),
        entry("body-2", size=12),
        entry("body-3", size=14),
    )
    assert joined.data == {
        "logo.png": LOGO,
        "logo.png-2": SEAL,
        "logo.png-3": third,
    }
    assert fonts_of(joined) == [
        ["body", "body"],
        ["body-2", "body-2"],
        ["body-3", "body-3"],
    ]
    assert data_of(joined) == [["logo.png"], ["logo.png-2"], ["logo.png-3"]]
    assert names_of(joined) == [
        ["top", "top"],
        ["top-2", "top-2"],
        ["top-3", "top-3"],
    ]
    assert check(joined) == []


def test_a_third_printout_shares_the_entries_the_second_one_renamed() -> None:
    joined = join([section(10, LOGO), section(12, SEAL), section(12, SEAL)])
    assert joined.fonts == (entry("body"), entry("body-2", size=12))
    assert joined.data == {"logo.png": LOGO, "logo.png-2": SEAL}
    assert fonts_of(joined)[2] == ["body-2", "body-2"]
    assert data_of(joined)[2] == ["logo.png-2"]
    assert names_of(joined)[2] == ["top-3", "top-3"]
    assert check(joined) == []


# -- printouts a build made -------------------------------------------

TEMPLATE = """
report name="NAME" {
  font "body" file="FACE" size=SIZE
  records {
    member "a" type="int"
  }
  layout width=200 height=100 leftmargin=5 rightmargin=5 topmargin=5 \\
         bottommargin=5 {
    style font="body" color="black"
    title height=20 {
      outline title="'NAME'" name="'top'"
      image file="logo.png" left=0 top=0 width=10 height=10
      field text="中" left=20 top=0 width=20 height=10
    }
    group "a" expr="a" {
      detail height=10 {
        field expr="'%d' % a" left=0 top=0 width=50 height=10
      }
    }
    summary height=10 {
      xref type="outline" target="'top'" left=0 top=0 width=20 height=10 {
        field text="up" left=0 top=0 width=20 height=10
      }
    }
  }
}
"""


def built(
    folder: Path,
    name: str,
    size: int,
    colour: tuple[int, int, int],
) -> Printout:
    """Build a printout whose font and image are its own.

    Args:
        folder: Where its template and image go.
        name: The report's name.
        size: Its font's size.
        colour: Its image's one colour.

    """
    folder.mkdir()
    buffer = io.BytesIO()
    Picture.new("RGB", (4, 4), colour).save(buffer, format="PNG")
    (folder / "logo.png").write_bytes(buffer.getvalue())
    template = folder / "report.kdl"
    spelled = (
        TEMPLATE.replace("NAME", name)
        .replace("FACE", REGULAR.as_posix())
        .replace("SIZE", str(size))
    )
    template.write_bytes(spelled.encode("utf-8"))
    options = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    return build_records(template, [{"a": 1}, {"a": 2}], options).printout


def test_printouts_a_build_made_join_into_one_the_renderer_takes(
    tmp_path: Path,
) -> None:
    one = built(tmp_path / "one", "One", 8, (200, 0, 0))
    two = built(tmp_path / "two", "Two", 9, (0, 0, 200))
    joined = join([one, two])
    assert check(joined) == []
    assert [one.name for one in joined.fonts] == ["body", "body-2"]
    assert sorted(joined.data) == ["logo.png", "logo.png-2"]
    assert [set(fonts) for fonts in fonts_of(joined)] == [{"body"}, {"body-2"}]
    assert data_of(joined) == [["logo.png"], ["logo.png-2"]]
    assert names_of(joined) == [["top", "top"], ["top-2", "top-2"]]
    assert [one.message for one in joined.warnings] == [
        missing_glyph("body", "中").message,
        missing_glyph("body-2", "中").message,
    ]
    assert joined.group_runs == {"a": 4}
    assert joined.group_keys == {"a": 4}
    check_pdf(render(joined))
