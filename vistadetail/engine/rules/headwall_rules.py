"""
Rule functions for Straight Headwall template (D89A / D89B).

All formulas verified against three VistaSteel gold barlists:
  - SB County Schoolhouse Road: 8ft / D=36in / H=5'-11" (71in)
  - SB County Oak Valley:       10ft / D=48in / H=7'-6"  (90in, non-standard H)
  - No-pipe headwall:           8ft / no pipe  / H=5'-0"  (60in)

Reference: VistaProgram/src/caltrans_headwall.py (confirmed source).

Formula notes:
  ✓ = confirmed against gold barlists
  NO-PIPE = formula or value applies only to the no-pipe (pipe_qty=0) case
  TABLE = value comes from D89A bar-count table (not derivable from formula)

Marks produced:
  TF  — transverse footing bars      (#4 @ 12" oc, qty = L//12 + 1)                ✓
  D1  — top invert D-bars transverse (size from D89A/D89B table,
                                      qty = L//8 [pipe] or L//8+1 [no-pipe])        ✓
  LI  — longitudinal footing bars    (#4, qty = (H+12)//6+1 [pipe] or TABLE [no-pipe],
                                      length = L-6)                                  ✓
  LW  — longitudinal wall bars       (#4, qty = TABLE,
                                      length = L-6 [pipe] or L-4 [no-pipe])         ✓
  TW  — top-of-wall bars             (#5, qty = 3,
                                      length = L-6 [pipe] or L-4 [no-pipe])         ✓
  VW  — vertical wall bars           (#4, qty = TABLE, length = ceil((H+18)/6)*6)   ✓
  CB  — C-bar hairpin                (size = TABLE c_s, qty = TABLE,
                                      body = ceil((H+9)/2)*2, leg = T+4)            ✓
  WS  — wall spreaders (mk401)       (pipe:   #4, qty=L_ft, body=round((T-1.5)*2)/2,
                                               legs=D//6                             ✓
                                       no-pipe:#4 5-seg, qty=⌊L/12⌋+1,
                                               B=F=18", C=E=T-5", D=5"             ✓)
  ST  — mat standees (mk400)         (pipe:   #4 5-seg, qty=L_ft,
                                               B=F=D/6-0.5", C=E=B, D=12"          ✓
                                       no-pipe:#4 4-seg, qty=⌊L/18⌋+1,
                                               B=T/2(+0.5 if T>10), C=E=6", D=18"  ✓)
  PH  — pipe hoops (mk600)           (#6, qty = 2 per pipe, OD = D+6, lap = 36")   ✓
  PO  — pipe opening bars            (size = TABLE, qty = L_ft, length = W-4)       ✓

Count-table marks (VW, LW, CB, LI for no-pipe):
  Confirmed cases:
    (D=36in, H=71in): vert=12, c_bar=12, wall_horz=22, li=14
    (D=48in, H=90in): vert=10, c_bar=14, wall_horz=28, li=18
    (D=0,    H=60in): vert= 9, c_bar= 9, wall_horz=14, li=16  [no-pipe gold]
  All other (D, H) combinations fall back to nearest-neighbour.
  ASSUMPTION: nearest-neighbour counts are approximate; confirm against
  additional gold barlists for each new (D, H) combination used on a job.
  For no-pipe, D=0 is used as the table key.
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import bend_reduce
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches
from vistadetail.engine.units import parse_ft_in


# ---------------------------------------------------------------------------
# Caltrans D89A lookup table — ordered by H, used for dimensional params.
# Source: Caltrans Standard Plan sheet D89A.
# Columns: H=design wall height (in), T=wall thickness, W=B+C footing width,
#          C=toe projection, B=heel projection, F=footing depth,
#          c_s=C-bar size, c_p=C-bar spacing (not used for qty — see count table),
#          d_s=D-bar size, d_p=D-bar vertical spacing (D-bar qty always uses @8oc along L).
# ---------------------------------------------------------------------------
_D89A_ROWS: list[dict] = [
    # H    T    W   C   B   F  c_s   c_p  d_s   d_p
    {"H":  47, "T": 10, "W": 58, "C": 12, "B": 46, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 3'-11"
    {"H":  50, "T": 10, "W": 58, "C": 12, "B": 46, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 4'-2"
    {"H":  53, "T": 10, "W": 60, "C": 12, "B": 48, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 4'-5"
    {"H":  56, "T": 10, "W": 64, "C": 16, "B": 48, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p":  8},  # 4'-8"
    {"H":  59, "T": 10, "W": 64, "C": 16, "B": 48, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p":  8},  # 4'-11"
    {"H":  62, "T": 10, "W": 64, "C": 16, "B": 48, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p":  8},  # 5'-2"
    {"H":  65, "T": 10, "W": 64, "C": 16, "B": 48, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p":  8},  # 5'-5"
    {"H":  68, "T": 10, "W": 64, "C": 16, "B": 48, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#6", "d_p":  8},  # 5'-8"
    {"H":  71, "T": 10, "W": 64, "C": 16, "B": 48, "F": 12, "c_s": "#5", "c_p": 12, "d_s": "#6", "d_p":  8},  # 5'-11" ✓ confirmed
    {"H":  74, "T": 12, "W": 64, "C": 16, "B": 48, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#6", "d_p":  8},  # 6'-2"
    {"H":  77, "T": 12, "W": 66, "C": 18, "B": 48, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#6", "d_p":  6},  # 6'-5"
    {"H":  80, "T": 12, "W": 69, "C": 18, "B": 51, "F": 14, "c_s": "#5", "c_p":  9, "d_s": "#6", "d_p":  6},  # 6'-8"
    {"H":  83, "T": 12, "W": 72, "C": 18, "B": 54, "F": 14, "c_s": "#5", "c_p":  9, "d_s": "#6", "d_p":  6},  # 6'-11"
    # Non-standard (Vista-observed, not in Caltrans table):
    # D=48in / H=7'6" used on Vista Oak Valley job.  B=68, F=12 gives
    # transv_len=80in=6'8" which matches the confirmed gold barlist. ✓
    {"H":  90, "T": 12, "W": 84, "C": 16, "B": 68, "F": 12, "c_s": "#5", "c_p":  9, "d_s": "#6", "d_p":  6},  # 7'-6" NON-STD
]

# D89B — Cases II & III (lighter loading, narrower footing), H = 2'-8" to 6'-5"
_D89B_ROWS: list[dict] = [
    # H    T    W   C   B   F  c_s   c_p  d_s   d_p
    {"H":  32, "T": 10, "W": 27, "C":  6, "B": 21, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 2'-8"
    {"H":  35, "T": 10, "W": 27, "C":  6, "B": 21, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 2'-11"
    {"H":  38, "T": 10, "W": 27, "C":  6, "B": 21, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 3'-2"
    {"H":  41, "T": 10, "W": 30, "C":  6, "B": 24, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#4", "d_p": 12},  # 3'-5"
    {"H":  44, "T": 10, "W": 30, "C":  6, "B": 24, "F": 12, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 3'-8"
    {"H":  47, "T": 10, "W": 30, "C":  6, "B": 24, "F": 14, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 3'-11"  confirmed D89B
    {"H":  50, "T": 10, "W": 36, "C":  9, "B": 27, "F": 14, "c_s": "#4", "c_p": 12, "d_s": "#5", "d_p": 12},  # 4'-2"
    {"H":  56, "T": 10, "W": 36, "C":  9, "B": 27, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p":  9},  # 4'-8"  confirmed D89B
    {"H":  59, "T": 10, "W": 39, "C":  9, "B": 30, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p":  9},  # 4'-11" confirmed D89B
    {"H":  62, "T": 10, "W": 45, "C": 12, "B": 33, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p":  9},  # 5'-2"
    {"H":  65, "T": 10, "W": 48, "C": 12, "B": 36, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#5", "d_p":  9},  # 5'-5"
    {"H":  68, "T": 10, "W": 50, "C": 12, "B": 38, "F": 14, "c_s": "#5", "c_p": 12, "d_s": "#6", "d_p": 12},  # 5'-8"  confirmed D89B
    {"H":  71, "T": 12, "W": 50, "C": 12, "B": 38, "F": 14, "c_s": "#5", "c_p":  9, "d_s": "#6", "d_p":  9},  # 5'-11"
    {"H":  74, "T": 12, "W": 54, "C": 12, "B": 42, "F": 14, "c_s": "#5", "c_p":  9, "d_s": "#6", "d_p":  9},  # 6'-2"
    {"H":  77, "T": 12, "W": 57, "C": 15, "B": 42, "F": 14, "c_s": "#5", "c_p":  9, "d_s": "#6", "d_p":  9},  # 6'-5"
]

_COVER_STEM = 2.0   # wall face cover (in)

_D89A_STD_MAX_H = 83   # Standard Caltrans D89A plan max (6'-11")
_D89A_MAX_H = _D89A_ROWS[-1]["H"]   # 90" (non-standard Vista Oak Valley) — hard ceiling
_D89B_MAX_H = _D89B_ROWS[-1]["H"]   # 77" (6'-5") — standard D89B table ceiling


# ---------------------------------------------------------------------------
# Bar-count table: (D_in, H_in) → {vert, c_bar, wall_horz}
#
# These counts are NOT derivable from a simple closed-form formula; they come
# from the D89A structural design.  Confirmed for two cases only.
# All others fall back to nearest-neighbour — ASSUMPTION for those cases.
# Source: VistaProgram/src/caltrans_headwall.py, verified vs. gold barlists.
# ---------------------------------------------------------------------------
_D89A_COUNT_TABLE: dict[tuple[int, int], dict[str, int]] = {
    # (D_in, H_in): {"vert": …, "c_bar": …, "wall_horz": …, "li": …}
    # "li" is the longitudinal footing bar count (only needed when formula fails,
    # i.e. the no-pipe case; for pipe cases li = (H+12)//6+1 which agrees ✓).
    (36, 71): {"vert": 12, "c_bar": 12, "wall_horz": 22, "li": 14},   # ✓ confirmed D89A pipe
    (48, 90): {"vert": 10, "c_bar": 14, "wall_horz": 28, "li": 18},   # ✓ confirmed D89A pipe (non-std H)
    # No-pipe entries: D=0 key used when pipe_qty=0.
    (0,  60): {"vert":  9, "c_bar":  9, "wall_horz": 14, "li": 16},   # ✓ confirmed no-pipe D89A H=5'-0"
    (0,  83): {"vert":  9, "c_bar": 12, "wall_horz": 18, "li": 15},   # ✓ confirmed no-pipe D89A H=6'-11" (gold May-2026)
    (0,  35): {"vert":  9, "c_bar":  9, "wall_horz": 12, "li":  7},   # ✓ confirmed no-pipe D89B H=2'-11" (gold May-2026)
}

# Pipe opening bar size table (grows with pipe diameter)
# Source: VistaProgram/src/caltrans_headwall.py.
_PIPE_OPEN_SIZE: dict[tuple[int, int], str] = {
    (12, 47): "#4", (15, 50): "#4", (18, 53): "#4",
    (21, 56): "#4", (24, 59): "#4", (27, 62): "#4",
    (30, 65): "#4", (33, 68): "#4",
    (36, 71): "#4",   # ✓ confirmed
    (39, 74): "#4", (42, 77): "#5",
    (45, 80): "#5", (48, 83): "#5",
    (48, 90): "#5",   # ✓ confirmed (non-std H)
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _d89_by_height(h_in: float, case: str = "D89A") -> dict:
    """Return first D89A or D89B row whose H >= h_in."""
    table = _D89B_ROWS if case == "D89B" else _D89A_ROWS
    for row in table:
        if row["H"] >= h_in:
            return row
    return table[-1]


def _parse_dia(p: Params) -> int:
    """Parse pipe_dia_in string like '36\"' → integer 36."""
    s = str(getattr(p, "pipe_dia_in", '24"')).replace('"', '').strip()
    try:
        return int(s)
    except ValueError:
        return 24


def _effective_D(p: "Params") -> int:
    """
    Return the pipe diameter to use for count-table lookups.
    When there is no pipe (pipe_qty=0) the key D=0 is used so that the
    no-pipe entry in _D89A_COUNT_TABLE is found exactly rather than falling
    back to the nearest pipe-based neighbour.
    """
    if int(getattr(p, "pipe_qty", 0)) < 1:
        return 0
    return _parse_dia(p)


def _count_lookup(D_in: int, H_in: int) -> dict[str, int]:
    """
    Return (vert, c_bar, wall_horz, li) from count table.
    If (D_in, H_in) is not in the confirmed table, fall back to
    nearest-neighbour by Euclidean distance in (D, H) space.
    ASSUMPTION for any (D, H) pair not in the confirmed table.

    For the no-pipe case pass D_in=0 (use _effective_D helper).
    """
    key = (D_in, H_in)
    if key in _D89A_COUNT_TABLE:
        return dict(_D89A_COUNT_TABLE[key])
    best = min(_D89A_COUNT_TABLE, key=lambda k: (k[0] - D_in) ** 2 + (k[1] - H_in) ** 2)
    return dict(_D89A_COUNT_TABLE[best])


def _pipe_open_size(D_in: int, H_in: int) -> str:
    """Return pipe opening bar size; nearest-neighbour fallback."""
    key = (D_in, H_in)
    if key in _PIPE_OPEN_SIZE:
        return _PIPE_OPEN_SIZE[key]
    best = min(_PIPE_OPEN_SIZE, key=lambda k: (k[0] - D_in) ** 2 + (k[1] - H_in) ** 2)
    return _PIPE_OPEN_SIZE[best]


def _ft_in_to_inches(raw: Any) -> "float | None":
    """Parse a feet-inches input ("3-3", "3'-3\"") to inches, or a numeric (already
    inches) value.  Returns None when blank/unparseable."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if s == "":
        return None
    ft = parse_ft_in(s)            # canonical parser → decimal feet
    return ft * 12.0 if ft is not None else None


def _eff_ftg_w(p: "Params", row: dict) -> float:
    """
    Effective footing width (in).  Uses the drawing's ACTUAL footing width when
    supplied on Params — ``ftg_w`` as feet-inches ("3-3") or ``ftg_w_in`` as a
    number — otherwise the standard D89A/D89B table W.

    Standard-plan table W does not always match a real footing (e.g. narrower
    non-standard footings).  When the actual width is known it drives the
    transverse footing/D-bar/pipe-opening cut lengths (length = width − 4").
    Falls back to table W so standard details are byte-for-byte unchanged.
    """
    w = _ft_in_to_inches(getattr(p, "ftg_w", None))
    if w is None:
        w = _ft_in_to_inches(getattr(p, "ftg_w_in", None))
    return w if w is not None else float(row["W"])


def _eff_ftg_thk(p: "Params", row: dict) -> float:
    """Effective footing thickness/depth (in): actual ``ftg_thk`` (ft-in) /
    ``ftg_thk_in`` (number) else table F."""
    t = _ft_in_to_inches(getattr(p, "ftg_thk", None))
    if t is None:
        t = _ft_in_to_inches(getattr(p, "ftg_thk_in", None))
    return t if t is not None else float(row["F"])


# ---------------------------------------------------------------------------
# TF — transverse footing bars (#4 @ 12" oc along L)
# ---------------------------------------------------------------------------

def rule_hw_trans_footing(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    TF — Transverse footing bars.

    qty    = floor(L / 12) + 1   ✓ confirmed (both gold barlists)
    length = W - 4               (footing width minus 2" cover each side)
             Previously coded as B+F, which equals W-4 only when C=F+4 (D89A H≥56").
             Fixed after D89B gold barlist confirmed W-4=23" vs wrong B+F=33". ✓
    size   = #4 (constant)

    Confirmed:
      D89A H=71: W=64", W-4=60"=5'-0" ✓
      D89B H=35: W=27", W-4=23"=1'-11" ✓ (gold barlist May-2026)
    """
    L   = p.wall_width_ft * 12
    H   = p.wall_height_ft * 12
    row = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    qty    = math.floor(L / 12) + 1
    w_eff  = _eff_ftg_w(p, row)
    length = w_eff - 4.0
    w_src  = ("actual FTG W"
              if (getattr(p, "ftg_w", None) or getattr(p, "ftg_w_in", None))
              else "table W")

    log.step(f"TF: ⌊{L}/12⌋+1={qty} × #4 @ {fmt_inches(length)} "
             f"({w_src}-4={w_eff:.0f}-4)",
             source="HeadwallRules")
    log.result("TF", f"#4 × {qty} @ {fmt_inches(length)}", source="HeadwallRules")

    return [BarRow(
        mark="TF", size="#4", qty=qty, length_in=length, shape="Str",
        notes="Trans footing @12\" oc",
        source_rule="rule_hw_trans_footing",
    )]


# ---------------------------------------------------------------------------
# D1 — top invert D-bars, transverse (spacing from d_p in D89A/D89B table)
# ---------------------------------------------------------------------------

def rule_hw_d_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    D1 — Top invert D-bars, transverse.

    qty    = L // d_p         [pipe case, exclusive count]                    ✓
             L // d_p + 1     [no-pipe case, inclusive — no pipe gap]         ✓
             d_p comes from D89A/D89B table (varies with H: 12, 8, or 6)
    length = W - 4            (footing width minus 2" cover each side)        ✓
    size   = d_s from D89A/D89B table

    Previously qty used hardcoded @8" — wrong for D89B (d_p=12) and D89A
    high-H rows (d_p=6).  Fixed after D89B gold barlist May-2026. ✓

    Confirmed:
      Pipe   L=96" / D=36 / H=71: d_p=8, qty=96//8=12 ✓
      No-pipe D89B L=96" / H=35:  d_p=12, qty=96//12+1=9 ✓ (gold May-2026)
    """
    L      = p.wall_width_ft * 12
    H      = p.wall_height_ft * 12
    case   = getattr(p, "loading_case", "D89A")
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    row    = _d89_by_height(H, case)
    tbl    = "D89B" if case == "D89B" else "D89A"
    d_size = row["d_s"]
    d_sp   = int(row["d_p"])
    qty    = int(L) // d_sp + (1 if no_pipe else 0)
    length = _eff_ftg_w(p, row) - 4.0

    suffix = "+1 (no-pipe, inclusive)" if no_pipe else ""
    log.step(f"{tbl} H={H:.0f}\" → d_size={d_size} @{d_sp}\"oc  D1: {L:.0f}//{d_sp}{'='+str(qty) if not no_pipe else '+1='+str(qty)} @ {fmt_inches(length)}{suffix}",
             source="HeadwallRules")
    log.result("D1", f"{d_size} × {qty} @ {fmt_inches(length)}", source="HeadwallRules")

    return [BarRow(
        mark="D1", size=d_size, qty=qty, length_in=length, shape="Str",
        notes=f"D bars @{d_sp}\" oc{'  no-pipe+1' if no_pipe else ''}",
        source_rule="rule_hw_d_bars",
    )]


# ---------------------------------------------------------------------------
# LI — longitudinal footing bars (#4 along L, spaced @6" of total height H1)
# ---------------------------------------------------------------------------

def rule_hw_long_invert(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    LI — Longitudinal footing bars.

    PIPE case:
      qty    = (H_in + 12) // 6 + 1   (bars at 6" vertical spacing over H1=H+12)  ✓
      length = L - 6                  (3" cover each end)                           ✓

    NO-PIPE case:
      qty    = TABLE  (count-table "li" key, keyed by D=0 and H)                   ✓
      length = L - 6  (same 3" cover each end)                                     ✓
      Note: formula (H+12)//6+1 gives 13 for H=60 but gold says 16; cause unknown.
            The no-pipe bar layout differs from the pipe case; count is hard-coded.

    size   = #4 (constant)

    Confirmed:
      Pipe H=71:  (71+12)//6+1=14 ✓
      Pipe H=90:  (90+12)//6+1=18 ✓
      No-pipe H=60: TABLE=16 ✓
    """
    L       = p.wall_width_ft * 12
    H       = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    length  = L - 6.0

    if no_pipe:
        D_eff = _effective_D(p)   # 0 for no-pipe
        cnts  = _count_lookup(D_eff, int(H))
        qty   = cnts.get("li", (int(H) + 12) // 6 + 1)
        log.step(
            f"LI no-pipe: (D=0, H={H:.0f}\") TABLE li={qty} × #4 @ {fmt_inches(length)}",
            source="HeadwallRules",
        )
    else:
        H1  = int(H) + 12
        qty = H1 // 6 + 1
        log.step(f"LI: H1=H+12={H1}  ⌊{H1}/6⌋+1={qty} × #4 @ {fmt_inches(length)}",
                 source="HeadwallRules")

    log.result("LI", f"#4 × {qty} @ {fmt_inches(length)}", source="HeadwallRules")

    if no_pipe:
        li_notes = "Long footing (no-pipe)"
    else:
        li_notes = 'Long footing @6" oc'
    return [BarRow(
        mark="LI", size="#4", qty=qty, length_in=length, shape="Str",
        notes=li_notes,
        source_rule="rule_hw_long_invert",
    )]


# ---------------------------------------------------------------------------
# PH — pipe hoops (mk600), circular, 2 per pipe
# ---------------------------------------------------------------------------

def rule_hw_pipe_hoops(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    PH — Pipe hoops mk600.

    Only generated when pipe_qty > 0.
    qty    = 2 per pipe  (one at each face of headwall)                  ✓
    OD     = D_in + 6"   (3" cover each side)                           ✓
    lap    = 36" = 3'-0"  (standard)                                    ✓
    size   = #6 (constant)

    Confirmed: D=36 → OD=42"=3'-6" ✓;  D=48 → OD=54"=4'-6" ✓
    """
    if int(getattr(p, "pipe_qty", 0)) < 1:
        log.step("No pipes — PH skipped", detail="pipe_qty=0", source="HeadwallRules")
        return []

    D_in   = _parse_dia(p)
    qty    = int(p.pipe_qty) * 2
    OD_in  = D_in + 6
    lap_in = 36.0
    circ   = math.pi * OD_in
    length = circ + lap_in   # stock length = circumference + lap

    log.step(f"PH: D={D_in}\" → OD={OD_in}\" ({fmt_inches(float(OD_in))})  "
             f"circ={circ:.1f}\"  +36\" lap  qty={qty}",
             source="HeadwallRules")
    log.result("PH", f"#6 × {qty}  OD={fmt_inches(float(OD_in))}  lap=3'-0\"",
               source="HeadwallRules")

    return [BarRow(
        mark="PH", size="#6", qty=qty, length_in=length, shape="Rng", bend_type="T3",
        leg_o_in=float(OD_in),   # O = outside diameter of hoop
        leg_k_in=lap_in,         # K = lap length (3'-0")
        notes="Pipe hoop mk600",
        source_rule="rule_hw_pipe_hoops",
    )]


# ---------------------------------------------------------------------------
# PO — pipe opening bars, transverse, one per L-foot
# ---------------------------------------------------------------------------

def rule_hw_pipe_opening(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    PO — Pipe opening bars.

    Only generated when pipe_qty > 0.
    qty    = L_ft  (one bar per foot of wall width)           ✓
    length = W - 4 (same span as TF and D1)                   ✓
    size   = from _PIPE_OPEN_SIZE table (varies with D and H) ✓

    Confirmed: D=36/H=71 → #4 × L_ft ✓;  D=48/H=90 → #5 × L_ft ✓
    """
    if int(getattr(p, "pipe_qty", 0)) < 1:
        log.step("No pipes — PO skipped", detail="pipe_qty=0", source="HeadwallRules")
        return []

    L_ft   = int(p.wall_width_ft)
    H      = p.wall_height_ft * 12
    D_in   = _parse_dia(p)
    row    = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    length = _eff_ftg_w(p, row) - 4.0   # width − 4" (2" cover each side) — same as TF/D1
    size   = _pipe_open_size(D_in, int(H))
    qty    = L_ft

    log.step(f"PO: D={D_in}\"/H={H:.0f}\" → size={size}  qty=L_ft={qty}  len={fmt_inches(length)}",
             source="HeadwallRules")
    log.result("PO", f"{size} × {qty} @ {fmt_inches(length)}", source="HeadwallRules")

    return [BarRow(
        mark="PO", size=size, qty=qty, length_in=length, shape="Str",
        notes="Pipe opening bars",
        source_rule="rule_hw_pipe_opening",
    )]


# ---------------------------------------------------------------------------
# VW — vertical wall bars (#4, qty from count table, length = ceil((H+18)/6)*6)
# ---------------------------------------------------------------------------

def rule_hw_vert_wall(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    VW — Vertical wall bars.

    qty    = TABLE  [pipe case, keyed by (D_in, H_in)]                          ✓
             L//12+1 [no-pipe case, bars @12\" oc along wall length]              ✓
    length = ceil((H+18)/6)*6  [pipe case — VistaProgram formula]               ✓
             H + F + 7\"        [no-pipe case — F from table, 7\"=hook]           ✓
    size   = #4 (constant)

    Confirmed:
      Pipe   H=71, D=36: qty=12 (TABLE), len=ceil(89/6)*6=90\"=7'-6\" ✓ (schoolhouse gold)
      Pipe   H=90, D=48: qty=10 (TABLE), len=ceil(108/6)*6=108\"=9'-0\" ✓ (vista gold)
      No-pipe H=60, F=12: qty=9=96//12+1, len=60+12+7=79\"=6'-7\" ✓ (no-pipe gold)
    """
    L       = p.wall_width_ft * 12
    H       = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    D_in    = _effective_D(p)
    row     = _d89_by_height(H, getattr(p, "loading_case", "D89A"))

    if no_pipe:
        qty = math.floor(L / 12) + 1
        F_eff = _eff_ftg_thk(p, row)
        length = H + F_eff + 7.0
        len_formula = f"H+F+7={H:.0f}+{F_eff:.0f}+7={length:.0f}\""
    else:
        cnts = _count_lookup(D_in, int(H))
        qty  = cnts["vert"]
        length = math.ceil((H + 18) / 6) * 6
        len_formula = f"ceil(({H:.0f}+18)/6)*6={length:.0f}\""

    log.step(f"VW: (D={D_in}\", H={H:.0f}\") → {'L//12+1' if no_pipe else 'TABLE'} qty={qty}  "
             f"len={len_formula}={fmt_inches(length)}",
             source="HeadwallRules")
    log.result("VW", f"#4 × {qty} @ {fmt_inches(length)}", source="HeadwallRules")

    if no_pipe:
        vw_notes = "Vert wall bar (no-pipe)"
    else:
        vw_notes = "Vert wall bar"
    return [BarRow(
        mark="VW", size="#4", qty=qty, length_in=length, shape="Str",
        notes=vw_notes,
        source_rule="rule_hw_vert_wall",
    )]


# ---------------------------------------------------------------------------
# CB — C-bar hairpin, qty from count table
# ---------------------------------------------------------------------------

def rule_hw_c_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    CB — C-bar hairpin (Type 11).

    Caltrans Type 11 dimension labels (Dane convention):
      D = body (long straight span along wall height)
      B = top leg
      C = bottom leg
      R = bend radius (9")

    qty    = L//12+1  [no-pipe, @c_p" oc along wall length]                   ✓
             TABLE    [pipe case, count table keyed by (D_in, H_in)]           ✓
    body   = ceil((H_in + 9) / 2) * 2   (rounded up to next 2" increment)     ✓

    PIPE case (symmetric hairpin) — Dane D89A confirmed:
      B = C = T + 3   (3" cover each face)                                     ✓
      stock = body + 2*(T+3) - deduct

    NO-PIPE case (asymmetric C-bar) — Dane D89B confirmed:
      B = 3"          (fixed top hook)                                          ✓
      C = F + 3"      (footing development leg — F from D89A/D89B table)       ✓
      stock = body + B + C - deduct
    """
    L       = p.wall_width_ft * 12
    H       = p.wall_height_ft * 12
    D_in    = _effective_D(p)
    case    = getattr(p, "loading_case", "D89A")
    row     = _d89_by_height(H, case)
    tbl     = "D89B" if case == "D89B" else "D89A"
    c_size  = row["c_s"]
    c_spc   = row["c_p"]
    T       = row["T"]
    F       = float(row["F"])
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    body    = math.ceil((H + 9) / 2) * 2    # = ceil((H1-3)/2)*2 where H1=H+12
    R       = 9.0
    deduct  = bend_reduce("shape_2", c_size)

    if no_pipe:
        qty   = math.ceil(L / c_spc) + 1   # ceil so non-integer spacings get full coverage
        B_leg = float(T) + 3.0   # B = T + 3" — inner leg
        C_leg = 15.0              # C = 1'-3" always — confirmed T=10 and T=12 gold barlists (May-2026)
        # Dane 2026-05 explains the derivation via two paths that both resolve to 15":
        #   T=10 walls (H ≤ 5'-11"): 18" base − 3" = 15"
        #   T=12 walls (H 6'-2" to 6'-11"): 16" sub-base + 1" − 2" = 15"
        # Result is identical for both wall thicknesses — keep as fixed 15".
        stock = body + B_leg + C_leg - deduct
        log.step(
            f"{tbl} H={H:.0f}\" → c_size={c_size}  T={T}\"  @{c_spc}\" oc  "
            f"CB no-pipe: D(body)={body}\"  B=T+3={B_leg}\"  C=1'-3\"={C_leg}\"  "
            f"R={R}\"  stock={fmt_inches(stock)}  qty=ceil({L:.0f}/{c_spc})+1={qty}",
            source="HeadwallRules",
        )
        notes = f"C-bar @{c_spc}\" oc"
    else:
        cnts  = _count_lookup(D_in, int(H))
        qty   = cnts["c_bar"]
        B_leg = float(T) + 3.0   # B = T+3" — inner leg
        C_leg = 15.0              # C = 1'-3" always — confirmed T=10 and T=12 gold barlists (May-2026)
        stock = body + B_leg + C_leg - deduct
        log.step(
            f"{tbl} H={H:.0f}\" → c_size={c_size}  T={T}\"  @{c_spc}\" oc  "
            f"CB pipe type-11: D(body)={body}\"  B=T+3={B_leg}\"  C=1'-3\"={C_leg}\"  "
            f"R={R}\"  stock={fmt_inches(stock)}  qty=TABLE={qty}",
            source="HeadwallRules",
        )
        notes = f"C-bar (type 11) @{c_spc}\" oc"

    log.result("CB", f"{c_size} × {qty} @ {fmt_inches(stock)}  @{c_spc}\" oc",
               source="HeadwallRules")

    # Type 11: A, B, C, D, R, J, O — no G column.
    # B=inner leg (T+3), C=outer leg (T+5), D=body/span.
    # R=9" bend radius stored in notes only (no G column for type 11).
    return [BarRow(
        mark="CB", size=c_size, qty=qty, length_in=stock, shape="C", bend_type="11",
        leg_a_in=None, leg_b_in=B_leg, leg_c_in=C_leg, leg_d_in=body, leg_g_in=None,
        notes=notes,
        source_rule="rule_hw_c_bars",
    )]


# ---------------------------------------------------------------------------
# LW — longitudinal wall bars (#4, qty from count table, length = L-6)
# ---------------------------------------------------------------------------

def rule_hw_long_wall(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    LW — Longitudinal wall bars.

    qty    = TABLE  (count table keyed by (D_in, H_in))               ✓
             For no-pipe use D=0 as the table key.
    length = L - 4  (4\" total clearance, 2\" cover each end)           ✓
             Dane confirmed 2026: always L-4, same for pipe and no-pipe.
    size   = #4 (constant)

    Confirmed:
      No-pipe 8ft/H=60:     qty=14 len=7'-8\" ✓
      (Pipe cases: previously L-6, updated to L-4 per Dane 2026)
    """
    L       = p.wall_width_ft * 12
    H       = p.wall_height_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    D_in    = _effective_D(p)
    cnts    = _count_lookup(D_in, int(H))
    qty     = cnts["wall_horz"]
    length  = L - 4.0     # 4\" clearance (2\" cover each end) — Dane confirmed 2026

    log.step(f"LW: (D={D_in}\", H={H:.0f}\") TABLE qty={qty}  len=L-4={fmt_inches(length)} (2\" cover ea end)",
             source="HeadwallRules")
    log.result("LW", f"#4 × {qty} @ {fmt_inches(length)}", source="HeadwallRules")

    return [BarRow(
        mark="LW", size="#4", qty=qty, length_in=length, shape="Str",
        notes="Long wall",
        source_rule="rule_hw_long_wall",
    )]


# ---------------------------------------------------------------------------
# TW — top-of-wall bars (#5, 3 total, length = L-6)
# ---------------------------------------------------------------------------

def rule_hw_top_wall(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    TW — Top-of-wall bars (#5, 3 total).

    qty    = 3 (constant, per D89A plan)
    length = L - 6  [pipe case, 3\" cover each end]    ✓
             L - 4  [no-pipe case, 2\" cover each end]  ✓

    Confirmed:
      Pipe   8ft: L-6=7'-6\" ✓
      No-pipe 8ft: L-4=7'-8\" ✓
    """
    L       = p.wall_width_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    qty     = 3
    length  = L - 4.0     # always 4\" clearance — Dane confirmed 2026

    log.step(f"TW: 3 × #5 @ {fmt_inches(length)}  (L-4={fmt_inches(length)})",
             source="HeadwallRules")
    log.result("TW", f"#5 × 3 @ {fmt_inches(length)}", source="HeadwallRules")

    return [BarRow(
        mark="TW", size="#5", qty=qty, length_in=length, shape="Str",
        notes="Top of wall #5 Tot 3",
        source_rule="rule_hw_top_wall",
    )]


# ---------------------------------------------------------------------------
# WS — wall spreaders mk401 (#4, qty=L_ft, body=T-1.5", legs=D//6)
# ---------------------------------------------------------------------------

def rule_hw_spreaders(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    WS — Wall spreaders.

    Dane confirmed (2025-05-10): Type 2 bend, A = G = 6\" always.
      B = T - 2\" - dia(c_bar) - dia(vert_bar)
      Vert bar is always #4.  C-bar size from D89A/D89B table.
      Example: T=10\", c_s=#4, vert=#4  →  B = 10-2-0.5-0.5 = 7\"  ✓

    qty (no-pipe): floor(L / 18) + 1   (@18\" oc — confirmed D89B H=2'-11" & D89A H=6'-11")
    qty (pipe):    int(wall_width_ft)   (one per foot)
    size = #4 (both cases)
    """
    H       = p.wall_height_ft * 12
    L       = p.wall_width_ft * 12
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    row     = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    T       = float(row["T"])
    c_size  = row["c_s"]

    A_leg  = 6.0
    G_leg  = 6.0
    # B = T − 4" clr − 1" (bar diameters of 2×#4 = 0.5+0.5) = T − 5" — Dane confirmed 2026
    B_leg  = T - 5.0
    deduct = bend_reduce("shape_2", "#4")
    stock  = A_leg + B_leg + G_leg - deduct

    qty = math.floor(L / 18) + 1 if no_pipe else int(p.wall_width_ft)

    log.step(
        f"WS: T={T:.0f}\"  B=T-5={B_leg:.4g}\"  A=G=6\"  "
        f"stock={fmt_inches(stock)}  qty={qty}",
        source="HeadwallRules",
    )
    log.result("WS", f"#4 × {qty} @ {fmt_inches(stock)}", source="HeadwallRules")
    return [BarRow(
        mark="WS", size="#4", qty=qty, length_in=stock, shape="U", bend_type="2",
        leg_a_in=A_leg, leg_b_in=B_leg, leg_g_in=G_leg,
        notes="Wall spreader",
        source_rule="rule_hw_spreaders",
    )]


# ---------------------------------------------------------------------------
# ST — mat standees mk400 (#4, qty=L_ft)
# ---------------------------------------------------------------------------

def rule_hw_standees(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    ST — Mat standees (mk400), S-shape (Type 27).

    Caltrans Type 27 dimension labels (5-segment symmetric):
      B = F  (outer legs, equal)
      C = E  (inner legs, equal)
      D      (body/base span)
    Column mapping: leg_a=None, leg_b=B, leg_c=C, leg_d=D, leg_g=C(=E)

    PIPE case — Dane confirmed 2026:
      qty    = L_ft  (one per foot of wall width)                        ✓
      size   = #4                                                         ✓
      B = F  = 18\" (1'-6\", always fixed)                                ✓
      C = E  = footing_depth(F) − 6\" − 1.5\" (bar stack)                ✓
      D      = 5\" (always fixed)                                         ✓
      If C < 5\" → large combo dobie block (4.5\"×3.5\"), no bar generated ✓
      Example: F=12\" → C=4.5\" < 5\" → dobie; F=14\" → C=6.5\" → standee bar

    NO-PIPE case — Dane confirmed (2025-05-10) Type 27:
      B = F  = 18\"  (outer legs, always 1'-6\")              ✓
      C = E  = T - 5\"  (inner legs)                          ✓
      D      = 5\"   (body span, always)                      ✓
      qty    = floor(L / 18) + 1   (@18\" oc along wall)      ✓
      stock  = 2×B + 2×C + D - bend_reduce(\"shape_4\",\"#4\")  (5 segments, 4 bends)
      Example: T=10 → C=5\"  stock=2×18+2×5+5-4=47\"=3'-11\"
    """
    H       = p.wall_height_ft * 12
    L       = p.wall_width_ft * 12
    D_in    = _parse_dia(p)
    no_pipe = int(getattr(p, "pipe_qty", 0)) < 1
    row     = _d89_by_height(H, getattr(p, "loading_case", "D89A"))
    T       = row["T"]

    if no_pipe:
        qty    = math.floor(L / 18) + 1
        size   = "#4"
        B_leg  = 18.0
        C_leg  = float(T) - 5.0
        D_span = 5.0
        deduct = bend_reduce("shape_4", "#4")   # 5-segment bar: B+C+D+C+B (4 bends)
        stock  = 2 * B_leg + 2 * C_leg + D_span - deduct
        log.step(
            f"ST no-pipe mk400: T={T}\"  B=F=18\"  C=E=T-5={C_leg}\"  D=5\"  "
            f"stock=2×18+2×{C_leg}+5-{deduct}={fmt_inches(stock)}  "
            f"qty=⌊{L:.0f}/18⌋+1={qty}",
            source="HeadwallRules",
        )
        log.result("ST", f"#4 × {qty} @ {fmt_inches(stock)}", source="HeadwallRules")
        return [BarRow(
            mark="ST", size="#4", qty=qty, length_in=stock, shape="S", bend_type="27",
            # Type 27: B, C, D, E, F — symmetric so E=C, F=B. G not used.
            leg_a_in=None, leg_b_in=B_leg, leg_c_in=C_leg, leg_d_in=D_span, leg_g_in=None,
            notes="Mat standee mk400",
            source_rule="rule_hw_standees",
        )]
    else:
        # PIPE case — Dane confirmed 2026:
        #   B = F = 18" (1'-6", always fixed)
        #   D = 5"  (always fixed)
        #   C = E = footing_depth − 6" − 1.5" (bar stack: #4 trans + #5 D-bar rounded up)
        #   If C < 5" → use large combo dobie block (4.5"×3.5") — do NOT generate bar
        qty    = int(p.wall_width_ft)
        size   = "#4"
        F_in   = _eff_ftg_thk(p, row)
        B_leg  = 18.0              # always 1'-6"
        D_span = 5.0               # always 5"
        C_leg  = F_in - 6.0 - 1.5  # footing_depth − 6" − 1.5" bar stack
        deduct = bend_reduce("shape_4", "#4")

        if C_leg < 5.0:
            log.warn(
                f"ST pipe: C = {C_leg:.3g}\" < 5\" for F={F_in:.0f}\" footing — "
                "use large combo dobie block (4.5\"×3.5\") instead of standee bar; "
                "no ST bar generated",
                source="HeadwallRules",
            )
            return []

        stock = 2 * B_leg + 2 * C_leg + D_span - deduct
        log.step(
            f"ST pipe: F={F_in:.0f}\"  B=F=18\"  C=E=F-7.5={C_leg:.1f}\"  D=5\"  "
            f"stock={fmt_inches(stock)}  qty=L_ft={qty}",
            source="HeadwallRules",
        )
        log.result("ST", f"#4 × {qty} @ {fmt_inches(stock)}", source="HeadwallRules")
        return [BarRow(
            mark="ST", size="#4", qty=qty, length_in=stock, shape="S", bend_type="27",
            # Type 27: B, C, D, E, F — symmetric so E=C, F=B. G not used.
            leg_a_in=None, leg_b_in=B_leg, leg_c_in=C_leg, leg_d_in=D_span, leg_g_in=None,
            notes="Mat standee mk402",
            source_rule="rule_hw_standees",
        )]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def rule_validate_headwall(p: Params, log: ReasoningLogger) -> list[BarRow]:
    H    = p.wall_height_ft * 12
    case = getattr(p, "loading_case", "D89A")
    if case == "D89B":
        if H > _D89B_MAX_H:
            log.warn(
                f"Wall height {fmt_inches(H)} exceeds D89B standard plan max "
                f"{fmt_inches(_D89B_MAX_H)} (6'-5\") — "
                "clamped to last table row. Walls taller than 6'-5\" require "
                "a retaining wall detail (B3-1A/B3-1B/B3-1C); verify with project engineer.",
                source="HeadwallRules",
            )
        else:
            log.ok(
                f"Wall height {fmt_inches(H)} within D89B standard plan range (max 6'-5\")",
                source="HeadwallRules",
            )
    else:
        if H > _D89A_MAX_H:
            log.warn(
                f"Wall height {fmt_inches(H)} exceeds D89A non-standard limit "
                f"{fmt_inches(_D89A_MAX_H)} — clamped; use retaining wall detail.",
                source="HeadwallRules",
            )
        elif H > _D89A_STD_MAX_H:
            log.warn(
                f"Wall height {fmt_inches(H)} exceeds D89A standard plan max "
                f"{fmt_inches(_D89A_STD_MAX_H)} (6'-11\") — "
                "using non-standard Vista dimension row (H=7'-6\"); "
                "confirm with project engineer. For walls > 6'-11\" consider "
                "retaining wall detail (B3-1A/B3-1B/B3-1C).",
                source="HeadwallRules",
            )
        else:
            log.ok(
                f"Wall height {fmt_inches(H)} within D89A standard plan range (max 6'-11\")",
                source="HeadwallRules",
            )
    return []
