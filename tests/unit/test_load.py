"""Reading a KDL document into the template model."""

from __future__ import annotations

import base64
import zlib
from pathlib import Path

import pytest

from sr.errors import TemplateError
from sr.template import Options, load, load_text
from sr.template.load import Loaded, elements_of, sections_of
from sr.template.model import Field, Image, Line, Rectangle, Section, Xref

FONT = Path(__file__).resolve().parents[2] / "example" / "fonts" / "Go-Regular.ttf"

SKELETON = """
report name="probe" {{
  {declarations}
  font "body" file="{font}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    {layout}
    detail height=20 {{
      {detail}
    }}
  }}
}}
"""


def built(
    detail: str = 'field text="x"',
    options: Options | None = None,
    **parts: str,
) -> Loaded:
    """Load a template built round one detail band.

    Args:
        detail: What goes in the detail band.
        options: What to ask of the load; the defaults otherwise.
        **parts: ``declarations`` above the layout, ``layout`` inside it.

    """
    text = SKELETON.format(
        font=FONT.as_posix(),
        declarations=parts.get("declarations", ""),
        layout=parts.get("layout", ""),
        detail=detail,
    )
    return load_text(text, file="probe.kdl", options=options)


def joined(loaded: Loaded) -> str:
    """Return every error of a load, one per line, for a failed assertion.

    Args:
        loaded: What the load produced.

    """
    return "\n".join(str(one) for one in loaded.errors)


def band(loaded: Loaded) -> Section:
    """Return the detail band of a template built by :func:`built`.

    Args:
        loaded: What the load produced.

    """
    assert loaded.report is not None
    assert loaded.report.layout is not None
    assert loaded.report.layout.detail is not None
    return loaded.report.layout.detail


# -- ordering ---------------------------------------------------------


def test_elements_keep_document_order_because_that_is_paint_order() -> None:
    loaded = built(
        detail="""
        rectangle
        field text="on top"
        line width=1
        """
    )
    detail = band(loaded)
    assert [type(one) for one in detail.elements] == [Rectangle, Field, Line]


def test_subreports_are_ordered_by_seq_and_not_by_position() -> None:
    loaded = built(
        layout="""
        embedded "a" { detail height=5 { field text="a" } }
        embedded "b" { detail height=5 { field text="b" } }
        """,
        detail="""
        field text="x"
        subreport embedded="a" seq=5 data="[]"
        subreport embedded="b" seq=-1 data="[]"
        """,
    )
    assert [one.seq for one in band(loaded).subreports] == [-1, 5]


def test_a_tie_in_seq_breaks_on_document_order() -> None:
    loaded = built(
        layout="""
        embedded "first" { detail height=5 { field text="a" } }
        embedded "second" { detail height=5 { field text="b" } }
        """,
        detail="""
        field text="x"
        subreport embedded="first" seq=0 data="[]"
        subreport embedded="second" seq=0 data="[]"
        """,
    )
    assert [one.embedded for one in band(loaded).subreports] == ["first", "second"]
    assert [one.order for one in band(loaded).subreports] == [0, 1]


def test_an_xref_holds_its_own_elements_and_the_band_sees_them() -> None:
    loaded = built(
        detail="""
        xref type="url" target="'https://example.invalid/'" {
          field text="inside"
          rectangle
        }
        """
    )
    detail = band(loaded)
    assert [type(one) for one in detail.elements] == [Xref]
    assert [type(one) for one in elements_of(detail)] == [Field, Rectangle]


# -- geometry ---------------------------------------------------------


def test_width_on_a_line_is_the_pen_and_not_the_box() -> None:
    loaded = built(detail="line width=2 left=0 right=0 height=0")
    line = band(loaded).elements[0]
    assert isinstance(line, Line)
    assert line.stroke == 2
    assert line.box.across.size is None
    assert (line.box.across.start, line.box.across.end) == (0.0, 0.0)


def test_width_on_a_rectangle_is_the_pen_too() -> None:
    loaded = built(detail="rectangle width=1")
    shape = band(loaded).elements[0]
    assert isinstance(shape, Rectangle)
    assert shape.stroke == 1
    assert shape.box.across.size is None


def test_width_on_a_field_is_the_box() -> None:
    loaded = built(detail='field text="x" width=30')
    assert band(loaded).elements[0].box.across.size == 30


def test_x_and_y_are_the_other_spelling_of_left_and_top() -> None:
    loaded = built(detail='field text="x" x=5 y=7 width=10 height=8')
    box = band(loaded).elements[0].box
    assert (box.across.start, box.down.start) == (5, 7)


def test_a_dimension_reaches_the_model_in_points() -> None:
    loaded = built(detail='field text="x" left="12mm" width="1in"')
    box = band(loaded).elements[0].box
    assert (box.across.start, box.across.size) == (34.016, 72)


# -- band height ------------------------------------------------------


def test_a_band_that_says_nothing_has_no_declared_height() -> None:
    loaded = load_text(
        SKELETON.format(
            font=FONT.as_posix(), declarations="", layout="", detail='field text="x"'
        ).replace("detail height=20", "detail"),
        file="probe.kdl",
    )
    assert band(loaded).height is None


def test_auto_is_the_same_as_saying_nothing() -> None:
    loaded = load_text(
        SKELETON.format(
            font=FONT.as_posix(), declarations="", layout="", detail='field text="x"'
        ).replace("detail height=20", 'detail height="auto"'),
        file="probe.kdl",
    )
    assert band(loaded).height is None


def test_a_declared_zero_is_not_the_same_as_auto() -> None:
    loaded = load_text(
        SKELETON.format(
            font=FONT.as_posix(), declarations="", layout="", detail='field text="x"'
        ).replace("detail height=20", "detail height=0"),
        file="probe.kdl",
    )
    assert band(loaded).height == 0.0


ZERO = """
report name="zero" {{
  font "body" file="{font}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    group "gg" expr="1" minrows=0 mintailrows=0 {{
      detail height=20 split=#true orphans=0 widows=0 {{
        field text="x" format=""
      }}
    }}
  }}
}}
"""


def test_a_declared_zero_count_is_not_the_default() -> None:
    # `minrows=0` is a group title that may sit alone at the foot of a
    # frame, which is not what `minrows=1` means.  These reach pagination,
    # so reading one and then dropping it for the default would change
    # where the breaks fall rather than what a report prints.
    loaded = load_text(ZERO.format(font=FONT.as_posix()), file="probe.kdl")
    assert loaded.ok, joined(loaded)
    assert loaded.report is not None
    assert loaded.report.layout is not None
    group = loaded.report.layout.group
    assert group is not None
    assert (group.minrows, group.mintailrows) == (0, 0)
    detail = group.detail
    assert detail is not None
    assert (detail.orphans, detail.widows) == (0, 0)
    printed = detail.elements[0]
    assert isinstance(printed, Field)
    assert printed.format == ""


# -- blobs ------------------------------------------------------------


def test_a_base64_blob_is_decoded_across_the_lines_it_was_written_on() -> None:
    packed = base64.b64encode(b"the larch").decode("ascii")
    # A long blob is written as a multi-line string, so the decoder
    # meets the line breaks the template laid the base64 out on.
    loaded = built(
        declarations=f'''
        data "blob" encoding="base64" {{
          content """
            {packed[:4]}
            {packed[4:]}
            """
        }}
        '''
    )
    assert loaded.report is not None
    assert loaded.report.data[0].content == b"the larch"


def test_a_compressed_blob_is_decompressed() -> None:
    packed = base64.b64encode(zlib.compress(b"the larch")).decode("ascii")
    loaded = built(
        declarations=f"""
        data "blob" encoding="base64" compress="zlib" {{
          content "{packed}"
        }}
        """
    )
    assert loaded.report is not None
    assert loaded.report.data[0].content == b"the larch"


def test_a_blob_with_no_encoding_is_the_text_as_utf_8() -> None:
    loaded = built(declarations='data "blob" { content "Šķūnis" }')
    assert loaded.report is not None
    assert loaded.report.data[0].content == "Šķūnis".encode()


def test_a_corrupt_blob_is_reported_rather_than_salvaged() -> None:
    loaded = built(
        declarations='data "blob" encoding="base64" { content "not base64!!" }'
    )
    assert any("not base64" in str(one) for one in loaded.errors)


# -- embedded layouts -------------------------------------------------


def test_an_embedded_name_resolves_to_a_qualified_name() -> None:
    loaded = built(
        layout="""
        embedded "lines" {
          detail height=5 { field text="a" }
        }
        """,
        detail="""
        field text="x"
        subreport embedded="lines" seq=1 data="[]"
        """,
    )
    assert band(loaded).subreports[0].scope == ("lines",)
    assert loaded.report is not None
    assert ("lines",) in loaded.report.layouts


def test_a_layout_may_name_itself_so_that_it_can_walk_a_tree() -> None:
    loaded = built(
        layout="""
        embedded "node" {
          detail height=5 {
            field text="a"
            subreport embedded="node" seq=1 data="[]"
          }
        }
        """,
        detail='field text="x"',
    )
    assert loaded.report is not None
    inner = loaded.report.layouts[("node",)]
    assert inner.detail is not None
    assert inner.detail.subreports[0].scope == ("node",)


def test_a_nested_layout_is_private_to_its_parent() -> None:
    loaded = built(
        layout="""
        embedded "outer" {
          embedded "inner" {
            detail height=5 { field text="a" }
          }
          detail height=5 {
            field text="b"
            subreport embedded="inner" seq=1 data="[]"
          }
        }
        """,
        detail="""
        field text="x"
        subreport embedded="inner" seq=1 data="[]"
        """,
    )
    assert loaded.report is not None
    assert ("outer", "inner") in loaded.report.layouts
    inner = loaded.report.layouts[("outer",)]
    assert inner.detail is not None
    assert inner.detail.subreports[0].scope == ("outer", "inner")
    assert any("no embedded layout named" in str(one) for one in loaded.errors)


# -- referenced templates ---------------------------------------------


def test_a_template_named_twice_is_read_once(tmp_path: Path) -> None:
    inner = tmp_path / "inner.kdl"
    inner.write_text(
        f"""
report name="inner" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{ field text="y" }}
  }}
}}
""",
        encoding="utf-8",
    )
    host = tmp_path / "host.kdl"
    host.write_text(
        f"""
report name="host" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    title height=10 {{
      field text="t"
      subreport template="inner.kdl" seq=1 data="[]"
    }}
    detail height=10 {{
      field text="x"
      subreport template="inner.kdl" seq=1 data="[]"
    }}
  }}
}}
""",
        encoding="utf-8",
    )
    loaded = load(host)
    assert loaded.ok, "\n".join(str(one) for one in loaded.errors)
    assert loaded.report is not None
    found = [
        one.report for band in sections_of(loaded.report) for one in band.subreports
    ]
    assert len(found) == 2
    assert found[0] is found[1]


def test_a_cycle_back_to_the_first_template_reads_it_once(tmp_path: Path) -> None:
    # The outermost file joins the stack like any other, so the cycle is
    # closed at the reference and the first template is not read a second
    # time.  Read twice, it would say everything it has to say twice.
    inner = tmp_path / "inner.kdl"
    inner.write_text(
        f"""
report name="inner" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{
      field text="y"
      subreport template="host.kdl" seq=1 data="[]"
    }}
  }}
}}
""",
        encoding="utf-8",
    )
    host = tmp_path / "host.kdl"
    host.write_text(
        f"""
report name="host" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{
      field text="x" sprocket=1
      subreport template="inner.kdl" seq=1 data="[]"
    }}
  }}
}}
""",
        encoding="utf-8",
    )
    loaded = load(host)
    said = joined(loaded)
    assert said.count("reaches the template it came from") == 1, said
    assert len(loaded.warnings) == 1, "\n".join(str(one) for one in loaded.warnings)


def test_basedir_moves_where_a_relative_path_resolves(tmp_path: Path) -> None:
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "inner.kdl").write_text(
        f"""
report name="inner" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{ field text="y" }}
  }}
}}
""",
        encoding="utf-8",
    )
    host = tmp_path / "host.kdl"
    host.write_text(
        f"""
report name="host" basedir="shared" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{
      field text="x"
      subreport template="inner.kdl" seq=1 data="[]"
    }}
  }}
}}
""",
        encoding="utf-8",
    )
    loaded = load(host)
    assert loaded.ok, "\n".join(str(one) for one in loaded.errors)
    assert loaded.report is not None
    assert loaded.report.basedir == (tmp_path / "shared").resolve()


# -- a path no file system allows -------------------------------------
#
# Python refuses a path holding a NUL with a ValueError, not the OSError
# every other path that will not open gives.  So the loader refuses one,
# where the error can name the node and the property that wrote it.
# That is the one error: the node still wrote the property,
# so it is not also said to name no file at all.

# How KDL spells a NUL: a backslash, then `u{0}`.  A NUL written
# as itself is a parse error, so this is how a value comes to hold one.
KDL_NUL = chr(92) + "u{0}"


def the_one_error(loaded: Loaded) -> tuple[str, str | None]:
    """Return the node and property of a load's one error, a NUL's.

    Args:
        loaded: What the load produced.

    """
    assert len(loaded.errors) == 1, joined(loaded)
    (error,) = loaded.errors
    assert error.message == "a path cannot hold a NUL character"
    return str(error.location.path), error.location.prop


def test_a_nul_in_a_font_file_is_an_error_naming_the_font() -> None:
    text = SKELETON.format(
        font=FONT.as_posix() + KDL_NUL,
        declarations="",
        layout="",
        detail='field text="x"',
    )
    loaded = load_text(text, file="probe.kdl")
    assert the_one_error(loaded) == ('report > font "body"', "file")


def test_a_nul_in_an_image_file_is_an_error_naming_the_image() -> None:
    # embed=#false asks for a file as well, and is not refused either.
    image = f'image file="logo{KDL_NUL}.png" embed=#false width=9 height=9'
    loaded = built(detail=image)
    path = "report > layout > detail > image"
    assert the_one_error(loaded) == (path, "file")


def test_a_nul_in_a_subreport_template_is_refused_before_it_is_read() -> None:
    """The template is read while the host loads, so this crashed the load."""
    subreport = f'subreport template="inner{KDL_NUL}.kdl" seq=1 data="[]"'
    loaded = built(detail=f'field text="x"\n{subreport}')
    path = "report > layout > detail > subreport"
    assert the_one_error(loaded) == (path, "template")


def test_a_nul_in_basedir_is_an_error_naming_the_report() -> None:
    text = SKELETON.format(
        font=FONT.as_posix(),
        declarations="",
        layout="",
        detail='field text="x"',
    )
    written = f'name="probe" basedir="shared{KDL_NUL}"'
    text = text.replace('name="probe"', written)
    loaded = load_text(text, file="probe.kdl")
    assert the_one_error(loaded) == ("report", "basedir")


# -- what a load returns ----------------------------------------------


def test_a_file_that_is_not_there_is_a_diagnostic_and_not_a_traceback() -> None:
    loaded = load(Path("no", "such", "template.kdl"))
    assert loaded.report is None
    assert any("cannot read" in str(one) for one in loaded.errors)


def test_a_document_that_is_not_kdl_is_a_diagnostic() -> None:
    loaded = load_text("report {", file="probe.kdl")
    assert loaded.report is None
    assert any("parse error" in str(one) for one in loaded.errors)


def test_requiring_a_broken_template_raises_with_every_diagnostic() -> None:
    loaded = built(detail='field text="x" left=1 right=1 width=1')
    with pytest.raises(TemplateError) as refused:
        loaded.require()
    assert refused.value.diagnostics == loaded.errors


def test_a_good_template_is_returned_by_require() -> None:
    loaded = built()
    assert loaded.require() is loaded.report


def test_an_image_keeps_what_it_was_told_about_its_bytes() -> None:
    loaded = built(detail='image file="logo.png" scale="fill" width=10 height=10')
    picture = band(loaded).elements[0]
    assert isinstance(picture, Image)
    assert (picture.file, picture.scale, picture.embed) == ("logo.png", "fill", True)


# -- names the format does not define ---------------------------------
#
# doc/template.md#unknown-names.  The KDL layer decides what one costs;
# these are about the loader's part: reading `accept`, and carrying
# what the caller asked into every file the load touches.


def test_an_unknown_name_does_not_refuse_the_template() -> None:
    loaded = built(detail='field text="x" wobble=#true')
    assert loaded.ok
    assert any("unknown property `wobble`" in str(one) for one in loaded.warnings)


def test_an_accept_node_registers_a_name() -> None:
    loaded = built(declarations='accept "wobble"', detail='field text="x" wobble=#true')
    assert loaded.ok
    assert not loaded.warnings


def test_accept_nodes_add_up_rather_than_the_last_one_winning() -> None:
    loaded = built(
        declarations="""
        accept "wobble"
        accept "sprocket" "teeth"
        """,
        detail="""
        field text="x" wobble=#true
        sprocket teeth=1
        """,
    )
    assert loaded.ok
    assert not loaded.warnings


def test_a_name_the_caller_accepts_is_registered_too() -> None:
    loaded = built(
        detail='field text="x" wobble=#true',
        options=Options(accepted=frozenset({"wobble"})),
    )
    assert loaded.ok
    assert not loaded.warnings


def test_strict_names_makes_an_unknown_name_an_error() -> None:
    loaded = built(detail='field text="x" wobble=#true', options=Options(strict=True))
    assert not loaded.ok
    assert any("unknown property `wobble`" in str(one) for one in loaded.errors)


def test_a_near_miss_is_an_error_without_being_asked() -> None:
    loaded = built(detail='field text="x" printwhn="True"')
    assert not loaded.ok
    assert any("did you mean `printwhen`?" in str(one) for one in loaded.errors)


def test_nothing_inside_an_unknown_node_is_read() -> None:
    # One unknown node is one diagnostic, however much it contains: its
    # children and properties are part of what the format does not define.
    loaded = built(
        detail="""
        field text="x"
        sprocket teeth=1 {
          cog ratio=2 printwhn="True"
        }
        """
    )
    assert loaded.ok
    assert len(loaded.warnings) == 1


def test_an_accept_reaches_only_the_document_that_declares_it(tmp_path: Path) -> None:
    inner = tmp_path / "inner.kdl"
    inner.write_text(
        f"""
report name="inner" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{ field text="y" wobble=#true }}
  }}
}}
""",
        encoding="utf-8",
    )
    host = tmp_path / "host.kdl"
    host.write_text(
        f"""
report name="host" {{
  accept "wobble"
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{
      field text="x" wobble=#true
      subreport template="inner.kdl" seq=1 data="[]"
    }}
  }}
}}
""",
        encoding="utf-8",
    )
    loaded = load(host)
    assert loaded.ok, joined(loaded)
    said = [str(one) for one in loaded.warnings]
    assert len(said) == 1
    assert "inner.kdl" in said[0]


def test_what_the_caller_accepts_reaches_a_referenced_template(
    tmp_path: Path,
) -> None:
    inner = tmp_path / "inner.kdl"
    inner.write_text(
        f"""
report name="inner" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{ field text="y" wobble=#true }}
  }}
}}
""",
        encoding="utf-8",
    )
    host = tmp_path / "host.kdl"
    host.write_text(
        f"""
report name="host" {{
  font "body" file="{FONT.as_posix()}" size=10
  layout pagesize="A4" {{
    style font="body" color="black"
    detail height=10 {{
      field text="x"
      subreport template="inner.kdl" seq=1 data="[]"
    }}
  }}
}}
""",
        encoding="utf-8",
    )
    loaded = load(host, Options(accepted=frozenset({"wobble"})))
    assert loaded.ok, joined(loaded)
    assert not loaded.warnings


# -- date formats -------------------------------------------------------


def test_a_date_format_that_cannot_read_is_reported_once() -> None:
    """The default is not read with a format that cannot read it."""
    loaded = built(
        declarations='parameter "due" type="date" format="%d.%Q" default="31.12.2005"'
    )
    assert len(loaded.errors) == 1, joined(loaded)
    (error,) = loaded.errors
    assert error.message == "not a date format: unknown directive %Q in '%d.%Q'"
    assert (str(error.location.path), error.location.prop) == (
        'report > parameter "due"',
        "format",
    )


def test_a_member_s_date_format_is_checked_when_the_template_loads() -> None:
    loaded = built(declarations='records { member "at" type="datetime" format="%H%" }')
    assert len(loaded.errors) == 1, joined(loaded)
    assert loaded.errors[0].message == "not a date format: a trailing % in '%H%'"


def test_a_date_format_with_no_directive_is_refused_at_load() -> None:
    """A Go layout a template carries from before is one, and is said to be."""
    loaded = built(
        declarations='parameter "due" type="date" format="02.01.2006" '
        'default="31.12.2005"'
    )
    props = [one.location.prop for one in loaded.errors]
    assert props == ["format"], joined(loaded)
    assert loaded.errors[0].message.startswith(
        "not a date format: no directive in '02.01.2006'"
    )


def test_an_empty_date_format_is_none() -> None:
    """The value is RFC 3339, as it is with no format at all."""
    declared = 'parameter "due" type="date" format="" default="2005-12-31"'
    loaded = built(declarations=declared)
    assert loaded.ok, joined(loaded)


def test_a_format_on_a_type_that_is_not_a_date_is_reported_once() -> None:
    """The validator says the format is misplaced, and that is all."""
    loaded = built(declarations='parameter "count" type="int" format="%Q"')
    assert [one.message for one in loaded.errors] == [
        "format reads a date, and this parameter is a int"
    ]
