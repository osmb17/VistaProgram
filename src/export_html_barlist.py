"""
export_html_barlist.py
======================
Generates a self-contained interactive HTML barlist for every pipeline run.
Matches the approved demo design: dark steel theme, 2-panel layout,
full-width band highlight, SVG bar shapes, zoom controls.

Output: <out_dir>/barlist_interactive.html
"""
from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
from typing import List, Optional, Dict, Tuple

logger = logging.getLogger(__name__)

def _to_int_qty(value) -> int:
    """
    Normalize quantity values from mixed pipeline sources into safe integers.

    Why this exists:
    - Some runs emit quantity as string (e.g. "8" or "8.0") while others emit int.
    - The interactive export should never crash a full regression due to type drift.
    - Invalid/missing quantities are treated as 0 for dashboard totals.
    """
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        try:
            return int(round(float(value)))
        except Exception:
            return 0
    s = str(value).strip().replace(",", "")
    if not s:
        return 0
    try:
        return int(round(float(s)))
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def export_html_barlist(
    bar_records,
    out_dir: Path,
    job_id: str = "",
    pdf_name: str = "",
) -> Optional[Path]:
    """
    Build the interactive HTML barlist and write it to
    ``out_dir/barlist_interactive.html``.
    Returns the output path, or None if there are no bars.
    """
    if not bar_records:
        logger.info("export_html_barlist: no bars – skipping")
        return None

    pages_dir = out_dir / "pages"

    # Load all page images used by bars
    page_b64: Dict[int, str] = {}
    page_dims: Dict[int, Tuple[int, int]] = {}
    used_pages = sorted({b.page_number for b in bar_records if b.page_number})

    for pnum in used_pages:
        img_path = pages_dir / f"page_{pnum:03d}.png"
        if not img_path.exists():
            img_path = pages_dir / f"page_{pnum}.png"
        if img_path.exists():
            try:
                raw = img_path.read_bytes()
                page_b64[pnum] = base64.b64encode(raw).decode("ascii")
                w = int.from_bytes(raw[16:20], "big")
                h = int.from_bytes(raw[20:24], "big")
                page_dims[pnum] = (w, h)
            except Exception as exc:
                logger.warning("Could not load page image %s: %s", img_path, exc)

    # Group bars by structure key (stable order)
    struct_order: List[str] = []
    structures: Dict[str, list] = {}
    struct_meta: Dict[str, dict] = {}

    for b in sorted(bar_records, key=lambda x: (x.page_number, x.structure_key or "", x.bar_mark)):
        key = b.structure_key or f"page_{b.page_number}"
        if key not in structures:
            struct_order.append(key)
            structures[key] = []
            struct_meta[key] = {
                "label": b.structure_label or b.structure_ref or key,
                "ref":   b.structure_ref or "",
                "dims":  b.structure_dimensions or "",
                "page":  b.page_number,
            }
        structures[key].append(b)

    # Build bar payload for JS
    bars_payload = []
    for key in struct_order:
        bars = structures[key]
        page_bars_seen: Dict[int, int] = {}  # page → count so far (for fallback bands)

        for b in bars:
            pg = b.page_number or 1
            page_bars_seen.setdefault(pg, 0)

            # Convert bbox to percentages on the page image.
            # If the LLM returned a precise row_bbox, use it as a tight box.
            # Otherwise fall back to an equal-band stripe across the full width.
            ymin_pct, ymax_pct = None, None
            xmin_pct, xmax_pct = 0.0, 100.0   # full-width by default
            has_tight_bbox = False

            if b.bbox_xywh and pg in page_dims:
                bx, by, bw, bh = b.bbox_xywh
                iw, ih = page_dims[pg]
                if iw > 0 and ih > 0 and bw > 0 and bh > 0:
                    xmin_pct = round(max(0.0, bx / iw * 100), 2)
                    ymin_pct = round(max(0.0, by / ih * 100), 2)
                    xmax_pct = round(min(100.0, (bx + bw) / iw * 100), 2)
                    ymax_pct = round(min(100.0, (by + bh) / ih * 100), 2)
                    has_tight_bbox = True

            # Fallback: divide page into equal bands per bar on that page
            if ymin_pct is None:
                bars_on_page = sum(1 for bb in bars if (bb.page_number or 1) == pg)
                row_i = page_bars_seen[pg]
                band = 88.0 / max(bars_on_page, 1)
                ymin_pct = round(6.0 + row_i * band, 1)
                ymax_pct = round(ymin_pct + band * 0.88, 1)

            page_bars_seen[pg] += 1

            bar_shape = (b.bar_shape or "").lower().replace(" ", "_").replace("-", "_")
            if "u" in bar_shape or "ubar" in bar_shape:
                shape = "u_bar"
            elif "right" in bar_shape or "angle" in bar_shape or "l_bar" in bar_shape:
                shape = "right_angle"
            else:
                shape = "straight"

            bend_label = b.bend_type or b.bar_shape or ("Straight" if shape == "straight" else "")
            bend_chart  = str(b.bend_chart_type or "0")

            bars_payload.append({
                "struct_key":   key,
                "struct_label": struct_meta[key]["label"],
                "struct_dims":  struct_meta[key]["dims"],
                "mark":  str(b.bar_mark or ""),
                # Coerce to int for stable UI sorting/aggregation.
                "qty":   _to_int_qty(b.quantity),
                "size":  b.bar_size or "",
                "shape": shape,
                "bend_type":  bend_label,
                "bend_chart": bend_chart,
                "A": b.dim_a or "—",
                "B": b.dim_b or "—",
                "G": b.dim_g or "—",
                "spacing":  b.spacing or "",
                "location": b.location or b.description or "",
                "est_cl": b.estimated_cut_length or b.cut_length_raw or "—",
                "fab_cl": b.fabricator_cut_length or b.cut_length_final or b.cut_length or "—",
                "jip":    b.jip_deduction or "—",
                "needs_review":   bool(b.needs_review),
                "review_reason":  b.needs_review_reason or "",
                "page":       pg,
                "ymin":       ymin_pct,
                "ymax":       ymax_pct,
                "xmin":       xmin_pct,
                "xmax":       xmax_pct,
                "tight_bbox": has_tight_bbox,
            })

    # Guard against mixed int/string quantities so export never raises TypeError.
    total_qty  = sum(_to_int_qty(b.quantity) for b in bar_records)
    mark_count = len(bar_records)
    sizes = sorted({b.bar_size for b in bar_records if b.bar_size})

    # Size range label  e.g.  #4–#8  or  #5
    if len(sizes) > 1:
        sizes_str = f"{sizes[0]}–{sizes[-1]}"
    elif sizes:
        sizes_str = sizes[0]
    else:
        sizes_str = "—"

    pages_json = json.dumps({str(k): v for k, v in page_b64.items()})
    bars_json  = json.dumps(bars_payload, ensure_ascii=False)

    # Page list ordered for the page-switcher
    page_list_json = json.dumps(sorted(page_b64.keys()))

    html = _build_html(
        bars_json=bars_json,
        pages_json=pages_json,
        page_list_json=page_list_json,
        job_id=job_id,
        pdf_name=pdf_name or out_dir.name,
        mark_count=mark_count,
        total_qty=total_qty,
        sizes_str=sizes_str,
        struct_count=len(struct_order),
    )

    out_path = out_dir / "barlist_interactive.html"
    out_path.write_text(html, encoding="utf-8")
    logger.info("Wrote interactive barlist → %s  (%d KB)", out_path, out_path.stat().st_size // 1024)
    return out_path


# ---------------------------------------------------------------------------
# HTML template  
# ---------------------------------------------------------------------------

def _build_html(
    bars_json: str,
    pages_json: str,
    page_list_json: str,
    job_id: str,
    pdf_name: str,
    mark_count: int,
    total_qty: int,
    sizes_str: str,
    struct_count: int,
) -> str:

    title_suffix = f" · {job_id}" if job_id else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Cnstruct — Interactive Barlist{title_suffix}</title>
<style>
  :root {{
    --bg: #0f1117;
    --surface: #1a1d26;
    --surface2: #222636;
    --border: #2e3347;
    --accent: #3d8ef8;
    --accent2: #5ba8ff;
    --text: #e2e8f0;
    --text-dim: #8892a4;
    --green: #34d399;
    --yellow: #fbbf24;
    --red: #f87171;
    --orange: #fb923c;
    --row-hover: #252a3a;
    --row-active: #1e2d4a;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }}

  /* ── Header ── */
  header {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 12px 20px;
    display: flex;
    align-items: center;
    gap: 16px;
    flex-shrink: 0;
  }}
  .logo {{
    width: 32px; height: 32px;
    background: var(--accent);
    border-radius: 6px;
    display: flex; align-items: center; justify-content: center;
    font-weight: 800; font-size: 14px; color: #fff; letter-spacing: -1px;
    flex-shrink: 0;
  }}
  header h1 {{ font-size: 15px; font-weight: 600; color: var(--text); }}
  header .sub {{ font-size: 12px; color: var(--text-dim); margin-top: 1px; }}
  .stats {{ margin-left: auto; display: flex; gap: 20px; }}
  .stat {{ text-align: right; }}
  .stat-val {{ font-size: 16px; font-weight: 700; color: var(--accent2); }}
  .stat-lbl {{ font-size: 11px; color: var(--text-dim); }}

  /* ── Main ── */
  .main {{ display: flex; flex: 1; overflow: hidden; }}

  /* ── Left panel ── */
  .left-panel {{
    width: 58%;
    display: flex;
    flex-direction: column;
    border-right: 1px solid var(--border);
    overflow: hidden;
  }}
  .panel-header {{
    padding: 10px 16px;
    background: var(--surface2);
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    font-weight: 600;
    color: var(--text-dim);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    flex-shrink: 0;
  }}
  .panel-header .dot {{
    width: 8px; height: 8px; border-radius: 50%; background: var(--accent);
    flex-shrink: 0;
  }}

  /* Structure info strip */
  .struct-bar {{
    background: var(--surface2);
    border-bottom: 1px solid var(--border);
    padding: 6px 14px;
    font-size: 11px;
    color: var(--text-dim);
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
    flex-shrink: 0;
    min-height: 28px;
    align-items: center;
  }}
  .struct-bar span {{ white-space: nowrap; }}
  .struct-bar .val {{ color: var(--text); font-weight: 600; }}

  /* Table */
  .table-wrap {{ overflow-y: auto; flex: 1; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  thead th {{
    position: sticky; top: 0; z-index: 2;
    background: var(--surface2);
    border-bottom: 2px solid var(--border);
    padding: 8px 10px;
    text-align: left;
    font-size: 11px; font-weight: 600;
    color: var(--text-dim);
    text-transform: uppercase;
    letter-spacing: 0.04em;
    white-space: nowrap;
    user-select: none;
  }}
  thead th.center {{ text-align: center; }}
  tbody tr {{
    border-bottom: 1px solid var(--border);
    cursor: pointer;
    transition: background 0.1s;
  }}
  tbody tr:hover {{ background: var(--row-hover); }}
  tbody tr.active {{
    background: var(--row-active);
    outline: 1px solid var(--accent);
    outline-offset: -1px;
  }}
  td {{ padding: 9px 10px; vertical-align: middle; }}
  td.center {{ text-align: center; }}

  /* Structure group divider row */
  tr.struct-group-row {{
    background: var(--surface);
    cursor: default !important;
    outline: none !important;
  }}
  tr.struct-group-row:hover {{ background: var(--surface) !important; }}
  tr.struct-group-row td {{
    padding: 5px 10px;
    font-size: 10px; font-weight: 700;
    color: var(--accent2);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    border-bottom: 1px solid var(--border);
  }}

  /* Mark cell */
  .mark-cell {{ display: flex; align-items: center; gap: 8px; }}
  .mark-num {{
    background: var(--accent);
    color: #fff; font-weight: 700; font-size: 12px;
    width: 24px; height: 24px; border-radius: 5px;
    display: flex; align-items: center; justify-content: center;
    flex-shrink: 0;
  }}
  .mark-num.review {{ background: var(--orange); }}
  .shape-svg {{ flex-shrink: 0; }}

  /* Badges */
  .badge {{
    display: inline-block; padding: 2px 7px; border-radius: 4px;
    font-size: 10px; font-weight: 600; white-space: nowrap;
  }}
  .badge-straight {{ background: rgba(52,211,153,0.15); color: var(--green);  border: 1px solid rgba(52,211,153,0.3); }}
  .badge-right    {{ background: rgba(59,130,246,0.15); color: #60a5fa;        border: 1px solid rgba(59,130,246,0.3); }}
  .badge-ubar     {{ background: rgba(167,139,250,0.15); color: #c4b5fd;       border: 1px solid rgba(167,139,250,0.3); }}

  .dim    {{ font-family: 'SF Mono', Consolas, monospace; font-size: 12px; color: var(--text); }}
  .dim-na {{ color: var(--border); }}
  .cl-est {{ color: var(--yellow); font-family: monospace; font-size: 12px; }}
  .cl-fab {{ color: var(--green);  font-family: monospace; font-size: 12px; font-weight: 600; }}
  .cl-jip {{ color: var(--red);    font-family: monospace; font-size: 11px; }}
  .location-text {{ font-size: 11.5px; color: var(--text-dim); max-width: 120px; line-height: 1.3; }}

  /* ── Right panel: PDF viewer ── */
  .right-panel {{ flex: 1; display: flex; flex-direction: column; overflow: hidden; }}

  /* Zoom bar */
  .zoom-bar {{
    padding: 6px 12px;
    background: var(--surface2);
    border-bottom: 1px solid var(--border);
    display: flex; align-items: center; gap: 8px;
    font-size: 12px; color: var(--text-dim);
    flex-shrink: 0;
  }}
  .zoom-btn {{
    background: var(--surface); border: 1px solid var(--border);
    color: var(--text); width: 26px; height: 26px; border-radius: 5px;
    cursor: pointer; font-size: 14px;
    display: flex; align-items: center; justify-content: center;
    transition: border-color 0.15s;
  }}
  .zoom-btn:hover {{ border-color: var(--accent); }}
  .zoom-btn.text {{ width: auto; padding: 0 8px; font-size: 11px; font-weight: 600; }}

  /* Page switcher buttons */
  .page-btn {{
    background: var(--surface); border: 1px solid var(--border);
    color: var(--text-dim); padding: 1px 8px; border-radius: 4px;
    font-size: 11px; cursor: pointer; transition: all 0.15s;
  }}
  .page-btn:hover {{ border-color: var(--accent); color: var(--text); }}
  .page-btn.active {{ background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }}

  #zoom-level {{ min-width: 38px; text-align: center; font-weight: 600; color: var(--text); }}
  #active-bar-label {{ margin-left: auto; font-size: 11px; color: var(--text-dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}

  /* Viewer */
  .viewer-wrap {{
    flex: 1; overflow: auto; position: relative;
    background: #1a1a2e;
  }}
  .img-container {{
    position: relative; display: inline-block; min-width: 100%;
  }}
  #pdf-img {{
    display: block; width: 100%; height: auto;
  }}

  /* Highlight overlay — full-width band (fallback) or tight bbox */
  .highlight-box {{
    position: absolute;
    pointer-events: none;
    background: rgba(61,142,248,0.18);
    border-top: 2px solid var(--accent);
    border-bottom: 2px solid var(--accent);
    transition: top 0.2s ease, left 0.2s ease, width 0.2s ease, height 0.2s ease, opacity 0.2s ease;
    opacity: 0;
  }}
  /* Tight bbox mode adds left+right borders too */
  .highlight-box.tight {{
    border-left: 2px solid var(--accent);
    border-right: 2px solid var(--accent);
    border-radius: 3px;
  }}
  .highlight-box.visible {{ opacity: 1; }}
  .hl-label {{
    position: absolute; top: -24px; left: 8px;
    background: var(--accent); color: #fff;
    font-size: 11px; font-weight: 700;
    padding: 2px 8px; border-radius: 4px 4px 0 0;
    white-space: nowrap;
  }}

  /* Intro tip */
  .intro-overlay {{
    position: absolute; top: 50%; left: 50%;
    transform: translate(-50%, -50%);
    background: rgba(15,17,23,0.85);
    border: 1px solid var(--border); border-radius: 10px;
    padding: 18px 24px; text-align: center;
    pointer-events: none; transition: opacity 0.3s;
  }}
  .intro-overlay.hidden {{ opacity: 0; }}
  .intro-overlay p {{ font-size: 13px; color: var(--text-dim); line-height: 1.6; }}
  .intro-overlay .arrow {{ font-size: 22px; color: var(--accent); }}

  /* No image placeholder */
  .no-page {{
    position: absolute; top: 50%; left: 50%;
    transform: translate(-50%, -50%);
    text-align: center; color: var(--text-dim);
  }}
  .no-page .icon {{ font-size: 40px; margin-bottom: 10px; }}
  .no-page p {{ font-size: 13px; line-height: 1.7; }}

  /* Scrollbars */
  ::-webkit-scrollbar {{ width: 6px; height: 6px; }}
  ::-webkit-scrollbar-track {{ background: var(--bg); }}
  ::-webkit-scrollbar-thumb {{ background: var(--border); border-radius: 3px; }}
  ::-webkit-scrollbar-thumb:hover {{ background: #3d4460; }}
</style>
</head>
<body>

<header>
  <div class="logo">VS</div>
  <div>
    <h1>Vista Steel — Barlist{title_suffix}</h1>
    <div class="sub">{pdf_name}</div>
  </div>
  <div class="stats">
    <div class="stat"><div class="stat-val">{struct_count}</div><div class="stat-lbl">Structures</div></div>
    <div class="stat"><div class="stat-val">{mark_count}</div><div class="stat-lbl">Bar Marks</div></div>
    <div class="stat"><div class="stat-val">{total_qty}</div><div class="stat-lbl">Total Pcs</div></div>
    <div class="stat"><div class="stat-val">{sizes_str}</div><div class="stat-lbl">Sizes</div></div>
  </div>
</header>

<div class="main">

  <!-- LEFT: barlist table -->
  <div class="left-panel">
    <div class="panel-header">
      <div class="dot"></div>
      Barlist — Click any row to inspect in drawing
    </div>
    <div class="struct-bar" id="struct-info-bar">
      <span style="color:var(--text-dim);font-style:italic">Select a bar to see structure info</span>
    </div>
    <div class="table-wrap">
      <table id="bar-table">
        <thead>
          <tr>
            <th>Mark</th>
            <th class="center">Qty</th>
            <th class="center">Size</th>
            <th>Bend Type</th>
            <th class="center">A</th>
            <th class="center">B</th>
            <th class="center">G</th>
            <th>Spacing</th>
            <th>Location</th>
            <th class="center">Est. CL</th>
            <th class="center">Fab. CL</th>
            <th class="center">JIP</th>
          </tr>
        </thead>
        <tbody id="bar-tbody"></tbody>
      </table>
    </div>
  </div>

  <!-- RIGHT: PDF viewer -->
  <div class="right-panel">
    <div class="zoom-bar">
      <span>Zoom:</span>
      <button class="zoom-btn" id="btn-zout">−</button>
      <span id="zoom-level">100%</span>
      <button class="zoom-btn" id="btn-zin">+</button>
      <button class="zoom-btn text" id="btn-fit">Fit</button>
      <span id="page-switcher" style="display:flex;gap:4px;margin-left:8px;align-items:center;"></span>
      <span id="active-bar-label">No bar selected</span>
    </div>
    <div class="panel-header">
      <div class="dot" style="background:var(--yellow)"></div>
      Source Drawing — {pdf_name}
    </div>
    <div class="viewer-wrap" id="viewer">
      <div class="img-container" id="img-container">
        <img id="pdf-img" src="" alt="" style="display:none" draggable="false">
        <div class="highlight-box" id="highlight-box">
          <span class="hl-label" id="hl-label"></span>
        </div>
        <div class="intro-overlay" id="intro-overlay">
          <div class="arrow">👆</div>
          <p>Click any bar mark<br>in the table to highlight<br>its location in the drawing</p>
        </div>
        <div class="no-page" id="no-page" style="display:none">
          <div class="icon">📄</div>
          <p>No page image available.<br>Run the pipeline with<br>rendering enabled.</p>
        </div>
      </div>
    </div>
  </div>

</div>

<script>
const BARS  = {bars_json};
const PAGES = {pages_json};
const PAGE_LIST = {page_list_json};

// ── SVG bar shapes ────────────────────────────────────────────────────────
function svgStraight() {{
  return `<svg class="shape-svg" width="36" height="18" viewBox="0 0 36 18">
    <line x1="2" y1="9" x2="34" y2="9" stroke="#34d399" stroke-width="2.5" stroke-linecap="round"/>
  </svg>`;
}}
function svgRightAngle() {{
  return `<svg class="shape-svg" width="36" height="24" viewBox="0 0 36 24">
    <polyline points="2,22 2,4 34,4" fill="none" stroke="#60a5fa" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}}
function svgUBar() {{
  return `<svg class="shape-svg" width="36" height="24" viewBox="0 0 36 24">
    <path d="M2,4 L2,20 Q2,22 4,22 L32,22 Q34,22 34,20 L34,4" fill="none" stroke="#c4b5fd" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}}
function getShapeSvg(shape) {{
  if (shape === 'u_bar') return svgUBar();
  if (shape === 'right_angle') return svgRightAngle();
  return svgStraight();
}}

// ── Badge HTML ────────────────────────────────────────────────────────────
function getBadge(shape, bend_type, bend_chart) {{
  const t = (bend_chart && bend_chart !== '0') ? ` / T${{bend_chart}}` : '';
  const label = bend_type || (shape === 'u_bar' ? 'U-Bar' : shape === 'right_angle' ? 'Right Angle' : 'Straight');
  if (shape === 'straight')    return `<span class="badge badge-straight">${{label}}${{t}}</span>`;
  if (shape === 'right_angle') return `<span class="badge badge-right">${{label}}${{t}}</span>`;
  if (shape === 'u_bar')       return `<span class="badge badge-ubar">${{label}}${{t}}</span>`;
  return `<span class="badge">${{label}}${{t}}</span>`;
}}

// ── Build table ───────────────────────────────────────────────────────────
const tbody = document.getElementById('bar-tbody');
let lastKey = null;

BARS.forEach((b, idx) => {{
  if (b.struct_key !== lastKey) {{
    const gh = document.createElement('tr');
    gh.className = 'struct-group-row';
    gh.id = 'group-' + CSS.escape(b.struct_key);
    let meta = b.struct_label || b.struct_key;
    if (b.struct_dims) meta += '  ·  ' + b.struct_dims;
    gh.innerHTML = `<td colspan="12">${{meta}}</td>`;
    tbody.appendChild(gh);
    lastKey = b.struct_key;
  }}

  const tr = document.createElement('tr');
  tr.dataset.idx = idx;
  tr.innerHTML = `
    <td>
      <div class="mark-cell">
        <span class="mark-num${{b.needs_review ? ' review' : ''}}" title="${{b.review_reason || ''}}">${{b.mark}}</span>
        ${{getShapeSvg(b.shape)}}
      </div>
    </td>
    <td class="center" style="font-weight:600">${{b.qty}}</td>
    <td class="center" style="font-weight:700;color:var(--accent2)">${{b.size}}</td>
    <td>${{getBadge(b.shape, b.bend_type, b.bend_chart)}}</td>
    <td class="center dim">${{b.A}}</td>
    <td class="center dim${{b.B === '—' ? ' dim-na' : ''}}">${{b.B}}</td>
    <td class="center dim${{b.G === '—' ? ' dim-na' : ''}}">${{b.G}}</td>
    <td style="font-size:11.5px;white-space:nowrap">${{b.spacing}}</td>
    <td><div class="location-text">${{b.location}}</div></td>
    <td class="center cl-est">${{b.est_cl}}</td>
    <td class="center cl-fab">${{b.fab_cl}}</td>
    <td class="center cl-jip">${{b.jip}}</td>
  `;
  tr.addEventListener('click', () => selectBar(idx, tr));
  tbody.appendChild(tr);
}});

// ── Page switcher ─────────────────────────────────────────────────────────
const switcher = document.getElementById('page-switcher');
if (PAGE_LIST.length > 1) {{
  switcher.innerHTML = '<span style="color:var(--text-dim);font-size:11px">Pg:</span>';
  PAGE_LIST.forEach(pg => {{
    const btn = document.createElement('button');
    btn.className = 'page-btn';
    btn.textContent = pg;
    btn.dataset.page = pg;
    btn.addEventListener('click', () => loadPage(pg));
    switcher.appendChild(btn);
  }});
}}

// ── State ─────────────────────────────────────────────────────────────────
let activeIdx = null;
let activeTr  = null;
let zoomScale = 1.0;
let currentPage = null;

// ── Load page image ───────────────────────────────────────────────────────
function loadPage(pnum) {{
  const img    = document.getElementById('pdf-img');
  const noPage = document.getElementById('no-page');
  const key    = String(pnum);

  // Update page switcher buttons
  document.querySelectorAll('.page-btn').forEach(b => {{
    b.classList.toggle('active', b.dataset.page === key);
  }});

  if (PAGES[key]) {{
    img.src = 'data:image/png;base64,' + PAGES[key];
    img.style.display = 'block';
    noPage.style.display = 'none';
  }} else {{
    img.style.display = 'none';
    img.src = '';
    noPage.style.display = 'block';
  }}
  currentPage = pnum;
}}

// ── Update structure info bar ─────────────────────────────────────────────
function updateStructBar(b) {{
  const bar = document.getElementById('struct-info-bar');
  let parts = [];
  if (b.struct_label) parts.push(`Structure = <span class="val">${{b.struct_label}}</span>`);
  if (b.struct_dims)  parts.push(`<span class="val">${{b.struct_dims}}</span>`);
  if (b.page)         parts.push(`Page <span class="val">${{b.page}}</span>`);
  bar.innerHTML = parts.map(p => `<span>${{p}}</span>`).join('');
}}

// ── Select bar ────────────────────────────────────────────────────────────
function selectBar(idx, tr) {{
  if (activeTr) activeTr.classList.remove('active');
  activeTr  = tr;
  activeIdx = idx;
  tr.classList.add('active');

  const b = BARS[idx];
  updateStructBar(b);

  // Switch page if needed
  if (b.page !== currentPage) loadPage(b.page);

  const box   = document.getElementById('highlight-box');
  const label = document.getElementById('hl-label');
  const intro = document.getElementById('intro-overlay');
  const info  = document.getElementById('active-bar-label');

  intro.classList.add('hidden');
  info.textContent = `Mark ${{b.mark}} · ${{b.qty}} pcs ${{b.size}} · ${{b.bend_type || ''}}`;

  // Position highlight — tight bbox if LLM gave us one, full-width band otherwise
  applyHighlight(b, box, label);

  // Scroll into view
  const viewer = document.getElementById('viewer');
  const topPx  = (b.ymin / 100) * (document.getElementById('pdf-img').offsetHeight || 1);
  viewer.scrollTo({{ top: Math.max(0, topPx - viewer.clientHeight * 0.3), behavior: 'smooth' }});
}}

function applyHighlight(b, box, label) {{
  const img  = document.getElementById('pdf-img');
  const imgW = img.offsetWidth  || 1;
  const imgH = img.offsetHeight || 1;

  const topPx  = (b.ymin / 100) * imgH;
  const htPx   = ((b.ymax - b.ymin) / 100) * imgH;

  if (b.tight_bbox) {{
    // Precise box from LLM — show left/right borders too
    const leftPx  = (b.xmin / 100) * imgW;
    const widthPx = ((b.xmax - b.xmin) / 100) * imgW;
    box.style.left  = leftPx  + 'px';
    box.style.width = widthPx + 'px';
    box.classList.add('tight');
  }} else {{
    // Fallback full-width band
    box.style.left  = '0px';
    box.style.width = '100%';
    box.classList.remove('tight');
  }}

  box.style.top    = topPx + 'px';
  box.style.height = htPx  + 'px';
  box.classList.add('visible');
  if (label) label.textContent = `Mark ${{b.mark}} — ${{b.qty}} pcs ${{b.size}}`;
}}

// ── Refresh highlight after zoom/resize ──────────────────────────────────
function refreshHighlight() {{
  if (activeIdx === null) return;
  const b   = BARS[activeIdx];
  const box = document.getElementById('highlight-box');
  applyHighlight(b, box, null);
}}

// ── Zoom ──────────────────────────────────────────────────────────────────
function applyZoom() {{
  document.getElementById('pdf-img').style.width = (zoomScale * 100) + '%';
  document.getElementById('zoom-level').textContent = Math.round(zoomScale * 100) + '%';
  setTimeout(refreshHighlight, 30);
}}
document.getElementById('btn-zin').onclick  = () => {{ zoomScale = Math.min(zoomScale + 0.25, 4.0); applyZoom(); }};
document.getElementById('btn-zout').onclick = () => {{ zoomScale = Math.max(zoomScale - 0.25, 0.25); applyZoom(); }};
document.getElementById('btn-fit').onclick  = () => {{ zoomScale = 1.0; applyZoom(); }};

// Ctrl/Cmd + scroll to zoom
document.getElementById('viewer').addEventListener('wheel', e => {{
  if (e.ctrlKey || e.metaKey) {{
    e.preventDefault();
    zoomScale = e.deltaY < 0 ? Math.min(zoomScale + 0.1, 4.0) : Math.max(zoomScale - 0.1, 0.25);
    applyZoom();
  }}
}}, {{ passive: false }});

// ── Keyboard navigation ───────────────────────────────────────────────────
document.addEventListener('keydown', e => {{
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {{
    e.preventDefault();
    const next = activeIdx === null ? 0
      : e.key === 'ArrowDown' ? Math.min(activeIdx + 1, BARS.length - 1)
                               : Math.max(activeIdx - 1, 0);
    const tr = tbody.querySelector(`tr[data-idx="${{next}}"]`);
    if (tr) {{ selectBar(next, tr); tr.scrollIntoView({{ block: 'nearest' }}); }}
  }}
}});

// ── Init ──────────────────────────────────────────────────────────────────
if (PAGE_LIST.length > 0) loadPage(PAGE_LIST[0]);
</script>
</body>
</html>"""
