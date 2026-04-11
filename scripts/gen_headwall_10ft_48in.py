"""
Generate two PDFs for the 10ft / 48in pipe headwall regression test case:

  1. d89a.layout.headwall.10ft.48in.pipe.pdf  — the drawing (input to pipeline)
  2. vista.headwall.10ft.48inpipe.barlist.pdf  — the barlist (gold reference)

Quantities are deliberately different from the 8ft/36in case so the model cannot
pattern-match to Example 20 — it must read and compute from this drawing.

Computed from dimensions:
  L = 10ft = 120in  H = 7-6  T = 12in  W = 6-8  B = 5-0  C = 1-8  F = 1-0
  Pipe: 48in diameter     Hoop OD = 54in = 4-6     Lap = 3-0 (#6 @48xdb)
  c BARS: #5 @ 9          d BARS: #6 @ 8

Bar groups (11 total):
  11  #4  bottom mat bars @12oc         (floor(120/12)+1 = 11)
  15  #6  D-bars top invert @8oc        (120/8 = 15, explicit callout)
  18  #4  Foundation Horz               (explicit callout — 18 bars, cut 10-6)
   2  #6  Hoops mk 600                  (2 per culvert, OD=4-6, lap=3-0)
  10  #5  Pipe Opening Bars             (explicit callout)
  10  #4  Vert @12oc                    (120/12 = 10, explicit callout)
  14  #5  C-bars Vert @9oc mk 500       (ceil(120/9) = 14, explicit callout)
  28  #4  Wall horz                     (explicit callout — scaled from H=7-6)
   3  #5  Top of wall                   (always 3 per drawing convention)
  10  #4  Wall spreaders mk 401         (1 per LF = 10 for 10ft wall)
  10  #4  Standees mk 400               (1 per LF = 10 for 10ft wall)
"""

import math
from pathlib import Path
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.lib import colors

OUT_DIR = Path(__file__).parent.parent / "data" / "gold" / "extended_examples.left"
LAYOUT_PDF  = OUT_DIR / "d89a.layout.headwall.10ft.48in.pipe.pdf"
BARLIST_PDF = OUT_DIR / "vista.headwall.10ft.48inpipe.barlist.pdf"

W_PAGE, H_PAGE = letter   # 612 x 792 pt


# ─────────────────────────────────────────────────────────────────────────────
# helpers
# ─────────────────────────────────────────────────────────────────────────────

def hline(c, x1, y, x2, lw=0.5, **_):
    c.setLineWidth(lw)
    c.line(x1, y, x2, y)

def vline(c, x, y1, y2, lw=0.5, **_):
    c.setLineWidth(lw)
    c.line(x, y1, x, y2)

def box(c, x, y, w, h, lw=0.7):
    c.setLineWidth(lw)
    c.rect(x, y, w, h)

def label(c, x, y, text, size=8, align="left", bold=False):
    font = "Helvetica-Bold" if bold else "Helvetica"
    c.setFont(font, size)
    if align == "center":
        c.drawCentredString(x, y, text)
    elif align == "right":
        c.drawRightString(x, y, text)
    else:
        c.drawString(x, y, text)

def leader(c, x1, y1, x2, y2, lw=0.4):
    """Simple elbow leader line."""
    c.setLineWidth(lw)
    c.line(x1, y1, x1, y2)
    c.line(x1, y2, x2, y2)


# ─────────────────────────────────────────────────────────────────────────────
# DRAWING / LAYOUT PDF
# ─────────────────────────────────────────────────────────────────────────────

def make_layout_pdf():
    c = canvas.Canvas(str(LAYOUT_PDF), pagesize=letter)

    # ── Title block ──────────────────────────────────────────────────────────
    c.setLineWidth(1.2)
    c.rect(30, H_PAGE - 80, W_PAGE - 60, 55)

    # logo placeholder
    label(c, 45, H_PAGE - 35, "VISTA", size=18, bold=True)
    label(c, 45, H_PAGE - 50, "Steel Company", size=8)

    # center title
    label(c, W_PAGE / 2, H_PAGE - 30, "SB County — Oak Valley Road", size=11, bold=True, align="center")
    label(c, W_PAGE / 2, H_PAGE - 44, "Headwall D89a Cal Trans Standard 2025", size=10, align="center")

    # top-right info
    label(c, W_PAGE - 45, H_PAGE - 30, "3-18-26",        size=8, align="right")
    label(c, W_PAGE - 45, H_PAGE - 42, "Detailed:",      size=8, align="right")
    label(c, W_PAGE - 45, H_PAGE - 54, "Dane Rios",      size=8, align="right")
    label(c, W_PAGE - 45, H_PAGE - 66, "805-680-7661",   size=8, align="right")

    # left badge
    label(c, 45, H_PAGE - 64, "10ft long",  size=9, bold=True)
    label(c, 45, H_PAGE - 76, "48in Pipe",  size=9, bold=True)

    # ── Parameter table (top-right quadrant) ─────────────────────────────────
    tx, ty = 360, H_PAGE - 120
    row_h = 13
    col_w  = 110
    params = [
        ("H",         "7\u2019\u20136\u201d"),
        ("T",         '12"'),
        ("W",         "6\u2019\u20138\u201d"),
        ("C",         "1\u2019\u20138\u201d"),
        ("B",         "5\u2019\u20130\u201d"),
        ("F",         "1\u2019\u20130\u201d"),
        ('"c" BARS',  "#5 \u00d7 9"),
        ('"d" BARS',  "#6 \u00d7 8"),
        ("* Conc CY/LF", "0.63"),
        ("* Reinf LB/LF", "71"),
    ]
    for i, (k, v) in enumerate(params):
        y_row = ty - i * row_h
        box(c, tx, y_row - 2, col_w, row_h, lw=0.4)
        label(c, tx + 4, y_row + 2, k, size=7.5)
        label(c, tx + col_w - 4, y_row + 2, v, size=7.5, align="right")

    # CASE I row
    case_y = ty - len(params) * row_h
    box(c, tx, case_y - row_h, col_w, row_h * 2, lw=0.4)
    label(c, tx + 4, case_y + 2,        "**CASE I  Ser (q\u2019o, B\u2019)",  size=6.5)
    label(c, tx + col_w - 4, case_y + 2, "1.45, 6.20", size=6.5, align="right")
    label(c, tx + 4, case_y - row_h + 4, "         Str (q\u2019o, B\u2019)",  size=6.5)
    label(c, tx + col_w - 4, case_y - row_h + 4, "3.10, 3.50", size=6.5, align="right")

    # ── TYPICAL SECTION drawing area ─────────────────────────────────────────
    # Coordinate origin for the section: (sx, sy) = lower-left of the drawing area
    sx, sy = 55, 120
    # Scale: 1ft = 28pt  (10ft wall fits ~280pt, page width ~500pt available)
    # Cross-section is oriented: width = footing (W=6-8) in X, height = H+footing in Y
    scale = 24   # pt per foot

    # Footing geometry (W=6'-8" wide, ~2ft deep)
    fw   = 6.67 * scale   # footing width  = 6-8 = 6.67ft
    fh   = 2.2  * scale   # footing height (C+T/2 ish)
    # Wall geometry  (T=12" wide, H=7'-6" tall)
    ww   = 1.0  * scale   # wall width = 1ft
    wh   = 7.5  * scale   # wall height

    # Center wall on footing
    wx   = sx + (fw - ww) / 2
    wy   = sy + fh

    # Pipe (48in dia = 4ft)
    pipe_r = 2.0 * scale
    pipe_cx = sx + fw / 2
    pipe_cy = sy + fh - 0.3 * scale   # near top of footing

    # Draw footing
    c.setLineWidth(1.2)
    c.setFillColor(colors.HexColor("#f0f0f0"))
    c.rect(sx, sy, fw, fh, fill=1, stroke=1)
    c.setFillColor(colors.black)

    # Draw wall
    c.setLineWidth(1.2)
    c.setFillColor(colors.HexColor("#e8e8e8"))
    c.rect(wx, wy, ww, wh, fill=1, stroke=1)
    c.setFillColor(colors.black)

    # Draw pipe opening (white circle)
    c.setLineWidth(1.0)
    c.setFillColor(colors.white)
    c.circle(pipe_cx, pipe_cy, pipe_r, fill=1, stroke=1)
    c.setFillColor(colors.black)

    # Top of page label
    label(c, sx + fw / 2, wy + wh + 14, "T", size=8, align="center")
    c.setLineWidth(0.4)
    c.line(sx + fw/2 - 20, wy + wh + 10, sx + fw/2 + 20, wy + wh + 10)
    label(c, sx + fw / 2 + 25, wy + wh + 8, '12"', size=7)

    # Dimension: 1ft min above
    label(c, sx + fw + 12, wy + wh + 20, "1\u2019\u20130\"", size=7)
    label(c, sx + fw + 12, wy + wh + 10, "Min", size=7)
    c.setLineWidth(0.3)
    c.line(sx + fw + 10, wy + wh, sx + fw + 10, wy + wh + 22)

    # H dimension line (right side of wall)
    dim_x = sx + fw + 30
    c.setLineWidth(0.4)
    c.line(dim_x, wy, dim_x, wy + wh)
    c.line(dim_x - 4, wy, dim_x + 4, wy)
    c.line(dim_x - 4, wy + wh, dim_x + 4, wy + wh)
    label(c, dim_x + 6, wy + wh/2, "DESIGN", size=6.5)
    label(c, dim_x + 6, wy + wh/2 - 10, '"H"', size=6.5)
    label(c, dim_x + 6, wy + wh/2 - 20, "H\u2081", size=6.5)
    label(c, dim_x + 40, wy + wh/2 + 5, "= 7ft 6in", size=7)
    label(c, dim_x + 40, wy + wh/2 - 8, "= 8ft 6in", size=6.5)

    # F dimension (footing below pipe)
    label(c, sx - 40, sy + 10, "= 1ft", size=7)
    c.setLineWidth(0.4)
    c.line(sx - 6, sy, sx - 6, sy + fh * 0.35)

    # C and B dimension labels below footing
    label(c, sx + 2, sy - 12, "C", size=7)
    label(c, sx + fw/2, sy - 12, "B = 5ft", size=7, align="center")
    label(c, sx + fw - 2, sy - 12, "W = 6ft 8in", size=7, align="right")
    c.setLineWidth(0.4)
    hline(c, sx, sy - 6, sx + fw, lw=0.4)

    # "TYPICAL SECTION" label
    label(c, sx + fw / 2, sy - 30, "TYPICAL SECTION", size=11, bold=True, align="center")
    hline(c, sx, sy - 33, sx + fw, lw=0.8)

    # ── Callout text (leader lines + text) ───────────────────────────────────
    # Place callouts to the left and right of the section

    # right-side callouts
    rx = sx + fw + 80
    c.setLineWidth(0.35)

    def rcallout(cy_src, cy_txt, txt, sub=""):
        leader(c, sx + fw + 5, cy_src, rx - 3, cy_txt, lw=0.35)
        label(c, rx, cy_txt + 2, txt, size=7.5)
        if sub:
            label(c, rx, cy_txt - 8, sub, size=7)

    rcallout(wy + wh - 6,  wy + wh + 44,  "#5, Tot 3 ALONG", sub="TOP OF WALL")
    rcallout(wy + wh * 0.75, wy + wh * 0.75 + 6, "#4 @ 12", sub="22#4 ... see 28#4 (11ft) wall horz")

    # right mid
    label(c, rx, wy + wh * 0.55 + 4, "mk 500", size=7.5, bold=True)
    label(c, rx, wy + wh * 0.55 - 7, '"c" BARS', size=7.5)
    c.line(wx + ww + 2, wy + wh * 0.55, rx - 3, wy + wh * 0.55)

    # right lower
    rcallout(pipe_cy + pipe_r * 0.4,  pipe_cy + pipe_r + 20,
             "15 #6 @8oc (6-8)", sub='"d" BARS')
    rcallout(sy + 6,  sy + 16,
             "#4 @ 12", sub="14 #4 (7ft 6in)")

    # left-side callouts
    lx = sx - 85

    def lcallout(cy_src, cy_txt, txt, sub=""):
        leader(c, sx - 3, cy_src, lx + 78, cy_txt, lw=0.35)
        label(c, lx, cy_txt + 2, txt, size=7.5)
        if sub:
            label(c, lx, cy_txt - 8, sub, size=7)

    lcallout(wy + wh * 0.85, wy + wh * 0.85 + 4, "10 #4 Verts", sub="(9-0)")
    lcallout(wy + wh * 0.40, wy + wh * 0.40,     "#4 BARS")

    # pipe hoop annotation
    hoop_y = pipe_cy + pipe_r + 12
    label(c, sx + fw / 2, hoop_y + 14, "4\u2019\u20136\u201d OD", size=7.5, align="center")
    label(c, sx + fw / 2 + pipe_r + 8, pipe_cy + 5, "3\u2019\u20130\u201d Lap", size=7)
    label(c, lx, hoop_y, "2 #6 Hoops mk 600", size=7.5)
    c.line(lx + 76, hoop_y + 3, sx + fw/2 - pipe_r - 2, pipe_cy + 5)

    # Height plus label (right margin)
    label(c, sx + fw + 110, wy + wh / 2, "Height plus 1ft for H1", size=7)

    # ── Explicit callout block (below the section, left margin) ──────────────
    # This block is the critical text the pipeline reads from the drawing.
    bx, by = 30, 108
    label(c, bx, by, "mk 500", size=7.5, bold=True)
    by -= 11; label(c, bx, by, "14 #5 C-bars Vert @9oc mk 500", size=7.5)
    by -= 11; label(c, bx, by, "10 #4 Verts (9-0)", size=7.5)
    by -= 11; label(c, bx, by, "15 #6 @8oc (6-8)", size=7.5)
    by -= 11; label(c, bx, by, "18 #4 (10-6)", size=7.5)
    by -= 11; label(c, bx, by, "28 #4 (11-0) wall horz", size=7.5)

    c.save()
    print(f"Created: {LAYOUT_PDF}")


# ─────────────────────────────────────────────────────────────────────────────
# BARLIST PDF
# ─────────────────────────────────────────────────────────────────────────────

BAR_ROWS = [
    # qty, size, cut,       mark,  description,          shape_note
    (11,  "#4",  "6-8",    "",    "bottom mat bars @12oc",  "straight"),
    (15,  "#6",  "6-8",    "",    "D-bars top invert @8oc", "straight"),
    (18,  "#4",  "10-6",   "",    "Foundation Horz",        "straight"),
    ( 2,  "#6",  "4-6 OD 3-0 Lap","600", "Hoops mk 600",   "ring"),
    (10,  "#5",  "6-8",    "",    "Pipe Opening Bars",      "straight"),
    (10,  "#4",  "9-0",    "",    "Vert @12oc",             "straight"),
    (14,  "#5",  "8-4",    "500", "C-bars Vert @9oc mk 500","cbar"),
    (28,  "#4",  "11-0",   "",    "Wall horz",              "straight"),
    ( 3,  "#5",  "11-0",   "",    "Top of wall",            "straight"),
    (10,  "#4",  "0-10 (legs 0-8 ea)", "401", "Wall spreaders mk 401", "ubar"),
    (10,  "#4",  "0-5 (legs 0-7 ea)", "400", "Standees mk 400",       "standee"),
]

# C-bar dims for row index 6 (mk 500)
CBAR_DIMS = "8-4   c = 1-4\n       R=0-9   d = 1-4"

def draw_straight(c, x, y, length=40):
    c.setLineWidth(1.2)
    c.line(x, y, x + length, y)

def draw_ring(c, x, y, r=12):
    c.setLineWidth(1.2)
    c.circle(x + r, y, r, fill=0, stroke=1)
    # lap gap indicator
    c.setLineWidth(0.6)
    c.line(x + r + r * 0.7, y - r * 0.7, x + r + r * 1.1, y - r * 1.1)

def draw_ubar(c, x, y, w=22, h=14):
    c.setLineWidth(1.2)
    c.line(x, y + h, x, y)
    c.arc(x, y - 4, x + w, y + 4, startAng=180, extent=180)
    c.line(x + w, y, x + w, y + h)

def draw_cbar(c, x, y, main=30, ret=10):
    """Rough C-bar shape."""
    c.setLineWidth(1.2)
    c.line(x, y, x + ret, y)            # top return
    c.line(x + ret, y, x + ret, y - main)  # main leg
    c.arc(x + ret - 6, y - main - 4, x + ret + 6, y - main + 4,
          startAng=270, extent=90)       # bottom curve
    c.line(x + ret + 3, y - main - 4, x + ret + 3 + 8, y - main - 4)  # bottom return

def draw_standee(c, x, y, w=20, h=16):
    """Inverted U (standee / chair)."""
    c.setLineWidth(1.2)
    c.line(x, y - h, x, y)              # left leg
    c.line(x, y, x + w, y)             # top bar
    c.line(x + w, y, x + w, y - h)     # right leg
    # feet
    c.line(x - 5, y - h, x + 5, y - h)
    c.line(x + w - 5, y - h, x + w + 5, y - h)
    # slab line
    c.setLineWidth(0.4)
    c.setDash([3, 2])
    c.line(x - 8, y - h + 4, x + w + 8, y - h + 4)
    c.setDash([])


def make_barlist_pdf():
    c = canvas.Canvas(str(BARLIST_PDF), pagesize=letter)

    # ── Title block ───────────────────────────────────────────────────────────
    box(c, 30, H_PAGE - 110, W_PAGE - 60, 82)

    label(c, 46, H_PAGE - 40,  "VISTA",          size=22, bold=True)
    label(c, 46, H_PAGE - 56,  "Steel Company",  size=9)

    label(c, W_PAGE / 2, H_PAGE - 36, "10ft Long Headwall", size=18, bold=True, align="center")
    label(c, W_PAGE / 2, H_PAGE - 52, "total of 1",         size=10, align="center")

    label(c, W_PAGE - 46, H_PAGE - 38, "For SB County Oak Valley",  size=8, align="right")
    label(c, W_PAGE - 46, H_PAGE - 51, "3-18-26",                   size=8, align="right")
    label(c, W_PAGE - 46, H_PAGE - 64, "Straight Headwall",         size=8, align="right")
    label(c, W_PAGE - 46, H_PAGE - 77, "1 pipe 48in",               size=8, align="right")

    # side panel info
    label(c, W_PAGE - 160, H_PAGE - 90,  "D89a",               size=8)
    label(c, W_PAGE - 160, H_PAGE - 102, "Straight Headwall",  size=8)
    label(c, W_PAGE - 160, H_PAGE - 114, "1 pipe 48in",        size=8)
    label(c, W_PAGE - 160, H_PAGE - 126, "H= 7-6",             size=8)

    # ── Bar rows ──────────────────────────────────────────────────────────────
    row_y   = H_PAGE - 145
    row_gap = 56
    col_qty    = 50
    col_size   = 80
    col_sketch = 130
    col_dim    = 235
    col_desc   = 310

    # header rule
    hline(c, 30, row_y + 10, W_PAGE - 30)

    for i, (qty, size, cut, mark, desc, shape) in enumerate(BAR_ROWS):
        y = row_y - i * row_gap
        if y < 60:
            c.showPage()
            y = H_PAGE - 80

        # qty + size
        label(c, col_qty,  y, f"{qty} {size}", size=11, bold=True)

        # sketch
        sx_sk = col_sketch
        if shape == "straight":
            draw_straight(c, sx_sk, y + 4, length=45)
            label(c, sx_sk + 18, y + 8, cut, size=7.5, align="center")
        elif shape == "ring":
            draw_ring(c, sx_sk, y - 6)
            label(c, sx_sk + 2,  y + 10, "4\u2019\u20136\u201d OD", size=7.5)
            label(c, sx_sk + 28, y - 2,  "3\u2019\u20130\u201d Lap", size=7)
        elif shape == "ubar":
            draw_ubar(c, sx_sk, y + 4)
            label(c, sx_sk + 10, y + 14, cut.split("(")[0].strip(), size=7.5, align="center")
            label(c, sx_sk - 6,  y - 14, "0-8", size=7)
            label(c, sx_sk + 28, y - 14, "0-8", size=7)
        elif shape == "cbar":
            draw_cbar(c, sx_sk, y + 8)
            label(c, sx_sk + 42, y + 8,  "8-4", size=7.5)
            label(c, sx_sk + 42, y - 2,  "c = 1-4", size=7)
            label(c, sx_sk + 2,  y - 16, "R=0-9", size=7)
            label(c, sx_sk + 42, y - 16, "d = 1-4", size=7)
        elif shape == "standee":
            draw_standee(c, sx_sk, y + 4)
            label(c, sx_sk + 10, y + 8,  "0-5", size=7.5, align="center")
            label(c, sx_sk - 8,  y - 12, "0-7", size=7)
            label(c, sx_sk + 28, y - 12, "0-7", size=7)
            label(c, sx_sk + 2,  y - 22, "1-0", size=7)
            label(c, sx_sk + 22, y - 22, "1-0", size=7)

        # mark label if present
        if mark:
            label(c, col_desc, y, f"{desc}",       size=9)
        else:
            label(c, col_desc, y, desc,             size=9)

        # horizontal divider
        hline(c, 30, y - row_gap * 0.45, W_PAGE - 30, lw=0.25)

    c.save()
    print(f"Created: {BARLIST_PDF}")


if __name__ == "__main__":
    make_layout_pdf()
    make_barlist_pdf()
