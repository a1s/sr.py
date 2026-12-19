# Template format

A **template** describes how to turn a sequence of data records into a paginated
document. It is a [KDL](https://kdl.dev) v2 document whose root node is `report`,
conventionally in a file with a `.kdl` extension.

Applying a template to data produces a **printout** —
see [printout.md](printout.md). The rules governing how bands are placed
and paginated are in [layout.md](layout.md). Expressions are specified in
[expressions.md](expressions.md).

## Contents

- [Document model](#document-model)
- [KDL conventions](#kdl-conventions)
- [Value types](#value-types)
- [Geometry](#geometry)
- [Ordering rules](#ordering-rules)
- [Element reference](#element-reference)
  - [`report`](#report)
  - [`accept`](#accept)
  - [`parameter`](#parameter)
  - [`records`](#records)
  - [Data input](#data-input)
  - [Records from the library](#records-from-the-library)
  - [Modules from the library](#modules-from-the-library)
  - [`variable`](#variable)
  - [`font`](#font)
  - [`data`](#data)
  - [`layout`](#layout)
  - [`style`](#style)
  - [`printwhen`](#printwhen)
  - [Content sources](#content-sources)
  - [`eject`](#eject)
  - [Sections: `title`, `summary`, `header`, `footer`, `detail`](#sections-title-summary-header-footer-detail)
  - [`columns`](#columns)
  - [`group`](#group)
  - [`field`](#field)
  - [`line`](#line)
  - [`rectangle`](#rectangle)
  - [`image`](#image)
  - [`barcode`](#barcode)
  - [`xref`](#xref)
  - [`outline`](#outline)
  - [`subreport`](#subreport)
  - [`arg`](#arg)
  - [`embedded`](#embedded)
- [Font resolution](#font-resolution)
- [Validation](#validation)

## Document model

A template has a declaration part and a layout part.

```
report
├── accept*           names this template carries on purpose
├── parameter*        values supplied by the caller
├── records?          declared types of the input record members
├── variable*         accumulators evaluated as data is consumed
├── font*             named font definitions
├── data*             named literal blobs (images, font files)
└── layout            page geometry, then the band tree
    ├── style*
    ├── embedded*     reusable sub-layouts for subreports
    ├── title?
    ├── summary?
    ├── header?
    ├── footer?
    ├── columns?
    └── group? | detail?
```

Exactly one of `group` or `detail` is required at each level that can hold them
(`layout`, `group`, `embedded`). Groups nest one level at a time; the innermost
level holds the `detail`.

**Sections** (also called bands) are `title`, `summary`, `header`, `footer`,
and `detail`. All five take the same set of children:

```
<section>
├── style*            conditional formatting, first match wins
├── eject*            forced page or column break, first match wins
├── outline*          document outline (bookmark) entry
├── field*            text
├── line*
├── rectangle*
├── image*
├── barcode*
├── xref*             a link, containing its own body elements
└── subreport*
```

`field`, `line`, `rectangle`, `image`, and `barcode` are collectively
**body elements**. They are the only nodes that put marks on the page.

## KDL conventions

The format uses a consistent subset of KDL:

- **A node's identity is a positional argument** where it has one:
  `font "body"`, `variable "total"`, `group "customer"`, `parameter "start"`.
  Everything else is a named property.
- **Booleans are `#true` and `#false`.**
- **Literal text content is the `text` property**, not a child node:
  `field text="Total:"`.
- **Long blobs use multi-line strings**, which dedent to the closing delimiter:

  ```kdl
  data "logo" encoding="base64" {
    content """
      iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8
      z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==
      """
  }
  ```

- **`/-` comments out the next node, or the next property.**
  Both are KDL v2; a v1 parser will not honour it on a property.

  ```kdl
  /-rectangle width=0 { box y=2 }          // the whole node
  field expr="amount" /-format="%.2f"      // just the property
  ```

### Parser requirements

The format uses KDL **v2** specifically: `#true` / `#false` / `#null`, raw
strings `#"…"#`, and triple-quoted multi-line strings. A v1 parser cannot
read it, and some v1 parsers accept v2 input without reading it correctly.

### Unknown names

A node or a property this format does not define is **accepted, not refused**.
It carries no meaning -- nothing reads it and it changes nothing about the
document around it -- so an engine meeting a template written for a newer,
an older or a different implementation reads the parts it knows and reports
the rest. What it reports depends on the name, and the first row that matches
wins:

| The name | |
|---|---|
| begins `x-`, in either case | accepted in silence |
| is named by [`accept`](#accept) or `--accept` | accepted in silence |
| is one edit from a name legal on that node | **an error** |
| anything else | accepted, with a warning |

A name is *one edit* from another when one insertion, one deletion, one
substitution, or one transposition of two adjacent characters turns the first
into the second, the two compared with upper case folded to lower. The
comparison is against the names legal **on that node** -- the properties
it takes, or, for a node, the children its parent accepts -- so `height=`
on a node that has no height is an ordinary unknown property rather than
a near miss.

An unknown node is reported once and then not read: its properties and its
children are part of the thing the format does not define, so nothing inside it
is examined and nothing inside it is reported. One unknown node yields one
diagnostic however much it contains.

A near miss is an error because `printwhn=` is a misspelling far more often than
it is an extension, and the cost of guessing wrong is silent rather than loud:
the element paints on every record instead of the ones `printwhen` would have
kept, and the page looks entirely plausible. Nothing in a template marks the
version of the format it was written against, so there is no way to tell a new
property from a mistyped one by inspection -- and a name close enough to be
a typo is therefore treated as one. A name that really is an extension says so,
by beginning `x-` or by appearing in `accept`.

`--strict-names` makes every unknown name an error, near miss or not.
An `x-` name and a registered name stay silent under it: each is already
a statement that the name is deliberate, which is the only question strictness
asks.

A warning reaches the [printout header](printout.md#header-line) as a warning
of kind `unknown`. A build also prints it on standard error, and
[`s-reports validate`](cli.md#sr-validate) lists it among its `warnings`.

## Value types

### Dimension

A length. Bare numbers are PostScript points (1/72 inch).
Quoted strings may carry a unit suffix:

| Suffix | Unit | Points per unit |
|---|---|---|
| `pt` | point, 1/72 in (the default) | 1 |
| `mil` | 1/1000 in | 0.072 |
| `mm` | millimetre | 72/25.4 |
| `cm` | centimetre | 72/2.54 |
| `in` | inch | 72 |

`width=35` and `width="35pt"` are identical.

A dimension is a KDL integer, a KDL number, or a string. A string is
whitespace, a number, whitespace, an optional suffix, whitespace --
so `"12mm"`, `"12 mm"` and `" 12mm "` are one value and `"1 2"` is an error.
The suffix is lower case: `"12MM"` does not name a unit, and no suffix at
all means points. An empty string, or one that is nothing but whitespace,
is an error of its own rather than a zero.

A **number** is

```
[+-]? ( digit+ [ "." digit* ] | "." digit+ ) [ ("e" | "E") [+-]? digit+ ]
```

over ASCII digits, where any run of digits may be broken by single
underscores: `1_000` is a thousand, while `_1`, `1_` and `1__0` are errors.
Nothing else is a number here.

Spelling the grammar out is deliberate. Host float parsers disagree at
the edges: Go's takes hexadecimal floats such as `0x1p-2`, Python's takes
`inf`, `nan` and non-ASCII digit scripts; and a template one engine reads
and the other refuses is a worse outcome than either rule on its own.

**A dimension is finite**, and that is judged on the points it resolves to
rather than on what was written, because there are three ways to reach an
infinity and only one of them is visible in the source text. A string may
overflow binary64: `"1e400"`. KDL v2 has `#inf`, `#-inf` and `#nan` as
number keywords, so `width=#inf` is a number the parser accepts. And the
rounding below multiplies by a thousand, so `1e308`, which is finite, is
not finite three decimal places later. All three are errors. None of them
may reach a coordinate: an infinity there propagates through a band
measurement into a page break, and surfaces as a printout that will not
serialize rather than as a template that was refused.

Conversion to points is `number × points-per-unit` in binary64, and
the result is rounded to 3 decimal places immediately, by the rule in
[layout.md](layout.md#coordinates-and-rounding). So `"12mm"` is 34.016 pt
and `"0.0005"` is 0.001 pt. The multiplication is by the single factor in
the table above rather than by a numerator and a denominator in turn; the
two associations differ in the last bit, and across the range a page spans
no value has been found where that difference survives the rounding.

Internally all dimensions are points, rounded to 3 decimal places after
every computation. Rounding is normative: it decides whether a box fits.

### Color

A string, in any of four spellings. Whitespace around it is ignored;
an empty string, or one that is nothing but whitespace, is an error.
A bare KDL integer is not a colour: the single-integer form is written
`color="16711935"`, quoted like the rest.

- **`"#RRGGBB"`** — exactly six hexadecimal digits, either case. `"#abc"` is
  not a short form and `"#aabbccdd"` is not an alpha channel; both are errors.
- **A name**, ASCII case-insensitive, from the table below.
- **Three comma-separated components**, whitespace around each ignored.
  If all three are integers they are channel values 0–255; otherwise all
  three are numbers in 0–1, scaled by `round_half_away_from_zero(value × 255)`.
  The reading is decided by the triple as a whole, so `"1,1,1"` is nearly
  black while `"0,1,0."` is green: one component is carrying a decimal point.
  A component outside its range is an error, as is one that is not a number
  at all, and so is any count but three.
- **A single integer**, red in bits 16–23, green in 8–15, blue in 0–7.
  Bits above 23 are ignored, so `"16777216"` is black. It must fit in 64 bits
  unsigned; a longer run of digits is an error rather than a wrapped value.

An **integer** here is ASCII digits with an optional leading sign and no
underscores, leading zeros allowed, so `"00255"` is 255. `"1_0"` is a number
but not an integer, which is why `"1_0,0,0"` takes the fraction reading and
is then out of range. The single-integer form takes no sign. A number is as
[Dimension](#dimension) spells it.

The 22 names:

| | | | | |
|---|---|---|---|---|
| `black` `#000000` | `silver` `#C0C0C0` | `gray` `#808080` | `white` `#FFFFFF` | `maroon` `#800000` |
| `red` `#FF0000` | `purple` `#800080` | `fuchsia` `#FF00FF` | `green` `#008000` | `lime` `#00FF00` |
| `olive` `#808000` | `yellow` `#FFFF00` | `navy` `#000080` | `blue` `#0000FF` | `teal` `#008080` |
| `aqua` `#00FFFF` | `cyan` `#00FFFF` | `darkgray` `#A9A9A9` | `lightgray` `#D3D3D3` | `magenta` `#FF00FF` |
| `orange` `#FFA500` | `pink` `#FFC0CB` | | | |

The first 16 are HTML 4.01. The other six are the CSS extended colours
of the same names, so `cyan` and `aqua` are one colour and `magenta` and
`fuchsia` are another. There is no `grey`. The list is closed, and a second
spelling is worth less than the portability it costs: a template that writes
one an engine does not have is a template that stops moving between them.

The canonical form, and what appears in a printout, is always `"#RRGGBB"`,
upper case.

### Boolean

`#true` or `#false`.

### Integer

A KDL integer.

### Expression

A string holding a Starlark expression. See [expressions.md](expressions.md).
A string literal inside an expression needs its own quotes: `target="'top'"`,
not `target="top"`.

KDL reads its own escapes before Starlark reads any. In a quoted KDL string,
`\\` is one backslash, so each backslash the expression holds is written
twice: the expression `'C:\\data'` is `expr="'C:\\\\data'"`. A raw KDL
string reads no escapes, so the expression goes in as Starlark writes it:
`expr=#"'C:\\data'"#`. That is the easier spelling wherever an expression
holds a backslash. See [Literals](expressions.md#literals) for the escapes.

### Enumerations

| Type | Values |
|---|---|
| `align` (text) | `left` `center` `right` `justified` |
| `halign` | `left` `center` `right` |
| `valign` | `top` `center` `bottom` |
| `calc` | `count` `list` `set` `chain` `first` `last` `sum` `avg` `min` `max` `std` `var` |
| `iter` / `reset` | `report` `page` `column` `group` `detail` `item` |
| `eject type` | `page` `column` |
| `barcode type` | `Code128` `Code39` `Code93` `2of5i` `DataMatrix` `Aztec` `QR-L` `QR-M` `QR-Q` `QR-H` |
| `barcode charset` | `utf-8` `iso-8859-1` |
| `image scale` | `cut` `fill` `grow` |
| `xref type` | `outline` `url` |
| `dash` | `solid` `dot` `dash` `dashdot` |
| `encoding` | `base64` |
| `compress` | `zlib` `gzip` |

Page size names accepted by `layout pagesize=`, with the size each one names.
All are given portrait (width × height); `landscape=#true` swaps them.

ISO 216, in millimetres:

| | | | | |
|---|---|---|---|---|
| `A1` 594 × 841 | `A2` 420 × 594 | `A3` 297 × 420 | `A4` 210 × 297 | `A5` 148 × 210 |
| `A6` 105 × 148 | `B3` 353 × 500 | `B4` 250 × 353 | `B5` 176 × 250 | `B6` 125 × 176 |

North American, in inches:

| | | | |
|---|---|---|---|
| `Letter` 8.5 × 11 | `Legal` 8.5 × 14 | `Ledger` 11 × 17 | `Executive` 7.25 × 10.5 |
| `Statement` 5.5 × 8.5 | `Quatro` 8 × 10 | `Royal` 20 × 25 | `BusinessCard` 2.125 × 3.37 |

ISO 269 envelopes, in millimetres:

| | | | |
|---|---|---|---|
| `EnvelopeC3` 324 × 458 | `EnvelopeC4` 229 × 324 | `EnvelopeC5` 162 × 229 | `EnvelopeC6` 114 × 162 |
| `EnvelopeDL` 110 × 220 | `EnvelopeB4` 250 × 353 | `EnvelopeB5` 176 × 250 | |

North American envelopes, in inches:

| | | | |
|---|---|---|---|
| `Envelope#10` 4.125 × 9.5 | `EnvelopeA2` 4.375 × 5.75 | `EnvelopeA6` 4.75 × 6.5 | `EnvelopeA7` 5.25 × 7.25 |

Each size is stated in the unit its standard states it in, and reaches
points by the same conversion a [dimension](#dimension) goes through:
one multiplication by the unit's factor, rounded to 3 decimal places.
So `A4` is 595.276 × 841.89 pt and `Letter` is 612 × 792 pt exactly.
Writing the ISO sizes in inches instead would not give the same numbers,
which is why the unit is part of the table rather than a note under it.

`BusinessCard` is ISO 7810 ID-1, which the standard states on its side
as 85.60 × 53.98 mm. It is the one entry whose millimetres are the derived
form: portrait, 2.125 × 3.37 in is exact and 53.975 × 85.598 mm is what
those inches come to.

## Geometry

Every body element, every section, and every `xref` occupies a box
positioned within its container. The container is the section for a body
element, the frame for a section, and the `xref` for elements inside one.

### Position and size: any two of three

Horizontally: `left`, `right`, `width`. Vertically: `top`, `bottom`, `height`.
`right` and `bottom` are offsets measured **inward** from the container's far
edge. Specify any two per axis; the third is derived.

Missing values are filled in a fixed order — `left` then `right`, `top` then
`bottom` — until two of the three are known:

| Specified | Resolves as |
|---|---|
| nothing | `left=0 right=0` — the container's full width |
| `left` | `left`, `right=0` — extend to the container's right edge |
| `width` | `left=0`, `width` |
| `right` | `left=0`, `right` |
| any two | as given |
| all three | **error** |

Vertically the same, with `top`/`bottom`/`height`.

A size is never negative: a negative `width`, `height`, `maxwidth`,
or `maxheight` is a [validation](#validation) error, as is a negative
`height` on a section and a negative stroke `width` on a `line` or
a `rectangle`. An extent below zero describes no box, and what a
negative size might have been meant to do, reach past the container,
is what an offset is for.

A negative `right` or `bottom` means the box extends past the container
edge, and is legal -- for a container in the middle of the page that is
perfectly ordinary.  A mark that ends up outside the *page's* printable
area is an [overflow](layout.md#errors), judged on the final page
coordinates rather than on the declaration.

`x` and `y` are accepted as aliases for `left` and `top`.

`maxwidth` and `maxheight` clamp a resolved extent and are not part
of the two-of-three count:

```kdl
field left=10 right=10 maxwidth=50
```

A clamped box keeps its `left` or `top` edge, and gives way at the other end.
The exception is a box whose `left` or `top` the two-of-three rule *derived*,
from a `right` or `bottom` and a size: that box stays against the far edge
it was declared from and gives way at the near one. A value the fill order
supplied counts as given rather than derived, so `right=10 maxwidth=50`,
which the table resolves as `left=0 right=10`, is 50 wide at the left edge,
while `right=10 width=100 maxwidth=50` is 50 wide ending 10 from the right.

`maxheight` clamps a declared height and a height derived from the band alike.
On a `field` it clamps a stretched one too, and the lines beyond the clamped box
are dropped at a line boundary, exactly as they are for a field without
`stretch`. That holds for a stretch field sized from the band as well,
even where the band gave it less room than the clamp would have: a
`maxheight` is what says a stretched field may be cut. It does not
clamp a `grow` image, which is drawn at natural size: shrinking the box
would describe a mark that is not what gets drawn.

On a `barcode` the two clamp the box and never the symbol, whose size is
fixed by its modules. The symbol is placed in the clamped box by `halign`
and `valign`, overhangs it where it is larger, and `grow` expands it
only as far as the clamped box reaches; see
[a barcode in its box](layout.md#a-barcode-in-its-box).

### Section height

A section's `height` is a **minimum**. The band is as tall as the greater of that
value and the lowest mark it produces, so content that needs more room gets it
and the band grows. `height="auto"` is the default and means a minimum of zero —
purely content-determined.

That is why `stretch=#true` works inside a band with a declared height: a row
declared `height=12` stays 12 points tall until a wrapped field needs 24, and
then it is 24. To hold a band to a fixed size instead, leave `stretch` off —
a `field` without it truncates at a line boundary rather than growing.

Which elements contribute to the measured height, and which are left to fill
whatever height the others settle on, is in
[layout.md](layout.md#building-a-band).

An element's `bottom=0` is a different thing: it means extend to the container's
bottom edge.

### Alignment

`halign` and `valign` align an element's **content inside its box**,
once the content's natural size is known. They do not move the box.
The defaults are `halign="left"` and `valign="top"`.

For an `image` the content is the bitmap and for a `barcode` the symbol,
so `halign` and `valign` position it inside the resolved box.
That holds for content larger than the box as well: a symbol overhangs
the box on the side the alignment does not name, and an image under
`scale="cut"` is aligned and then clipped to the box, so the alignment
decides which of its pixels are kept. See
[an image in its box](layout.md#an-image-in-its-box).

An `xref` accepts both and they position nothing. What it holds is elements,
each placed by its own geometry inside the xref's box and aligned by its own
`halign` and `valign`, and there is no one natural size of theirs to move.
A run of content at one end of an xref is put there by the child's geometry:
`right=0 width="3cm"`, or no geometry and `align="right"` on a field.

A `field` is the case where the two properties meet. Its text mark carries
the **resolved box**, not a box shrunk to the widest line — that is what
lets `align="right"` right-align a number in a column, and it is the form
[printout.md](printout.md#text) shows. `align` positions each line within
that box, and adds `justified`. `halign` then has nothing else to act on
horizontally, so it **supplies the alignment when `align` was not written**:

```kdl
field halign="center" text="Sakila payment list"   // centred
field align="right" expr="amount" format="%.2f"    // right-aligned
field halign="center" align="left" text="…"        // left: align wins
```

`valign` is unaffected: it positions the wrapped text's height,
which is content-sized, within the box's height.

**Content taller than its box is placed by the same arithmetic**,
and the arithmetic goes negative: a line 12 pt tall in a box of 6 pt
sits 3 pt above the box under `valign="center"` and 6 pt above it
under `"bottom"`.  It is drawn there, outside the box and possibly
outside the band, and the band does not grow to hold it -- a band's
height comes from the boxes and the marks as
[layout.md](layout.md#the-bands-height-is-settled-twice) settles them,
and a mark that starts above its box only moves the top edge it draws from.
A mark that ends up outside the page's printable area is an
[overflow](layout.md#errors) like any other; one that merely leaves
its own box is not, because a box is a placement, not a clip.

This is worth knowing rather than worth relying on. A box too short
for the text it is given is usually a template to fix, and
`stretch=#true` is how a field says its height is the text's.

### Floating elements

`float=#true` on a body element means its vertical position is not fixed: it is
pushed down below whatever elements lie above it, after their actual heights are
known. Placement is by partial order, not declaration order — see
[layout.md](layout.md#floating-elements).

A floating element's height must come from the element: a declared `height`, or
content, which includes `stretch=#true` on a `field`. It cannot come from the
container, since a floating element's own top is not settled until the other
elements have been placed. In practice that rules out giving a floating element
`bottom` and nothing else. A floating element with neither a declared `height`
nor a content height is a [validation](#validation) error.

A floating element that declares a `bottom` is accepted whenever it has a
height of its own, whether that is a declared `height` or a content height:
`field bottom=0 height=12 float=#true` and `field top=3 bottom=0 stretch=#true
float=#true` both load. Declaring a `bottom` anchors an element to the band's
bottom edge, so neither floats; `float=#true` has no effect on them.
See [layout.md](layout.md#what-a-floating-element-may-be).

## Ordering rules

Node order is significant in three places. Reordering siblings changes output.

1. **Body elements paint in document order.** Later elements draw on top of
   earlier ones. A filled `rectangle` must precede the fields that sit on it.
2. **`style` matches first-win, property by property.** The walk starts at
   the element's own `style` nodes and continues outward: the section's own,
   then `columns`, then each enclosing `group`, then `layout`, each scope's
   nodes in document order. The first node whose `when` is true supplies
   `font`, `color`, and `bgcolor`, and a property it leaves unset comes
   from the next node whose `when` is true, which may be a later node
   of the same scope. See [layout.md](layout.md#building-a-band).
3. **`eject` selects first-win**, in document order: the first node whose
   `when` is true is selected and stops the search, even if its `require`
   then declines to eject. See [`eject`](#eject).

`outline` nodes resolve first-win too, so a section emits **at most one** outline
entry each time it prints. Several `outline` nodes in one section are alternatives
selected by `when`, not a list of entries. For a nested outline, nest the groups
that produce it.

`subreport` is ordered by its numeric `seq`, not by document position.
Negative `seq` runs before the section's own content, non-negative after.
Ties break on document order.

## Element reference

### `report`

Root node.

| Property | Type | Default |
|---|---|---|
| `name` | string | — |
| `description` | string | — |
| `version` | string | — |
| `author` | string | — |
| `basedir` | string | template's directory |

`basedir` is the base for resolving relative paths in `image file=`,
`font file=`, and `subreport template=`.  None of those paths, nor
`basedir` itself, may hold a NUL character, which no file system allows.
One that does is an error when the template is read.

Children: `accept*`, `parameter*`, `records?`, `variable*`, `font*`, `data*`,
`layout` (exactly one).

### `accept`

Names this template carries deliberately, so that [unknown
names](#unknown-names) among them are accepted in silence instead of
being warned about or, for a near miss, refused.

| Argument | Type |
|---|---|
| *names* | one or more strings |

```kdl
accept "wobble" "trapezoid"
```

The node takes no properties, may appear more than once, and the lists add up.

A registered name is accepted wherever it appears in the document, as a node
name or as a property name. There is deliberately no way to register one for
a single node: the list says that a name is meant, and a name is meant or it
is not. Registering a name the format already defines does nothing, and is not
an error.

The list belongs to the document that declares it. A `subreport template=` file
is its own document with its own `accept`, which is what lets a template be
read on its own terms wherever it is used. `--accept` on the command line adds
to the list of every template in a build, including those reached that way.

### `parameter`

A value supplied by the caller, available to expressions by name.

```kdl
parameter "period_start" type="date" default="2005-01-01"
parameter "period_end"   type="date"
parameter "min_amount"   type="decimal" default="0.00"
parameter "title_suffix" default="draft"
parameter "as_of"        type="datetime" defaultexpr="BUILD_TIME"
parameter "due"          type="date" format="%d.%m.%Y" default="31.12.2005"
```

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the name | required |
| `type` | `string` `int` `decimal` `float` `bool` `datetime` `date` `object` `list` | `string` |
| `default` | text, parsed per `type` | — |
| `defaultexpr` | expression | — |
| `format` | string, a [date format](expressions.md#date-formats) that reads `datetime` / `date` text | RFC 3339 |
| `prompt` | boolean | `#false` |

`type` gives the parameter's value type. Inside expressions the value has
that type, so a `date` parameter supports `.year` and `.unix` and a `decimal`
parameter stays exact in arithmetic.

At most one of `default` and `defaultexpr` may be given. A parameter with neither
is **required**: building without a value for it is an error naming the parameter.

- `default` is text in the same form the caller supplies on a command line,
  parsed per `type` — see [below](#parameter-values-as-text).
- `defaultexpr` is an expression, for a default that has to be computed.

Either is used only when the caller supplies no value.

`prompt` marks the parameter as one an interactive front end should ask about;
the engine ignores it.

#### Parameter values as text

A parameter value arriving as text is parsed according to `type`,
whether it comes from `--param NAME=VALUE`, from `default`,
or as a `str` from [the library](#parameter-values-from-the-library):

| `type` | Accepted text |
|---|---|
| `string` | any, verbatim |
| `int` | optional sign and decimal digits; arbitrary precision |
| `decimal` | optional sign, digits, optional `.` and fractional digits |
| `float` | as `decimal`, plus exponent notation, `inf`, `nan` |
| `bool` | `true` `false` `1` `0`, case-insensitive |
| `date` | RFC 3339 date, `2005-01-01`, or `format` if given |
| `datetime` | RFC 3339 timestamp, `2005-05-24T22:53:30Z`, the offset optional, or `format` if given |
| `object` | a JSON object |
| `list` | a JSON array |

`date` yields a time value with zero time of day.

A `datetime` that leaves the offset off, as `2005-05-24T22:53:30`,
is in UTC, so that the zone of the machine that runs the build decides
nothing. Text read by a `format` is read by its directives,
and a format that names no zone reads a time in UTC as well.
An empty `format` is none, and the text is RFC 3339.

Each byte of the text that is not part of a valid UTF-8 sequence reads
as U+FFFD, whatever the type, as it does everywhere a string is made;
see [strings](expressions.md#strings). A command line on Linux is bytes,
and can carry such a byte.

Text that does not parse is an error naming the parameter, its declared type, and
the offending text.

A `defaultexpr` result, and a subreport [`arg`](#arg) value, must match the
declared `type`; a mismatch is an error naming the parameter.

#### Parameter values from the library

A program that builds through `sr.api` gives the values in `Options.params`,
by name. A `str` there is text, and is parsed as a `--param` value is,
by `format` where the parameter has one. Any other value is the program's own,
and is read by the declared `type` as the value of a declared
[record member](#records-from-the-library) is. The Python types in that
section's table become the same values here, and the same coercion follows.
So a `date` parameter takes a `datetime.date` or a `datetime.datetime`,
a `decimal` parameter a `decimal.Decimal`, an `object` parameter a mapping
or another object with fields, and a `list` parameter a list or a tuple,
and no text is written for any of them:

```python
from datetime import date
from decimal import Decimal

from sr.api import Options

Options(params={"due": date(2026, 1, 2), "min_amount": Decimal("10.00")})
```

A `datetime.date` or a `datetime.datetime` is read without `format`.
It becomes a time, as it does in a record member: a `datetime.date`
is the start of its day in UTC. A `date` parameter then takes the start
of that time's day, in the time's own offset, so a `datetime` of
2 January, 23:30 at +02:00 is 2 January, 00:00 at +02:00.
A program then needs no format to supply a date, and a template may write
its `default` in a local format without breaking a build that gives
the parameter a `date`. Any other value is written as text first,
as it is in a record member, so a number in a `date` or `datetime` parameter
is read by `format`: with `format="%Y%m%d"`, `20260102` is 2 January 2026,
and with no `format` it is an error.

No parameter is `None`, and neither is an `enum.Enum` member whose value
is `None`. A record member may be `nullable`, but a parameter cannot,
and leaving the name out is how a caller takes the default. No parameter
is a `datetime.timedelta` either, since no parameter type is a duration.
A value that will not read as the declared type is an error naming
the parameter, as text that does not parse is.

### `records`

Declares the members of the input records and their types.

```kdl
records {
  member "customer_id"  type="int"
  member "amount"       type="decimal"
  member "rental_date"  type="datetime"
  member "return_date"  type="datetime" nullable=#true
  member "customer"     type="object"
  member "film"         type="object"
}
```

Each `member` node:

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the member name | required |
| `type` | `string` `int` `decimal` `float` `bool` `datetime` `date` `object` `list` | `string` |
| `nullable` | boolean | `#false` |
| `format` | string, a [date format](expressions.md#date-formats) that reads `datetime` / `date` | RFC 3339 |

Declared members are coerced once, at load, and are the names expressions may
reference as bare identifiers. A JSON string in a `date` or `datetime` member
is read as that type's [text](#parameter-values-as-text) is, by the member's
`format` where it has one, so a `datetime` may leave the offset off here too.

A member present in the data but not declared is not an error — data often carries
members a report does not use. It is not reachable as a bare name, but remains
reachable as `THIS["name"]`.

A JSON `null` in a member that is not `nullable` is an error naming the member
and the record index. In a `nullable` member it becomes `None`, which is
[false](expressions.md#truth-values).

`type="object"` and `type="list"` pass nested JSON through; their contents are
not declared and are reached by attribute or subscript. A `list` member is what
a [`subreport`](#subreport) runs over, and the subreport's own `records` is what
declares and coerces the elements — a raw JSON string `"4.25"` inside the list
becomes an exact decimal there, exactly as at report level. Without that
declaration the elements stay as JSON gives them, and `unit * qty` on two strings
is string repetition rather than arithmetic.

### Data input

Records come from JSON: either a single array document, or NDJSON with
one record per line. The JSON is UTF-8, whether it comes from a file or
from standard input. A byte that is not part of a valid UTF-8 sequence
reads as U+FFFD, one per byte, as it does everywhere a string is made.
Byte order marks at the start are skipped, as many as there are, since
Windows PowerShell 5.1 can pipe two. So are those at the start of each
NDJSON line, which is a JSON text of its own, so that files that each
open with one can be joined. Anywhere else outside a string, a byte
order mark is a stray character, and refused; inside a string it is
a character like any other. UTF-16, which Windows PowerShell 5.1 writes
for a `>`, is refused with a message that says so. A `\u` escape that
spells half a surrogate pair on its own reads as U+FFFD;
see [strings](expressions.md#strings). The engine buffers the whole
dataset: `DATA_COUNT`, report-scoped aggregates, and
[keep-together](layout.md#keeping-content-together) lookahead all
require the full sequence.

JSON is the command line's front end. The library also takes the records
as Python values, [without JSON](#records-from-the-library).

### Records from the library

`sr.api.build_records` takes the records from the program that calls it
rather than from JSON. A record is a Python value whose fields have names:

- a mapping, such as a `dict` or SQLAlchemy's `RowMapping`;
- a named tuple, read by its `_asdict`, which SQLAlchemy's `Row` has too;
- an object with `keys` and item access, such as `sqlite3.Row`;
- a dataclass, read by its fields; or
- any other object, read by its attributes.

The last two read the attributes an object holds, in its `__dict__` and
its slots, rather than ask it for each one. No property runs, and an ORM
entity loads nothing: it gives the columns it has loaded, and a relationship
that is not loaded is left out. They give only the names that do not start
with an underscore, which is where an object keeps its bookkeeping.

An object that holds no public attribute is not a record, and is an error
rather than an empty record: an ORM entity that a commit has expired is one.
Neither is a function, a method, a class, a module, or an exception,
which is more likely a value the program forgot to call than a record.
A plain tuple is not a record either, since its fields have no names.

The records themselves may come from any iterable, a query's result included,
and it is read once. Text, bytes, a mapping, and a set are refused,
since they iterate over characters, numbers, names, or in no order.

A field may hold what JSON can, and these Python types too,
which become values the engine computes with:

| Python | Becomes |
|---|---|
| `decimal.Decimal` | a decimal, exactly; a non-finite one is an error |
| `datetime.datetime` | a time |
| `datetime.date` | a time, the start of that day in UTC |
| `datetime.timedelta` | a duration |
| `uuid.UUID` | its text |
| an `enum.Enum` member | its value, converted in turn |
| a mapping, or an object as above | a record |
| a list or a tuple | a list |

A `datetime` with no zone is read in UTC, as
[text with no offset](#parameter-values-as-text) is,
so that the zone of the machine that runs the build decides nothing.
One whose instant in UTC falls outside the years 1 to 9999 is an error,
as it is in JSON: `datetime.max` with an offset west of UTC is one.
A `date` is the time that `"2005-05-24"` reads as in a `date` member.
A subclass of `str`, `int`, or `float` is read as the type itself,
and so is an integer or a binary float of another type,
such as numpy's `int64` and `float32`. A `Fraction` is an error,
since no float holds one exactly.

A record or a list nested in a field is converted the same way, so
an object a row refers to is a record, and a list of them is what
a [`subreport`](#subreport) runs over. They nest 100 deep at most.
Any other type is an error that names the record, the member,
and the type: bytes, a time of day, and a set are three.
So is a value that contains itself, which an ORM entity with
both ends of a relationship loaded can be. An error that the object
raises while its fields are read, as a driver's or an ORM's code can,
is reported with the record it was reading.

When the records are a list or a tuple, an object or a list that several
of them hold, such as one heading every record refers to, is converted
once for all of them, which saves time where it is large. Records from
any other iterable are converted one by one as it gives them, since
the program may change an object between them, as it does a buffer
it refills for each record.

A declared member is then coerced as the elements of a subreport's data
are, since its value is one the program computed rather than text. A value
is written as text and read by the declared type, except that a time in
a `date` or `datetime` member is kept, a `date` taking the start of its day,
and so are a record in an `object` member and a list in a `list` member.
A `string` member refuses a float, which has no one spelling as text.
An undeclared member keeps the type it arrived with, which JSON could not
have given it: a decimal stays exact, and a time stays a time. A duration
has no member type, so a `timedelta` goes in a member left undeclared,
and an expression reads it as `THIS["name"]`.

### Modules from the library

A program that loads a template through the library may give the load
modules of its own. Every expression of the template can then call
their functions and read their constants, as it does `math`'s:

```python
import decimal

from sr.api import build_records
from sr.template import Options, load

FACTORS = {"lb": decimal.Decimal("2.20462262")}


def convert(amount, unit):
    """Return a weight in kilograms in another unit."""
    return amount.value * FACTORS[unit]


modules = {"units": {"convert": convert, "KINDS": ("length", "mass")}}
loaded = load("shipment.kdl", Options(modules=modules))
result = build_records(loaded, rows)
```

```kdl
field expr="units.convert(weight, 'lb')" format="%.2f"
```

`Options.modules` maps each module's name to its members by name,
and a member is a function or a constant. `load`, `load_text`,
and `read` take the modules, and they reach every template the load
reads, including the ones a [`subreport template=`](#subreport)
pulls in. `sr.api.build` and `build_records` load a template given
as a path without modules, so a program that has some loads
the template first and builds what the load returned.
What a template sees of a module is
[expressions.md](expressions.md#application-modules).

**Names.** A module's name is an identifier that is not a Python
keyword, does not begin with `_`, and is not a name every expression
has already, such as `math`, `len`, or `PAGE_NUMBER`. A member's name
is an identifier that is not a keyword. A name that breaks a rule is
a `ValueError` from the load, and a name that is not a string,
or a module that is not a mapping, is a `TypeError`. Either is raised
before any file is read, since the mistake is the program's rather
than the template's. A `parameter` or `variable` named like a module,
or a group whose `_COUNT` or `_PAGE_NUMBER` name is a module's,
is a [validation](#validation) error instead, since that one names
the declaration in the template.

**Constants** are converted when the template loads, as
a [record's values](#records-from-the-library) are: a tuple becomes
a list, and a `decimal.Decimal` an exact decimal. One with no
counterpart, such as a set, is a `TypeError` from the load.
Every build of the loaded template reads what the constant became,
and changing the mapping after the load changes nothing.

**Functions** are called with the arguments as the engine holds them,
not converted to Python's types: an exact decimal is `sr.expr.Decimal`,
whose `value` is a `decimal.Decimal`, a time is `sr.expr.Time`,
a record is `sr.expr.Record`, and a module is `sr.expr.Namespace`.
A lambda the template passes may be called. A function gets only
the arguments the expression passes, and no other name the
expression could read. For the engine's own rules, `sr.expr`
exports `truthy`, `format_value`, `apply_format`, and `type_name`.

What a function returns is converted as a record's values are,
including what is inside the engine's own records and lists.
A function, a builtin, a module, a set, or bytes that the template
passed the function comes back as it was. A dict becomes a record,
as it does in a record's values, even one the template passed,
and so does a tuple become a list, except as a set's element
or a dict's key, where it stays a tuple, since a list could not be one.
A result with no counterpart is an error that names the function,
and so is an exception the function raises. Either stops the build
with an error naming the node, the property, and the record,
as for any expression that fails.

**A function must answer the same for the same arguments,
for the length of a build.** The engine cannot check this,
and it depends on it. A band is measured once when it fits,
and more than once when an eject intervenes or a group keeps rows
together ([Cost](layout.md#cost)), and a band measured again may use
what was found the first time rather than evaluate anything. A group's
key may be evaluated ahead of its record, to look ahead, and a field
with `evaltime` runs when its scope ends, not in the order of the records.
So a function may be called any number of times, including none,
and in any order. It must not read a clock, since `BUILD_TIME` is
the [one clock](expressions.md#determinism) a template has. It must
not count its calls or keep state between them. A lookup in a database
is safe only if the data do not change while the build runs: the safe
way is to read what the build needs first and look it up in memory.
Two builds of one loaded template call the functions again, and those
may answer differently in the second build.

**The template is not trusted with the program's code.** It can call
a function and read a constant, and nothing else: a function has no
attribute an expression can reach, and a result is converted before
the expression sees it, so no object of the program's enters it.
The function runs as ordinary Python with the program's rights,
and it should treat its arguments as input that a template's author
chose.

The command line gives a load no modules, since it would have to import
the program's code from a flag.

### `variable`

An accumulator updated as data is consumed.

```kdl
variable "total_amount"    expr="amount" calc="sum" reset="report"
variable "row_number"      expr="1"      calc="sum" reset="page"
variable "customer_amount" expr="amount" calc="sum" reset="group" resetgrp="customer"
```

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the name | required |
| `expr` | expression | required |
| `init` | expression | — |
| `calc` | calc enum | `first` |
| `iter` | iter enum | `detail` |
| `itergrp` | string, a group name | — |
| `reset` | iter enum | `report` |
| `resetgrp` | string, a group name | — |

`iter` says when `expr` is evaluated and folded into the accumulator; `reset` says
when the accumulator is cleared. When either is `group`, the corresponding
`itergrp` / `resetgrp` names which group. `init`, if present, seeds the
accumulator as its first value.

Full semantics are in [expressions.md](expressions.md#variables).

### `font`

A named font definition, referenced by `style font=`.

```kdl
font "body"  typeface="Helvetica" size=9
font "bold"  typeface="Helvetica" size=9 bold=#true
font "title" typeface="Times"     size=18
font "mono"  file="fonts/DejaVuSansMono.ttf" size=8
```

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the name | required |
| `typeface` | string | — |
| `file` | string, path to a TTF/OTF | — |
| `data` | string, a `data` node name | — |
| `size` | integer, points | required |
| `bold` | boolean | `#false` |
| `italic` | boolean | `#false` |
| `underline` | boolean | `#false` |

Exactly one of `typeface`, `file`, or `data` is required. `file` and `data`
name a font resource directly; `typeface` goes through
[font resolution](#font-resolution).

`bold` and `italic` select a face when resolving by `typeface`.

With `file` or `data` they usually select nothing, because a font file
usually holds one face and that face is what was named. A **collection** --
a `.ttc`, or an `.otc` -- holds several, and then they choose among them:
the first face whose own [style bits](#host-enumeration) are exactly the
ones declared, and the file's first face when none matches. Style, not
position: face 0 of a collection is not reliably its regular one.

Either way they are also descriptive: they travel to the printout's
[font entry](printout.md#fonts) and record what the template says the face
is, and the face that was chosen is recorded beside them as
[`resolvedIndex`](printout.md#fonts).

Because that entry is read as a description of the face, declaring a style
the file does not carry is reported: resolution reads the face's own
[style bits](#host-enumeration) and warns. The reverse is not reported:
naming `Go-Bold.ttf` without `bold=#true` is ordinary use, since the flag
would only repeat what the file already says.

That warning is about `file` and `data` only. Resolving by `typeface` reaches
a face of some other style by the rules written down for it ([the style a
lookup relaxes to](#host-enumeration), or [the substitute face](#the-substitute-face),
which is regular whatever was asked for), and those rules carry their own
reporting. A second warning on every one of them would say only that the rule
above it had applied.

`underline` is drawn by the renderer and does not affect metrics.

Two `font` nodes may describe one face at one size under two names.
They stay two fonts: each that is used has an
[entry of its own](printout.md#fonts) in the printout,
and the text set in it names it there.

**What a face must carry.** Whatever named it, a face is usable only
with `head`, `hhea`, `hmtx`, `cmap` and `name`: the em, the advances,
the characters and the family. One of them missing is a refusal naming
the table, not a face with a default in place of it, because every
such default is a silently wrong measurement.

`bhed` is **not** accepted in place of `head`. It holds the same twelve fields
under another tag, and a face that uses it is a bitmap-only font: the strikes
are the whole of it and there are no outlines to draw. Such a face is refused
as [an unsupported format](#host-enumeration), named as one, rather than
reported as missing a table — it is not damaged, it is a kind of font this
engine does not draw.

A collection may declare at most **2048** faces; a count past that
is refused as a damaged file rather than enumerated, since the count is four
bytes of a file that may be damaged and each face it claims costs a parse.

### `data`

A named literal blob: image bytes, a font file, or field text.

```kdl
data "logo" encoding="base64" compress="zlib" {
  content """
    eJzT0yMAAGTvBe8=
    """
}
data "footnote" expr="parameter_notice"
```

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the name | required |
| `encoding` | encoding enum | none — content is literal text |
| `compress` | compress enum | none |
| `expr` | expression | — |

Either a `content` child or `expr`, not both. With `expr`,
the blob is produced at build time from the expression's result.

### `layout`

Page geometry and the root of the band tree.

| Property | Type | Default |
|---|---|---|
| `pagesize` | page size name | — |
| `width` | dimension | — |
| `height` | dimension | — |
| `landscape` | boolean | `#false` |
| `leftmargin` | dimension | 0 |
| `rightmargin` | dimension | 0 |
| `topmargin` | dimension | 0 |
| `bottommargin` | dimension | 0 |

Either `pagesize` or both `width` and `height` is required.

Children: `style*`, `embedded*`, `title?`, `summary?`, `header?`, `footer?`,
`columns?`, and exactly one of `group?` / `detail?`.

### `style`

Conditional formatting. First match wins; see [ordering](#ordering-rules).

```kdl
style font="body" color="black"
style bgcolor="#F3EDE7" when="PAGE_COUNT % 2"
```

| Property | Type | Default |
|---|---|---|
| `when` | expression | `True` |
| `font` | string, a `font` name | — |
| `color` | color | — |
| `bgcolor` | color | — |

`when` selects the style. `font` must name a defined `font`;
an unknown name is a validation error.

Unset properties on the matched style fall through to the next match
in the same outward walk, so a band-level style setting only `bgcolor`
still inherits a `font` from `layout`.

### `printwhen`

Every section and every body element accepts `printwhen`, an expression that
suppresses it when false. A suppressed element produces no marks and contributes
no height, so a band whose `height="auto"` collapses when everything in it is
suppressed. A suppressed band tests none of its [`eject`](#eject) nodes either.

```kdl
detail printwhen="amount > 0" {
  rectangle width=0 printwhen="PAGE_COUNT % 2"
  field expr="film.title"
}
```

`printwhen` is evaluated independently of style matching.

### Content sources

`field` and `barcode` take their content from `expr`, `text`, or `data`.

**Without `evaltime`**, exactly one of the three.

**With `evaltime`**, `expr` is the content and is required — it is what gets
deferred. `text` or `data` may accompany it as a **placeholder**: the value the
element is measured from before the real one is known. At most one placeholder.
It is measured as written, since `format` applies to what `expr` resolves to,
which is what the placeholder stands in for.

`format` applies to that result and to nothing else. A `text`, or a `data`
node's content, is always taken as written, whether it is the content or
a placeholder. An element with no `expr` therefore never applies its `format`
and never checks it: a conversion its literal would refuse, or a specification
that would not parse, is not an error.

```kdl
// immediate — one source
field expr="amount" format="%.2f"
field text="Total:"

// deferred — expr is the content, text sizes the box until it resolves
field expr="'Page %d of %d' % (PAGE_NUMBER, FINAL.PAGE_NUMBER)" \
      evaltime="report" text="Page 999 of 999"
barcode type="2of5i" expr="FINAL.PAGE_COUNT" format="%04d" evaltime="page" \
      text="9999"
```

`evaltime` names the scope; [`FINAL`](expressions.md#final) names what is taken
from the end of it. Everything else reads its value where the element sits,
so `PAGE_NUMBER` above is the page the field prints on while `FINAL.PAGE_NUMBER`
is the page count. The two properties require each other — see
[what a deferred expression sees](layout.md#what-a-deferred-expression-sees).

A placeholder is **required** exactly when the element's own size depends
on its content, which is two cases:

- a `field` with `stretch=#true`, whose height grows to fit the wrapped text;
- any `barcode`, whose box grows along the coding direction to at least the
  symbol's minimum size.

Everywhere else the resolved box is independent of the content, so there is nothing
to reserve and a placeholder is optional. Note that this includes elements sized by
`bottom` — geometry resolution always yields a complete box, so "the box is
incomplete without knowing the content" never arises.

`image` and `data` have no deferred form. `image` takes exactly one of `file`,
`data`, or a `content` child; `data` exactly one of `expr` or a `content` child.

### `eject`

Forces a page or column break.

```kdl
eject type="page" when="customer_COUNT > 20"
eject require="3cm"
eject type="page" when="customer_COUNT > 20" require="3cm"
```

| Property | Type | Default |
|---|---|---|
| `type` | eject enum | `page` |
| `when` | expression | `True` |
| `require` | dimension | — |

`when` **selects** the node. `require` then decides whether the selected node
ejects.

A band's `eject` nodes are tested in document order. The first whose `when` is true
is selected and the search stops there — later nodes are never considered, whether
or not the selected node ejects. A node whose `when` is false is skipped and the
next is tried.

Once a node is selected:

| `require` | Result |
|---|---|
| absent | eject |
| present | eject only if less than `require` remains in the frame, and the column is not empty |

So the two combine as a conjunction, and `require` is reachable only through a true
`when`:

| `when` | `require` | Result |
|---|---|---|
| false | any | not selected; the next `eject` node is tried |
| true or absent | absent | eject |
| true or absent | present | eject if remaining space < `require` |

The three examples above therefore mean: eject whenever the customer has more than
20 rows; eject whenever less than 3cm remains; and eject only when both hold.

A `require` is never met by ejecting from an
[empty](layout.md#extent-and-fill) column, which is as much room as any column
of the frame offers, so there it does not eject. And a band that does not print
tests none of its `eject` nodes, whatever their `when`: `printwhen` suppresses
the band with what it would have asked of the page.

Eject is evaluated at the **beginning** of the section, except in a report's own
`title` — the band directly under `layout` or `embedded` — where it is evaluated
at the end, so that an `eject` there puts the title on a page of its own. A group's
`title` follows the ordinary rule.

A band that does not fit the space remaining ejects on its own, without any `eject`
node — see [layout.md](layout.md#placing-a-band).

### Sections: `title`, `summary`, `header`, `footer`, `detail`

| Property | Type | Default | Applies to |
|---|---|---|---|
| `height` | dimension or `"auto"`, a **minimum** | `"auto"` | all |
| `printwhen` | expression | — | all |
| `split` | boolean | `#false` | all |
| `orphans` | integer, text lines | 1 | all, when `split` |
| `widows` | integer, text lines | 1 | all, when `split` |
| `swapheader` | boolean | `#false` | `title` only |
| `swapfooter` | boolean | `#false` | `summary` only |

`split=#true` allows the band to break across frames, continuing wrapped text of
`stretch` fields on the next. `orphans` and `widows` are minimum line counts at a
break. Elements that cannot split — barcodes, images, band-spanning rectangles —
prevent a break in their vertical span.

`swapheader` on `title` places the title above the page header on the first page
rather than below it; `swapfooter` on `summary` does the same at the bottom.

`title` prints once before any data, `summary` once after. `header` and `footer`
repeat per frame. `detail` prints once per data record.

### `columns`

Splits the enclosing frame into columns.

```kdl
columns count=2 gap="5mm" {
  header height=20 { ... }
  footer height=12 { ... }
}
```

| Property | Type | Default |
|---|---|---|
| `count` | integer | required |
| `gap` | dimension | 0 |
| `balance` | boolean | `#false` |

Children: `style*`, `header?`, `footer?`.

Column width is `(frame width - (count - 1) × gap) / count`.

A `layout`, `group` or `embedded` with no `columns` child has one column
and no gap. One column is what the absence means, not the absence of columns:
the [frame](layout.md#frames) is built the same way either way, and anything
that counts columns counts one.

`balance=#true` spreads the run of bands the frame holds on each page over its
columns, so that they end at similar heights instead of the last one running
short. It needs more than one column to spread between. Some content cannot
be moved once it is placed and is left where the fill put it; see
[layout.md](layout.md#balanced-columns) for the list.

### `group`

A data-driven grouping level.

```kdl
group "customer" expr="customer_id" keeptogether=#true minrows=2 {
  title { ... }
  summary { ... }
  detail { ... }
}
```

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the name | required |
| `expr` | expression | required |
| `keeptogether` | boolean | `#false` |
| `minrows` | integer, detail rows | 1 |
| `mintailrows` | integer, detail rows | 1 |

The group breaks whenever `expr` changes value between adjacent records,
so records must arrive ordered by the group key — see
[layout.md](layout.md#records-must-be-ordered-by-group-key).
A break invalidates all nested groups.

`keeptogether=#true` places the whole group on one frame if it fits on
an empty one, and starts it on a fresh frame if it does not. `minrows`
is the minimum number of detail rows that must follow the group title
in the same frame; `mintailrows` the minimum that must precede the group
summary. These are counted in rows, distinct from a section's line-counted
`orphans` / `widows`, and the default of 1 for each already keeps a title
and a summary off a frame of their own.
See [layout.md](layout.md#keeping-content-together).

Children: `style*`, `title?`, `summary?`, `columns?`, and exactly one of `group?`
/ `detail?`.

Defining a group named `X` makes `X_COUNT` and `X_PAGE_NUMBER` available to
expressions.

### `field`

Text.

```kdl
field expr="amount" format="%.2f" align="right" width="15mm"
field text="Film title" left="3mm" width="32mm" valign="center"
field expr="notes" stretch=#true left=0 right=0
```

| Property | Type | Default |
|---|---|---|
| `expr` | expression | — |
| `text` | string, literal content | — |
| `data` | string, a `data` node name | — |
| `evaltime` | `report` `page` `column` or a group name | — |
| `align` | text align enum | `left` |
| `format` | string, a `%` format | `"%s"` |
| `stretch` | boolean | `#false` |

Plus the geometry and alignment properties from [Geometry](#geometry),
`printwhen`, and `style*` children.

Content comes from `expr`, `text`, or `data` — see
[content sources](#content-sources). `format` is applied to the `expr` result,
so a tuple-valued expression spreads across several conversions:

```kdl
field expr="(customer.last_name, customer.first_name, customer_amount)"
      format="Total for %s, %s: %.2f"
```

It is applied to nothing else: a `text`, or a `data` node's content,
is printed as written, and a field with no `expr` does not check its
`format`. See [content sources](#content-sources).

`evaltime` names a scope whose end the expression's [`FINAL`](expressions.md#final)
names are read at — this is how a page footer prints the final page count.
See [layout.md](layout.md#deferred-evaluation).

`stretch=#true` grows the box's height to fit wrapped text.
Without it, text that does not fit is truncated at a line boundary.
A stretch field that declares a `bottom` takes its height from the
band instead, and its text runs past that box rather than being cut;
see [layout.md](layout.md#building-a-band).

### `line`

```kdl
line width=1 left=0 right=0 height=0
line dash="dot" left=0 right=0
```

| Property | Type | Default |
|---|---|---|
| `width` | dimension, stroke width | 0 (hairline) |
| `dash` | dash enum | `solid` |
| `backslant` | boolean | `#false` |

Plus geometry, `printwhen`, and `style*`.

The line runs corner to corner of its box: top-left to bottom-right,
or bottom-left to top-right when `backslant=#true`.

`width` on a `line` is the **stroke width**, not a geometry extent.
Use `left`/`right` for a line's horizontal extent.

### `rectangle`

```kdl
rectangle width=1 radius=2
rectangle width=1 opaque=#false          // outline only
rectangle stroke=#false                  // fill only
```

| Property | Type | Default |
|---|---|---|
| `width` | dimension, stroke width | 0 (hairline) |
| `dash` | dash enum | `solid` |
| `radius` | dimension, corner radius | 0 |
| `opaque` | boolean | `#true` |
| `stroke` | boolean | `#true` |

Plus geometry, `printwhen`, and `style*`.

The stroke uses the style's `color`, the fill its `bgcolor`. The two switch off
independently: `opaque=#false` suppresses the fill, `stroke=#false` suppresses
the outline. A `width` of 0 draws a hairline, which is the thinnest line the device
can manage — it does **not** mean "no outline".

For a background block, then, `rectangle stroke=#false` is the form to use.
Leaving `color` out of the rectangle's own `style` does not work: unset style
properties fall through to the enclosing styles, so a `color` set at `layout` level
still reaches it and the block gets a hairline border.

### `image`

```kdl
image file="logo.png" scale="fill" width="2cm" height="1cm"
image data="TheLarch" scale="grow"
```

| Property | Type | Default |
|---|---|---|
| `file` | string, path relative to `basedir` | — |
| `data` | string, a `data` node name | — |
| `scale` | scale enum | `cut` |
| `proportional` | boolean | `#true` |
| `embed` | boolean | `#true` |

Plus geometry, alignment, `printwhen`, and `style*`.

Exactly one of `file` or `data`, or a `content` child.

`scale` decides how the image meets the box:

| `scale` | Effect |
|---|---|
| `cut` | Drawn at natural size and clipped to the box. |
| `fill` | Scaled to the box. |
| `grow` | The box expands wherever the image exceeds it; the image is drawn at natural size. |

`proportional` preserves the aspect ratio, and so applies **only to `fill`** —
`cut` and `grow` do not scale. Under `fill` with `proportional=#true` the image
is scaled to fit within the box and then positioned by `halign` / `valign`;
with `#false` it is stretched to the box exactly.

Only `cut` clips, and the clipped region is what the printout records
as [`crop`](printout.md#image). Under `grow` the box expands right and
down, keeping its left and top edges, so along an axis where it grew
there is nothing for alignment to do. The arithmetic of all three is
in [an image in its box](layout.md#an-image-in-its-box).

**The natural size** is what every `scale` starts from:
the bitmap's pixels along each axis, drawn at one point per pixel.
Resolution metadata and an EXIF orientation are not read,
and a GIF's natural size is its logical screen's.

`embed=#true`, the default, copies the image bytes into the printout, so the
printout is self-contained. `embed=#false` records a file reference instead:
the path is resolved against `basedir` when the template is read, and written
into the printout relative to the printout itself, so the two travel together --
see [printout.md](printout.md#image). The cost is that rendering then depends
on the image still being where the printout expects it.
`embed=#false` needs `file=`, since a reference is all it writes and only
`file` supplies a path; `data` and a `content` child are always embedded.

A `content` child holds the image's bytes in base64, as a `data` node's
`content` does with `encoding="base64"`. The whitespace a multi-line string
lays it out with is not part of it, and content that is not base64 is an
error when the template loads.

**The bytes are read when the report is built**, whatever the `scale`
and whatever `embed` says, since the natural size is in them. So an
`embed=#false` file has to be there when the report is built as well as
when it is rendered, and a file that cannot be read is an error naming
the element. The engine interprets nothing past the header that states
the size: decoding the pixels is the renderer's. An embedded file is read
whole, since its bytes go into the printout, but of an `embed=#false`
file only the header is read, so a large image referred to costs the
build no more than a small one.

**The format is sniffed** from the bytes' signature, never from a
file name, so PNG bytes saved as `logo.jpg` are a PNG. What is read:

| Format | Read | Refused |
|---|---|---|
| PNG | the `IHDR` chunk, which must come first | an `IHDR` that fails its CRC, or names a colour type and bit depth PNG does not have |
| JPEG | the first frame header: baseline, extended sequential, or progressive, with 8-bit samples and 1, 3 or 4 components | lossless, hierarchical, arithmetic-coded, and JPEG-LS frames, other sample precisions, and no frame header before the first scan |
| GIF | `GIF87a` or `GIF89a`, and the logical screen descriptor | a file cut short before the descriptor ends |

The refused JPEG kinds are ones a renderer is not required to decode.
Bytes that are none of the three formats are an error, and so is an image
with no pixels along an axis, since no `scale` has a size to start from.
A GIF can say that with a logical screen of no size, and a JPEG by leaving
its height to a marker after the first scan, past the header the engine
reads; a PNG cannot say it at all.

**Nothing converts an image.** The bytes reach the printout as they are,
and the format is not recorded there: a renderer sniffs it as the engine does.
A smaller or differently encoded image is made before the report is built,
not by it.

### `barcode`

```kdl
barcode type="Code128" text="Code 128" valign="top"
barcode type="QR-Q" expr="FINAL.PAGE_COUNT" evaltime="page" text="1000" grow=#true
```

| Property | Type | Default |
|---|---|---|
| `type` | barcode enum | required |
| `expr` | expression | — |
| `text` | string, literal content | — |
| `data` | string, a `data` node name | — |
| `evaltime` | as for `field` | — |
| `format` | string, a `%` format | `"%s"` |
| `module` | dimension, narrow bar width, positive | `"10mil"` |
| `vertical` | boolean | `#false` |
| `grow` | boolean | `#false` |
| `ink` | colour, the bars | `"black"` |
| `paper` | colour, the background | — |
| `charset` | barcode charset enum, 2-D types only | `"utf-8"` |
| `eci` | boolean, 2-D types only | `#false` |

Plus geometry, alignment, `printwhen`, and `style*`.

Content comes from `expr`, `text`, or `data` — see
[content sources](#content-sources). A barcode's size is always content-dependent,
so a deferred barcode always needs a placeholder.

`format` is applied to the `expr` result before encoding, and to nothing else:
a `text`, or a `data` node's content, is encoded as written. `format` is how
a numeric value gets a fixed width:

```kdl
barcode type="2of5i" expr="order_id" format="%08d"
```

The symbol is drawn at the size its modules give it, and never smaller.
It is placed in the box by `halign` and `valign`: across the page
a symbol wider than its box overhangs it, and down the page the box
is at least as tall as the symbol. `grow=#true` additionally expands
the symbol to use the box: for 2-D types it recomputes `module`, and
for 1-D types it lengthens the bars. Layout has the arithmetic,
in [a barcode in its box](layout.md#a-barcode-in-its-box).

Each type constrains what it can encode, and content it cannot encode is
an error naming the type, the value, and the reason. An empty value is
refused by every type. Which symbol a type draws for a value it accepts
is in [barcode.md](barcode.md).

| Type | Accepts |
|---|---|
| `Code128` | any of ASCII 0–127 |
| `Code39` | digits, `A`–`Z` upper case, space, and `- . $ / + %` |
| `Code93` | as `Code39`, plus the full ASCII range through its shift characters |
| `2of5i` | digits only, and an **even** number of them |
| `DataMatrix` `Aztec` `QR-*` | any text in its [`charset`](#character-set), as bytes, up to the largest symbol's capacity, which for the `QR-*` types shrinks as the error-correction level rises |

`2of5i` encodes digits in pairs, so an odd-length value is an error
rather than being padded. Use `format` to fix the width:

```kdl
barcode type="2of5i" expr="PAGE_COUNT" format="%04d"
```

Every symbol carries the quiet zone its standard requires: ten modules
at each end of a 1-D symbol, four all round a QR, one round a Data Matrix,
none round an Aztec; and the box is sized to include it. A symbol without
its margin is not read, so this is not something a template can turn off.

#### Character set

A 2-D type encodes bytes, and `charset` says which bytes a value's
characters become:

| `charset` | |
|---|---|
| `utf-8` | every character, in one to four bytes |
| `iso-8859-1` | U+0000 to U+00FF only, in one byte each |

A character `iso-8859-1` does not have is refused when the band is built,
as any value a type cannot encode is.

Each 2-D standard reads a symbol's bytes as ISO 8859-1 unless the symbol
says otherwise. So the default, UTF-8 that says nothing, reads back right
only on a reader that detects UTF-8 for itself, as phone apps reading QR
generally do. On a reader that follows the standard, `Café` comes back
as `CafÃ©`. A value in ASCII is the same bytes in both charsets and reads
back right everywhere.

`eci=#true` makes the symbol say. It then opens with an Extended Channel
Interpretation naming its charset, 000026 for UTF-8 or 000003 for
ISO 8859-1, and a reader that follows the standard decodes by it.
The ECI is written only for a value with a character outside ASCII,
so an ASCII value draws the same symbol whatever the two properties say.
A reader that does not support ECI may show it as data or refuse the symbol,
which is why it is not the default.

Which to choose depends on the readers that will scan the symbol:

| Readers | |
|---|---|
| Phone apps, for a QR | the default |
| Readers that follow the standard and support ECI | `eci=#true` |
| Readers that follow the standard and do not support ECI | `charset="iso-8859-1"`, where the text allows it |

The 1-D types encode characters rather than bytes, and take ASCII only,
so `charset` or `eci` on one is a load error.

#### Colour

`ink` and `paper` are the barcode's own and are **not** taken from the enclosing
`style`. A style's `color` falls through from every scope outside the element,
so honouring it here would let a layout that colours its text quietly recolour
every symbol under it, and change what scans.

`paper` fills the whole box, quiet zone included, before the bars go down.
Without it nothing is painted and whatever the band left underneath shows
through -- which is fine over a white page and is the reason `paper` exists
anywhere else.

Colour is constrained by how a scanner sees. It reads in red light,
around 660 nm, so what matters is not how dark a colour looks but
how little red it reflects:

| | Reads | Does not |
|---|---|---|
| Bars | black, navy, dark green, brown, purple | red, orange, yellow, light grey |
| Background | white, yellow, orange, pink, red | navy, dark green, black |

The check works from each colour's **red reflectance**: its red channel,
taken out of sRGB's transfer curve into the light it stands for. Green and
blue play no part, which is why yellow reads as white and navy as black.

```
c = red / 255
reflectance = c / 12.92                       where c <= 0.04045
reflectance = ((c + 0.055) / 1.055) ^ 2.4     otherwise
```

A pair reads when both of these hold, and is refused on the first that does not:

1. the background reflects at least 0.4 more than the bars, which also
   refuses light bars on a dark background;
2. the bars reflect less than half what the background does.

A pair that cannot be read is a **load error**, not a warning. The diagnostic
names `paper` where the first test failed and the template gave a `paper`,
and `ink` otherwise:

```kdl
barcode type="Code128" text="7350053850019" ink="navy" paper="#FFE9B0"
barcode type="QR-H" text="https://example.invalid/" ink="yellow"
//                                                  ^ refused: yellow reflects
//                                                    red light as fully as the
//                                                    white behind it does
```

Naming only `ink` measures it against white, because that is what an unprinted
background is. The check is deliberately coarse: it works from the colours the
template names and cannot know what ink, paper stock, or printer will do to
them, so it catches what cannot work in principle and nothing subtler.
A symbol going into production still wants verifying off a printed label.

#### Drawing over a symbol

Nothing in `barcode` places a logo, and nothing needs to: document order
is paint order, so an element declared after a barcode lands on top of it.
A QR code with a logo in the middle is a `barcode`, then a filled `rectangle`,
then an `image`:

```kdl
barcode type="QR-H" text="https://example.invalid/" grow=#true paper="white" \
        right=0 width="18mm" top="2mm" height="18mm"
rectangle stroke=#false left="165mm" right="6mm" top="8mm" height="6mm" {
  style bgcolor="white"
}
image file="logo.png" right="6.75mm" width="4.5mm" top="8.75mm" height="4.5mm"
```

What keeps it readable is the error-correction level (`QR-H` recovers about
30% of the symbol) and covering well inside that budget, centrally, where only
data and error-correction modules live. The white rectangle matters too:
without it the logo's own edges read as modules. `grow` with an explicit square
box is what makes the overlay's position predictable enough to write down.

See [invoices.kdl](../example/invoices/invoices.kdl) for the worked example.

Barcodes are always embedded in the printout, as stripe geometry
rather than a bitmap; see [printout.md](printout.md#barcode).

### `xref`

A link region that contains its own body elements.

```kdl
xref type="url" target="'https://dev.mysql.com/doc/sakila/en/'" \
     right=0 height="1cm" halign="right" {
  field align="right" text="DVD rental payments" { style font="title" }
}
```

| Property | Type | Default |
|---|---|---|
| `type` | xref enum | required |
| `target` | expression | required |
| `caption` | expression | — |

Plus geometry and body-element children (`field`, `line`, `rectangle`, `image`,
`barcode`, and nested `xref`).

`type="url"` links to the expression's string result.
`type="outline"` links to an `outline` whose `name` matches,
on any page of the document, and one that no entry carries
when the document ends is an [error](layout.md#errors).
`target` and `caption` must each evaluate to a string;
anything else is an error rather than a value converted to text.

An `xref`'s box follows the ordinary [geometry](#geometry) rules,
the same as a body element's: it is a container for the elements
inside it, and with nothing specified it fills its section.
It does not grow to what it holds, and its own `halign` and `valign`
move nothing; see [alignment](#alignment). To put a narrower run
of content at one end of it, give the child the geometry that puts it there.
How an xref is measured is in [layout.md](layout.md#building-a-band).

### `outline`

An entry in the document's outline (bookmark) tree.

```kdl
outline title="'DVD rental payments'" name="'top'" closed=#true
outline title="'%s, %s' % (customer.last_name, customer.first_name)" level=2
```

| Property | Type | Default |
|---|---|---|
| `title` | expression | required |
| `level` | integer | 1 |
| `name` | expression | — |
| `when` | expression | — |
| `closed` | boolean | `#false` |

`name` makes the entry a target for `xref type="outline"`. `closed=#true` renders
the entry collapsed.

A section emits at most one outline entry per print. Where a section has several
`outline` nodes they are alternatives, resolved first-win by `when` — see
[ordering](#ordering-rules).

`title` and `name` are evaluated when the band is measured,
as its elements' expressions are, and converted to text as a `field`'s
`expr` is with no `format`: `title="ITEM_NUMBER"` is the record's number.
A `name` that comes out empty gives the entry no name.
`level` counts from 1, the outermost; a `level` below 1 is a
[validation](#validation) error. Levels need not follow one another
without a gap: the printout writes each entry at its depth in the tree,
as [printout.md](printout.md#outline) describes. Where the entry sits,
and what it points at, is there too.

### `subreport`

Runs another template over a nested data sequence.

```kdl
subreport seq=10 template="detail_lines.kdl" data="THIS.lines" {
  arg "heading" value="film.title"
}
```

| Property | Type | Default |
|---|---|---|
| `template` | string, path relative to `basedir` | — |
| `embedded` | string, an `embedded` node name | — |
| `seq` | integer | required |
| `data` | expression yielding a sequence | required |
| `when` | expression | — |
| `inline` | boolean | `#false` |
| `ownpageno` | boolean | `#false` |

Exactly one of `template` or `embedded`.

`seq` orders a subreport against the section it belongs to: negative places its
bands before the section, non-negative after it. A subreport is not laid out inside
the section's box and takes nothing from its height — see
[where a subreport's bands go](layout.md#where-a-subreports-bands-go).

`inline=#true` places the subreport's bands into the current frame instead of
starting fresh pages; an inline subreport must match the parent's page size,
inherits its margins, and defines no `header`, `footer`, `swapheader` title
or `swapfooter` summary of its own -- it does not own the pages it prints on.
It may open a `columns` block: that reserves a frame inside the host's, which
is the one thing an inline subreport does own. `ownpageno=#true` restarts page
numbering inside the subreport, and is incompatible with `inline`.

A `subreport` belongs on a `detail` band, on a `title` without `swapheader`,
or on a `summary` without `swapfooter`, and nowhere else -- see
[where a subreport's bands go](layout.md#where-a-subreports-bands-go).
Any of those three carries one wherever it sits, a `columns` block included.

A host band suppressed by `printwhen` runs none of its subreports, and
a subreport whose `when` is false does not run. `data` yields the records
it runs over, which its own [`records`](#records) coerces; `None` is an
empty sequence, over which the subreport still runs and prints its title
and summary -- see [names and values](layout.md#names-and-values).

`template=` is read when this template is read, so one `s-reports validate`
checks the whole tree and one load error names whichever file it came from.
A template that reaches itself, directly or through another, is refused
at load. Its fonts are resolved, and its `data` nodes produced, when it
first runs; see [subreports](layout.md#subreports).

Children: `arg*`.

### `arg`

Supplies a value for a subreport `parameter`.

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the parameter name | required |
| `value` | expression | required |

`value` is an expression, not text, so it is not parsed per the parameter's `type`.
Its result must already match that type, exactly: an `int` is not a `decimal`,
and a tuple is not a `list`; the whole rule is in
[names and values](layout.md#names-and-values). It is evaluated
in the **host's** context, at the point the subreport runs.

A subreport has no command line, so a parameter of the layout it names that has
neither an `arg` here nor a `default` or `defaultexpr` of its own is a load-time
error.

### `embedded`

A subreport layout defined inline, referenced by `subreport embedded=`.

| | Type | Default |
|---|---|---|
| *(arg 1)* | string, the name | required |

Children: `parameter*`, `records?`, `variable*`, `style*`, `title?`, `summary?`,
`header?`, `footer?`, `columns?`, exactly one of `group?` / `detail?`,
and nested `embedded*`.

An `embedded` layout is its own namespace for its `parameter`, `records`,
`variable`, and `group` names, but shares the enclosing report's `font`
and `data` definitions, its `basedir`, and its page size and margins.

Its style search continues outward into the enclosing `layout`, per the
[ordering rules](#ordering-rules): the walk is the band's own styles, then
the `embedded` node's, then the `layout` the `embedded` node is written in.
A layout named by `template=` is a separate document and its walk ends at
its own `layout`, which is the same rule read against a different tree.

The scope of an `embedded` name is lexical, searched from the inside out: the
layouts declared beside the one the subreport is written in -- which includes
that one, so a layout can invoke itself and walk a tree -- then those declared
in each layout enclosing it, out to the report's own. A layout nested inside a
*sibling* is not in scope, which is what makes a nested one private to its
parent. See also [the nesting bound](layout.md#subreports).

Two layouts in one scope chain may not share a name: not two siblings, and not
a nested one repeating a name an enclosing layout already has, since the search
runs outward and the second would shadow the first. Two unrelated layouts may
each nest a private one of the same name, because neither is in the other's
scope.

A name is resolved once, when the template is loaded, so the check and the build
always mean the same layout by it.

Its `records` declares the fields of the sequence the subreport runs over, which
is a different shape from the parent's records — an invoice report's records are
invoices, its subreport's are line items. It also **coerces** those elements:
a `list` member arrives from JSON untyped, and the subreport's `records` is what
turns each element's fields into ints, decimals, and times. Without the declaration
the subreport's expressions have no names to compile against, and no types to
compute with, exactly as at report level.

`header` and `footer` are per-page bands and belong only to a subreport
that paginates itself. An `embedded` layout used by an
[`inline`](layout.md#page-headers-and-footers) subreport must not define them;
use `title` and `summary` for content that prints once per invocation.

A subreport given by `template=` is an ordinary `report` document and carries
its own `records`, `font` and `data` definitions, `basedir`, and page geometry.
It validates on its own, so a layout meant only ever to be run as a subreport
still passes `s-reports validate` -- its parameters are simply ones a caller
has to supply. Its `data` nodes are produced, and its fonts resolved,
when it first runs, against the parameters that invocation was given,
and are kept for the rest of the build.

## Font resolution

A `font` node naming a `typeface` is resolved by trying, in order:

1. An explicit `file` or `data` on the `font` node. If either is present,
   resolution ends there and failure is an error.
2. [Host enumeration](#host-enumeration): every font the machine has,
   matched by family and style, or the files a program
   [registered](#registered-typefaces) for the family.
3. The [**family alias** table](#the-family-alias-table), each alias then
   looked for by step 2.
4. A last-resort [substitute](#the-substitute-face).

The alias table is consulted **after** the host has been searched, never before: an
alias is what to try when the machine has no family of that name, and a machine that
has one must win. `Helvetica`, `Times` and `Courier` are all real families on macOS.

**Strict mode** stops after step 1 and fails with the unresolved typeface named.
Enable it with `--strict-fonts` on the CLI, or the equivalent library option.

The printout records which file and face were actually measured, and which step of
the chain produced them — see [printout.md](printout.md#fonts). A font the template
named with `file=` is recorded relative to the printout, so it travels with it;
one the engine found on the host is recorded as it was opened. Under strict mode
only the first case can arise.

**Opened faces may be kept between builds.** Opening a face decodes
its character map and advances, which is most of what resolving
a `font` node costs. A process may keep the faces it opened and
hand one to a later build that asks for the same face, provided
it is the face opening the file now would give.

This engine keeps a face with the bytes it was built from,
under the path its file was opened by, spelled as the template,
the program, or the host spelled it, or under the name of its
`data` node. The spelling is part of the key because the printout
records it. A build still reads every font file it uses, and takes
a kept face only where it read the same bytes from the same place.
Reading a file costs a small part of what opening a face of it does,
and it leaves no change unseen: a font rewritten in place with its
times and size kept, which the [host table](#host-enumeration)
check cannot see, reads as other bytes. `font` nodes that name
one face at different sizes share it, since the size is not part
of the face.

What is kept is bounded: at most sixteen faces, from at most 64 MB
of font files, the file used least recently going first. A font file
larger than 64 MB is not kept, and the files kept before it stay.
Only a face a build asked for is kept, not the other faces of its
collection, and a face that will not open is not kept. A library caller
releases the kept faces with `sr.api.forget_opened_faces()`.

### The family alias table

Step 3 is this table. A `typeface` is looked up **whole**, with case folded
and nothing else normalised: `helvetica` and `HELVETICA` are the same key,
`Helvetica Neue` is a key of its own, and `Helvetica ` with a trailing space
is not a key at all. Each entry is an **ordered list**, and every candidate
in it is looked for by step 2 in turn; the first the host has wins, and if
none of them is there the typeface goes on to step 4.

| `typeface` | tried in this order |
|---|---|
| `arial` | Helvetica, Liberation Sans, Nimbus Sans |
| `helvetica` | Arial, Liberation Sans, Nimbus Sans |
| `helvetica neue` | Arial, Liberation Sans |
| `times` | Times New Roman, Liberation Serif, Nimbus Roman |
| `times new roman` | Times, Liberation Serif, Nimbus Roman |
| `courier` | Courier New, Liberation Mono, Nimbus Mono PS |
| `courier new` | Courier, Liberation Mono, Nimbus Mono PS |
| `palatino` | Palatino Linotype, URW Palladio L |
| `bookman` | Bookman Old Style, URW Bookman L |
| `avantgarde` | Century Gothic, URW Gothic L |
| `zapfdingbats` | Zapf Dingbats, Dingbats |
| `symbol` | OpenSymbol |
| `sans-serif` | Arial, Helvetica, DejaVu Sans, Liberation Sans |
| `serif` | Times New Roman, Times, DejaVu Serif, Liberation Serif |
| `monospace` | Courier New, Consolas, DejaVu Sans Mono, Liberation Mono |

Three things follow from the shape of it, and each is the reason
an entry is there at all.

**The core three are symmetric.** `arial` names Helvetica and `helvetica`
names Arial, and likewise for the two Times and the two Couriers.
A template is written on one machine and built on another, and the name
its author had is as likely to be the absent one as the present one.
An asymmetric table would make a report written on Windows fail on macOS
while the same report written on macOS built everywhere.

**The metric-compatible free families come after the licensed one.**
Liberation Sans and Nimbus Sans have Helvetica's widths, so a page set
in one breaks its lines where a page set in the other does. They are last
because they are a fallback of last resort before the substitute, not a
preference.

**The CSS generics name a concrete family.** `sans-serif`, `serif` and
`monospace` are what a template written against a browser-shaped tool
spells, and they resolve through a list rather than through a query
to the platform -- which [host enumeration](#host-enumeration) forbids
for the reason given there.

What is **not** here matters as much. `Arial Narrow`, `Gill Sans`,
`Lucida Grande`, `Monaco` and `Menlo` are real families that some machines
have and others do not, and aliasing one to a near neighbour would set
a report in a face nobody asked for while recording `alias` rather than
`substitute`. A family that is simply absent reaches step 4 and is warned
about, which is the honest answer. Nor are `cursive`, `fantasy` and
`system-ui` here: no family answers to them.

A template that needs a particular face on a particular machine names it
by `file` rather than hoping this table spells its family the way the
template does.

### Host enumeration

Step 2 builds a table of every face on the machine, keyed by family, boldness and
slant, and looks the requested `typeface` up in it. Sources, all of them merged
into the one table:

| Platform | |
|---|---|
| Windows | the registry, plus `%WINDIR%\Fonts` and `%LOCALAPPDATA%\Microsoft\Windows\Fonts` |
| Linux | fontconfig's font list and its configured directories |
| macOS | `/System/Library/Fonts` and its `Supplemental` subdirectory, `/Library/Fonts`, `~/Library/Fonts` |

These are sources for one table, not alternatives tried in turn, and the printout
records `host` without naming which of them found the face. A directory that does
not exist is not an error.

**A symbolic link is read, never followed into.** A link to a font file is read
as that font. A link to a directory is not descended into: it is offered to the
reader as a file, fails to be one, and is recorded as an enumeration diagnostic
naming it. The directories walked here include ones the machine's owner writes
(`~/.fonts` is theirs), so a link pointing back up its own tree is a thing that
exists, and a walk that followed one would not come back.

**A lookup relaxes the style, never the family.** A `font` node declaring
a style the family has not got is not a miss. The table is tried for the
declared style, and then for a style with less in it, stopping at the first
face found that opens:

1. the declared boldness and slant,
2. the declared boldness, upright,
3. regular weight, the declared slant,
4. regular.

Steps that repeat one already tried are skipped, so a node declaring neither
style tries one key and a node declaring one tries two.

The order only ever *takes a style away*. A family holding nothing but a bold
face does not answer a node that declared no style, however plainly a reader
would say that the family is installed: a report that asked for regular text
and was given bold is a worse outcome than one told the family is not there,
because the second can be fixed and the first is not visible until the page
is printed. Weight outranks slant, so a family with a bold face and an italic
one answers a request for bold italic with the bold.

The relaxation happens within a family, before the next family is tried.
A machine with Helvetica in regular only and Arial in bold resolves a bold
Helvetica to Helvetica regular at step 2, not to Arial bold at step 3:
the family the template named is the thing it is most important to keep.

**Collections are enumerated face by face.** A `.ttc` holds several faces and every
one of them is a separate entry. This is not a refinement to add later: on macOS
two thirds of the installed faces live in collections, `Helvetica`, `Times`,
`Courier` and `Menlo` among them, so an enumeration that skips `.ttc` does
not work on that platform at all.

**The family name comes from a name record, the style does not.** Family is name ID
16 where the font has one and name ID 1 otherwise. Boldness and slant come from the
style bits, in this order:

1. `OS/2.fsSelection` — bit 0 `ITALIC`, bit 5 `BOLD`, bit 9 `OBLIQUE`.
2. `head.macStyle` — bit 0 bold, bit 1 italic.
3. The subfamily string, name ID 17 or 2, as a last resort.

This ranks **sources, not answers**: the first table the face has decides, and the
subfamily string is read only when neither table is present — not when it disagrees.

The third rank cannot be reached, and is written down so that nobody adds it
thinking it was forgotten. It is for a face with neither style table, and `head`
is one of the tables [every face must have](#font); a face without one is refused
before its style is asked for. It stays here because the rank is the rule and the
refusal is a separate rule that happens to subsume it, and an implementation that
stopped requiring `head` would need this again.
A face whose bits are wrong is therefore classified wrongly, and the engine has no
way to tell that case from a face whose subfamily string is merely a weight name it
could not have classified anyway. Reading a contradicting string as an override
would trade a rare wrong answer for a common one.

**The engine matches by family itself.** It may not delegate to a platform matcher
that answers every query rather than reporting a miss — `fc-match` is one such,
returning the host's default for a family that does not exist. Matching is
case-insensitive.

No rule here recovers a weight the format cannot express: `bold` is a boolean,
so a family offering `Semibold`, `Bold` and `Black` is matched on the bit,
not on which of them is *most* bold.

**Two faces can claim one key.** The first found wins, scanning the sources
in the order tabulated above and files within a directory in Unicode order
by name. The loser is recorded as an enumeration diagnostic, and is used
only where the first will not open. This is not rare — a font installed
in two directories, or an ornament face declaring its parent's family,
will do it.

**Nothing is dropped silently.** A file the engine cannot use is one of two cases:

- A format it does not support — Type 1, Multiple Master, a datafork font,
  a bitmap face — is **classified and skipped**, recorded as an enumeration
  diagnostic.
- A file that presents itself as sfnt and then fails to parse is a **warning**,
  from the enumeration or from a build that opens the face.

One unsupported format is not visible in the first bytes: a [bitmap-only
sfnt](#font), which is an ordinary sfnt carrying `bhed` where a face
this engine can draw carries `head`. It is classified from its tables instead,
and belongs to the first case above rather than the second. What it may not
be reported as is a face missing a required table, which describes
a broken file and sends the
reader looking for damage that is not there.

Neither is decided from the filename extension. Filtering on `.ttf`/`.ttc`/`.otf`
would satisfy this rule by accident while hiding real faces, which is the defect
it exists to prevent.

**The table may be kept between builds.** Building it reads every face
the machine has, and its answer changes only when a font file does.
A process that builds one report after another may keep the table
and enumerate once, provided what it hands out is the table enumeration would
build now.

This engine checks that before every build that needs the table. Every file
the sources offer is compared, in order, with what the enumeration found just
before reading it: its name, modification time, change time, size, and inode,
and how a diagnostic would spell its name from the working directory. A file
that would not open or read is tried again. Any difference, and the table
is enumerated again from the start. That sees a font installed, removed,
renamed, or replaced, a directory that would not list, and a read that failed
and would now succeed.

What it cannot see is a file whose contents change while every one of those
stays put:

- On Windows, which records no time for a change to a file's metadata,
  a font rewritten in place with its size kept and its modification time
  kept or set back, as extracting an archive or a copy that keeps times can do.
- On Windows, read access taken away. That one is caught where it matters:
  a face the kept table names that will not open makes the build enumerate
  again and ask once more.
- On any platform, a rewrite that keeps the size and the inode and lands
  within the file system's timestamp resolution of the enumeration: two
  seconds on FAT, one on HFS+, and coarser on some network shares.

A library caller that makes such a change in a running process asks for
the kept table to be forgotten, with `sr.api.forget_host_catalog()`.

**Enumeration diagnostics are not report warnings.** They describe the machine,
not the document, so they do not enter the [printout's warning
list](printout.md#header-line) and are surfaced by `s-reports validate`
and by the library's diagnostic hook instead. A stock macOS has three
files that can never be parsed and cannot be removed, so putting them
in the printout would attach a permanent, unfixable warning to every report
and teach the reader to ignore the list that also carries missing glyphs
and overflow. A file that *would* have answered a lookup and could not
be read is a different matter, and is a warning.

### Registered typefaces

A program that builds many documents can name the files of a typeface
before it builds, and spare every build the look at the host
that step 2 otherwise takes:

```python
from sr.api import register_typeface

register_typeface("Corporate Sans", "fonts/CorporateSans-Regular.ttf")
register_typeface("Corporate Sans", "fonts/CorporateSans-Bold.ttf")
```

**A registered family is looked up among its registered faces,
and the host is not consulted for it.** That holds wherever the chain
would look the family up on the host: as the `typeface` at step 2,
and as an alias at step 3. The lookup is otherwise the one
[host enumeration](#host-enumeration) describes. The name is matched
whole with case folded, and the style relaxes in the same order,
but only within the registered faces. A family registered in regular
alone sets a bold `font` node in its regular face, as a machine holding
only that face would. A family registered in bold alone has nothing
a regular node relaxes to, and that lookup is a miss: the host's
regular face is not taken in its place. The faces a program registers
for a family are the whole of that family, on any machine.

**The printout records a registered face as one found on the host.**
`resolvedBy` is `host`, or `alias` at step 3, and `resolvedFile`
is the absolute path, since the file is the program's and not
the template's.

**A face is registered under its own [style bits](#host-enumeration).**
Each call names one file, so a typeface's four styles are four calls.
A face registered for a style replaces the one an earlier call
registered for it. A face's family name is not compared with
the typeface, so a program may register Arial's files as `Helvetica`.
The one exception is a collection, which may hold several families:
where some of its faces are of the family named, only those are
registered, and where none is, all of them are. Of two faces of one
file that have one style, the first in the file is kept.

**A file is refused when it is registered**, not when a build needs it.
Registering reads the file and opens every face in it, and a file
that will not read or a face that will not open is an error,
with nothing of the file registered. A build opens the face again,
and if it will not open by then, that is an error too, rather than
a reason to look further. The program named that file, as a template
names a `file`, and setting the text in another face would print
what neither of them asked for.

Registrations last for the life of the process, and a build reads
the ones made before it began. `sr.api.forget_typefaces()` drops them.

The alias table is still consulted after the host. A template asking
for `Helvetica` where the program registered Arial looks `Helvetica`
up on the host first, because a machine that has it must win.
A program that means to skip the host registers the names
its templates use.

[Strict mode](#font-resolution) is not changed. A registered typeface
is still a `typeface`, and its file is the program's choice rather than
the template's, so a strict build refuses it as it would any other.

### The substitute face

Step 4 tries, per platform, in order. A filename is looked for in the directories
[listed above](#host-enumeration); a generic family is a query to the platform.

| Platform | |
|---|---|
| Windows | `cour.ttf`, then `consola.ttf` |
| Linux | fontconfig's answer for the generic family `monospace`; failing that `DejaVuSansMono.ttf`, `LiberationMono-Regular.ttf`, `NotoSansMono-Regular.ttf` |
| macOS | `Monaco.ttf` and `Menlo.ttc` in `/System/Library/Fonts`, then `Courier New.ttf` in its `Supplemental` subdirectory |

Every candidate is **monospaced**, and the engine verifies it: in the resolved face,
every Latin-1 character whose glyph advances the pen must advance it by the same
amount, and a warning is recorded if they do not. Glyphs with zero advance are
not compared, since a combining mark correctly has none.

The range is part of the rule rather than a shortcut. Beyond Latin-1 a genuinely
monospaced face may carry zero-advance format characters, and may give a stray glyph
such as `€` an advance a fraction of a unit off the rest, so a check over the whole
`cmap` warns on faces that are fit for the purpose.

If nothing is found, resolution fails with an error naming the typeface and what
was tried. `bold` and `italic` are ignored at this step, since only regular faces
are named. A `.ttc` candidate resolves to the face in the collection whose style
bits say neither bold nor slanted — not to face 0, which is the same face in `Menlo.ttc`
but is not a rule collections keep.

A substitute is a guess, and text set in one may overlap rather than overflow
visibly. So the dependable signal that one was used is not the appearance
of the page: it is `resolvedBy: "substitute"` in the [printout
header](printout.md#fonts), together with a warning naming the typeface.
A reader that cares whether the output can be trusted tests that field.

### Missing glyphs

A resolved font may still lack a character the data or the template asks for. That
is not an error: the engine measures and the renderer draws the font's `.notdef`
glyph, which is visible as an empty box, and records a warning in the printout
header naming the character, the font, and the node. Text keeps its metrics, so
nothing shifts.

The warning is about what is drawn. A deferred field's placeholder is measured
and never drawn, so it raises none; the value that replaces it raises its own
when it is set. See [placeholders](layout.md#placeholders).

Under `--strict-fonts` the pinned file is the only one considered, which makes this
the likelier failure — a template using `…` or `—` needs a font that has them.

## Validation

Validation runs once, at load, before any data is read. It checks:

- Node nesting and cardinality.
- [Unknown names](#unknown-names): a node or property the format does not
  define is accepted, and is an error only when it is one edit from a name
  legal on that node, or when `--strict-names` is set.
- Required properties present; property values in range for their type.
- Exactly one of `group` / `detail` at each level that takes them.
- `layout` has `pagesize`, or both `width` and `height`.
- Unique names within a namespace: `parameter`, `variable`, `group`, `font`,
  `data`, `embedded`. An `embedded` layout is a separate namespace for parameters,
  records, variables, and groups.
- No `parameter`, `variable`, or `group` name collides with a
  [predefined name](expressions.md#predefined-variables), a module, or a builtin,
  since resolution puts those first and the declaration would be unreachable.
  For a `group` the derived names count too: a group may not be called `PAGE`
  or `DATA`, because `PAGE_COUNT` and `DATA_COUNT` already exist.
  The [application modules](#modules-from-the-library) the load was given
  count as well: a `parameter` or `variable` may not be named like one,
  and a group may not derive the name of one.
- Every `style font=` names a defined `font`.
- Every `itergrp` / `resetgrp` names a defined `group`, and every `evaltime` names
  `report`, `page`, `column`, or a defined group.
- `FINAL` appears **only in the `expr` of a `field` or `barcode` that has
  an `evaltime`**, and such an element's `expr` names `FINAL` at least once.
  Each without the other is a mistake rather than a no-op: the first
  has no scope to read from, the second defers an expression that would
  give the same answer in place. Each diagnostic names the half that is
  there without the other: the first names `expr`, where `FINAL` is
  written, and the second names `evaltime`. An `expr` without `FINAL`
  is the ordinary case, so it is the deferral that is wrong, as it is
  for an `evaltime` with no `expr`.
- `FINAL` in any other property is an error, including in the same element's
  `printwhen` or a `style when` beneath it. `expr` is the only property whose
  evaluation is deferred; everything else on the element is evaluated when the band
  is measured, which is before the scope ends, so there would be nothing for `FINAL`
  to bind to.
- Every name used as `FINAL.`*name* is a predefined variable or a declared
  `variable`. Parameters and bare record fields are not in `FINAL`, and
  nor are `VERTICAL_POSITION`, `VERTICAL_SPACE`, and `FINAL` itself;
  see [`FINAL`](expressions.md#final).
- Every `xref type="outline"` has a reachable target `outline name=`.
  Both are expressions, so this checks a target that is a string literal
  against the names that are; a target computed from the data is held to
  the document when it ends, [as printout.md says](printout.md#xref).
- Every `outline` `level` is at least 1.
- No `width`, `height`, `maxwidth`, or `maxheight` is negative, on an element,
  an `xref`, or a section, and no stroke `width` on a `line` or a `rectangle`.
  A negative `right` or `bottom` is legal; see [geometry](#geometry).
- Every floating element has a declared `height` or a content height:
  `stretch=#true` on a `field`, any `barcode`, or `scale="grow"` on an `image`.
- Per axis, at most two of `left`/`right`/`width` and at most two of
  `top`/`bottom`/`height`.
- [Content sources](#content-sources) are consistent: on a `field` or `barcode`
  without `evaltime`, exactly one of `expr` / `text` / `data`; with `evaltime`,
  `expr` plus at most one placeholder. `evaltime` without `expr` is an error.
  On `image`, exactly one of `file` / `data` / `content`; on `data`, exactly
  one of `expr` / `content`.
- At most one of `default` / `defaultexpr` on a `parameter`, and any `default`
  parses as its declared `type`.
- `format` on a `parameter` or a `member`, where it is a
  [date format](expressions.md#date-formats), appears only when that node's
  type is `date` or `datetime`, and can read a date: every directive in it
  is one the table lists, none appears twice, and no `%` ends it.
  `format` on a `field` or a `barcode` is a different property,
  a `%` format specification, and carries no such restriction;
  see [Formatting](expressions.md#formatting).
- Every `arg` names a `parameter` of the subreport it belongs to, once.
- Every deferred `stretch` field and every deferred `barcode` has a placeholder.
- Every `parameter` a subreport's layout requires has an `arg` or a default.
- `subreport` has exactly one of `template` / `embedded`, sits on a `detail`,
  on a `title` without `swapheader` or on a `summary` without `swapfooter`,
  and does not combine `inline` with `ownpageno`.
- An `inline` subreport's layout defines no `header`, no `footer`, no `swapheader`
  title and no `swapfooter` summary, and runs at the page size of the report
  that invokes it. Each of the band rules is wrong only because that report
  runs the layout inline. So where the layout is a `template=` file, the error
  is reported at the `subreport` node's `template`, and names the band
  and the file it is in.
- No `subreport template=` chain reaches the template it started from.
- Every `subreport embedded=` names a layout in scope where it is written, and
  no two embedded layouts in one scope chain share a name.
- `image` does not combine `embed=#false` with `data` or a `content` child.
- `columns count` does not make the column width non-positive.
- A `barcode`'s `ink` and `paper` can be told apart in red light;
  see [colour](#colour). What its type can encode is not checked here,
  not even for a `text`: that is an error when the band is built.
- `charset` and `eci` appear only on a 2-D `barcode`;
  see [character set](#character-set).
- A `barcode`'s `module` is positive.
- Expressions parse. Name resolution is not checked at load, since undeclared
  record fields are reached dynamically.

It warns when a band that declares no `height` contains only elements whose
vertical extent is [container-dependent](layout.md#building-a-band), since
such a band collapses to zero height. It warns about each unknown name that
is neither reserved nor registered nor a near miss.

Every diagnostic names the file, the node path, and the property.
