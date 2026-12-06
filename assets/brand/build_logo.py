"""Build the derived brand SVGs from parlarr-mark.svg: the two app-tile badges and the two lockups.

The wordmark letterforms are converted to outlined paths from Geist Bold (SIL OFL 1.1), so the
lockups need no font at render time. Run this after changing the mark or the product name, then
run scripts/render_brand.sh to refresh the PNG and ICO exports:

    uv run --no-project --with fonttools==4.69.1 python assets/brand/build_logo.py \
        [--name NAME] [--font Geist-Bold.ttf]

Without --font the pinned Geist release is downloaded from its GitHub repository and checked
against the SHA-256 below.
"""

import argparse
import hashlib
import io
import pathlib
import re
import textwrap
import urllib.request
import zipfile
from xml.sax.saxutils import escape

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

HERE = pathlib.Path(__file__).resolve().parent
FONT_URL = "https://github.com/vercel/geist-font/releases/download/v1.9.2/geist-font-v1.9.2.zip"
FONT_SHA256 = "15f066d58dcb99fb10014a49913009fdaf41e464cfb8851a44b44e593c95d3d8"
FONT_MEMBER = "geist-font/Geist/ttf/Geist-Bold.ttf"

MARK_BOX = (24, 96, 496, 416)  # visible extent of the fish inside the 512 x 512 mark
CAP = 176  # wordmark cap height: 55 % of the fish height
GAP = 64  # space between the snout and the first letter
TRACK = -10  # extra letter spacing in font units (1000 per em)
PAD = 16  # margin around the lockup artwork
FG = {"parlarr-logo.svg": "#F6F7F9", "parlarr-logo-light.svg": "#14161A"}
BADGE_BG = "#141D3A"
# (file, corner radius, fish scale, comment). The rounded badge has transparent corners, for
# Unraid and the "any" PWA icons. The square badge is full-bleed, for the
# apple-touch-icon and the maskable PWA icons: the platform masks it, and at 0.7 the corners of
# the fish's bounding box stay inside the maskable safe zone (a centred circle, 80 % of the width).
BADGES = (
    ("parlarr-badge.svg", 112, 0.86, "rounded app tile"),
    (
        "parlarr-badge-square.svg",
        0,
        0.7,
        "full-bleed square tile, fish inside the maskable safe zone",
    ),
)


def load_font(path: str | None) -> TTFont:
    if path:
        return TTFont(path)
    data = urllib.request.urlopen(FONT_URL, timeout=120).read()
    if hashlib.sha256(data).hexdigest() != FONT_SHA256:
        raise SystemExit(f"{FONT_URL} does not match the pinned SHA-256")
    return TTFont(io.BytesIO(zipfile.ZipFile(io.BytesIO(data)).read(FONT_MEMBER)))


def kerning(font: TTFont, left: str, right: str) -> int:
    """Sum the first-glyph x-advance adjustments of the GPOS 'kern' lookups.

    Handles PairPos formats 1 and 2, which is what Geist uses.
    """
    gpos = font["GPOS"].table
    lookups = sorted(
        {
            i
            for fr in gpos.FeatureList.FeatureRecord
            if fr.FeatureTag == "kern"
            for i in fr.Feature.LookupListIndex
        }
    )
    total = 0
    for i in lookups:
        for st in gpos.LookupList.Lookup[i].SubTable:
            st = getattr(st, "ExtSubTable", st)
            glyphs = st.Coverage.glyphs
            if left not in glyphs:
                continue
            value = None
            if st.Format == 1:
                for rec in st.PairSet[glyphs.index(left)].PairValueRecord:
                    if rec.SecondGlyph == right:
                        value = rec.Value1
            else:
                c1 = st.ClassDef1.classDefs.get(left, 0)
                c2 = st.ClassDef2.classDefs.get(right, 0)
                value = st.Class1Record[c1].Class2Record[c2].Value1
            if value is not None:
                total += getattr(value, "XAdvance", 0) or 0
                break  # the first matching subtable of a lookup wins
    return total


def wordmark(
    font: TTFont, name: str, x0: float, baseline: float
) -> tuple[str, tuple[float, float, float, float]]:
    """Return the outlined path data of `name` and its bounding box, cap height scaled to CAP."""
    scale = CAP / font["OS/2"].sCapHeight
    glyphset = font.getGlyphSet()
    cmap = font.getBestCmap()
    missing = sorted({ch for ch in name if ord(ch) not in cmap})
    if missing:
        raise SystemExit(f"the font has no glyph for {missing}")
    names = [cmap[ord(ch)] for ch in name]
    svg_pen = SVGPathPen(glyphset, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip("."))
    bounds = BoundsPen(glyphset)
    advance = 0.0
    for i, glyph in enumerate(names):
        transform = (scale, 0, 0, -scale, x0 + advance * scale, baseline)
        glyphset[glyph].draw(TransformPen(svg_pen, transform))
        glyphset[glyph].draw(TransformPen(bounds, transform))
        advance += glyphset[glyph].width + TRACK
        if i + 1 < len(names):
            advance += kerning(font, glyph, names[i + 1])
    return svg_pen.getCommands(), bounds.bounds


def mark_shapes() -> str:
    """The drawing elements of parlarr-mark.svg, without its svg wrapper, title and comments."""
    text = (HERE / "parlarr-mark.svg").read_text()
    inner = re.search(r"<svg[^>]*>(.*)</svg>", text, re.DOTALL).group(1)
    inner = re.sub(r"\s*<(title)>.*?</\1>|\s*<!--.*?-->", "", inner, flags=re.DOTALL)
    return textwrap.dedent(inner).strip()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--name", default="Parlarr", help="product name to set as the wordmark")
    ap.add_argument("--font", help="path to Geist-Bold.ttf (default: download the pinned release)")
    args = ap.parse_args()
    shapes = mark_shapes()
    title = escape(args.name)

    cx, cy = (MARK_BOX[0] + MARK_BOX[2]) / 2, (MARK_BOX[1] + MARK_BOX[3]) / 2
    for filename, rx, scale, comment in BADGES:
        tx, ty = 256 - scale * cx, 256 - scale * cy
        corner = f' rx="{rx}"' if rx else ""
        (HERE / filename).write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img">\n'
            f"  <title>{title}</title>\n"
            f"  <!-- Generated by build_logo.py from parlarr-mark.svg: {comment}. -->\n"
            f'  <rect width="512" height="512"{corner} fill="{BADGE_BG}"/>\n'
            f'  <g transform="translate({tx:g} {ty:g}) scale({scale:g})">\n'
            f"{textwrap.indent(shapes, '    ')}\n"
            "  </g>\n"
            "</svg>\n"
        )

    font = load_font(args.font)
    path, (_, y_min, x_max, y_max) = wordmark(font, args.name, MARK_BOX[2] + GAP, cy + CAP / 2)
    left, top = MARK_BOX[0] - PAD, min(MARK_BOX[1], y_min) - PAD
    width, height = x_max + PAD - left, max(MARK_BOX[3], y_max) + PAD - top
    view_box = " ".join(f"{v:g}" for v in (left, round(top, 1), round(width, 1), round(height, 1)))
    for filename, fg in FG.items():
        (HERE / filename).write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}" role="img">\n'
            f"  <title>{title}</title>\n"
            "  <!-- Generated by build_logo.py: parlarr-mark.svg plus the name outlined from"
            " Geist Bold (OFL-1.1). -->\n"
            f"{textwrap.indent(shapes, '  ')}\n"
            f'  <path fill="{fg}" d="{path}"/>\n'
            "</svg>\n"
        )


if __name__ == "__main__":
    main()
