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

def _is_open_qty(value) -> bool:
    """A count the pipeline left open (``quantity`` None / blank): shown as "—",
    never as 0 bars (e.g. a withheld circular-cage ring row, or a count the
    drawing does not print)."""
    return value is None or (isinstance(value, str) and not value.strip())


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
                    # Add padding so the highlight generously covers the callout text.
                    # LLM bboxes tend to be too tight; slightly large is much better than invisible.
                    PAD_X = max(10, iw * 0.015)   # ~1.5% of width, min 10px
                    PAD_Y = max(15, ih * 0.015)   # ~1.5% of height, min 15px
                    xmin_pct = round(max(0.0, (bx - PAD_X) / iw * 100), 2)
                    ymin_pct = round(max(0.0, (by - PAD_Y) / ih * 100), 2)
                    xmax_pct = round(min(100.0, (bx + bw + PAD_X) / iw * 100), 2)
                    ymax_pct = round(min(100.0, (by + bh + PAD_Y) / ih * 100), 2)
                    # Enforce minimum visible height (2% of page) so tiny LLM boxes are visible
                    if (ymax_pct - ymin_pct) < 2.0:
                        mid = (ymin_pct + ymax_pct) / 2
                        ymin_pct = round(max(0.0, mid - 1.0), 2)
                        ymax_pct = round(min(100.0, mid + 1.0), 2)
                    # Enforce minimum visible width (5% of page)
                    if (xmax_pct - xmin_pct) < 5.0:
                        mid = (xmin_pct + xmax_pct) / 2
                        xmin_pct = round(max(0.0, mid - 2.5), 2)
                        xmax_pct = round(min(100.0, mid + 2.5), 2)
                    has_tight_bbox = True

            # Fallback: divide page into equal bands per bar on that page
            if ymin_pct is None:
                bars_on_page = sum(1 for bb in bars if (bb.page_number or 1) == pg)
                row_i = page_bars_seen[pg]
                band = 88.0 / max(bars_on_page, 1)
                ymin_pct = round(6.0 + row_i * band, 1)
                ymax_pct = round(ymin_pct + band * 0.88, 1)

            page_bars_seen[pg] += 1

            # shape_type (new first-class field) takes priority over bar_shape keywords.
            _shape_type = (b.shape_type or "").lower().strip()
            bar_shape   = (b.bar_shape  or "").lower().replace(" ", "_").replace("-", "_")
            bend_chart_lower = (b.bend_chart_type or "").lower()
            loc_lower   = (b.location or b.description or "").lower()

            # ── Priority 1: shape_type first-class field ──────────────────
            if _shape_type == "circular_hoop":
                shape = "circular_hoop"
            elif _shape_type == "rectangular_hoop":
                shape = "rectangular_hoop"
            elif _shape_type in ("bent_type_2", "u_bar"):
                shape = "u_bar"
            elif _shape_type == "l_bar":
                shape = "right_angle"
            elif _shape_type == "straight":
                shape = "straight"
            elif _shape_type in ("bent_type_11", "j_bar", "c_bar"):
                shape = "j_bar"
            elif _shape_type in ("bent_type_27", "standee"):
                shape = "standee"
            elif _shape_type in ("spi", "spiral"):
                shape = "spiral"
            elif _shape_type == "stirrup":
                shape = "stirrup"
            elif _shape_type in ("hairpin", "support_pin"):
                shape = "hairpin"
            # ── Priority 2: bend_chart_type + bar_shape keyword fallback ──
            elif bend_chart_lower == "spi" or "spiral" in bar_shape:
                shape = "spiral"
            elif bend_chart_lower == "stirrup_per_90" and "hoop" not in loc_lower:
                shape = "stirrup"
            elif "hoop" in bar_shape or "ring" in bar_shape or "circular" in bar_shape:
                shape = "circular_hoop"
            elif "u" in bar_shape or "ubar" in bar_shape:
                shape = "u_bar"
            elif "right" in bar_shape or "angle" in bar_shape or "l_bar" in bar_shape:
                shape = "right_angle"
            # ── Priority 3: location keyword fallback ─────────────────────
            elif any(tok in loc_lower for tok in ("standee", "chair", "support chair")):
                shape = "standee"
            elif any(tok in loc_lower for tok in ("hairpin", "support pin", "support_pin")):
                shape = "hairpin"
            elif any(tok in loc_lower for tok in ("stirrup",)):
                shape = "stirrup"
            else:
                shape = "straight"

            bend_label = b.bend_type or b.bar_shape or ("Straight" if shape == "straight" else "")
            bend_chart  = str(b.bend_chart_type or "0")

            bars_payload.append({
                "struct_key":   key,
                "struct_label": struct_meta[key]["label"],
                "struct_dims":  struct_meta[key]["dims"],
                "mark":  str(b.bar_mark or ""),
                # Coerce to int for stable UI sorting/aggregation; an open
                # count is shown as "—" (like every other missing field).
                "qty":   "—" if _is_open_qty(b.quantity) else _to_int_qty(b.quantity),
                "size":  b.bar_size or "",
                "shape":      shape,
                "shape_type": _shape_type or shape,
                "hoop_od_in": b.hoop_od_in,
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
                "confidence":     float(getattr(b, "confidence", 0.5)),
                "evidence_text":  str(b.evidence_text or ""),
                "description":    str(b.description or ""),
                "page":       pg,
                "ymin":       ymin_pct,
                "ymax":       ymax_pct,
                "xmin":       xmin_pct,
                "xmax":       xmax_pct,
                "tight_bbox": has_tight_bbox,
            })

    # Guard against mixed int/string quantities so export never raises TypeError.
    total_qty  = sum(_to_int_qty(b.quantity) for b in bar_records)
    open_qty   = sum(1 for b in bar_records if _is_open_qty(b.quantity))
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
        # Known pieces only; open counts are named, never added in as 0.
        total_qty=f"{total_qty} + {open_qty} open" if open_qty else str(total_qty),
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
    total_qty: str,
    sizes_str: str,
    struct_count: int,
) -> str:

    title_suffix = f" // {job_id}" if job_id else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>cnstruct — barlist{title_suffix}</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><rect width='32' height='32' rx='2' fill='%23000'/><text x='16' y='22' font-family='monospace' font-size='15' font-weight='900' fill='%23fff' text-anchor='middle'>CN</text></svg>">
<style>
  :root {{
    --bg: #ffffff;
    --surface: #f7f7f8;
    --surface2: #eeeff1;
    --border: #d4d4d8;
    --border-strong: #a1a1aa;
    --accent: #000000;
    --accent-dim: #3f3f46;
    --accent-bg: rgba(0,0,0,0.04);
    --text: #18181b;
    --text-bright: #000000;
    --text-dim: #71717a;
    --text-muted: #a1a1aa;
    --row-hover: #f4f4f5;
    --row-active: #eeeff1;
    --mono: 'SF Mono', 'Cascadia Code', 'JetBrains Mono', Consolas, 'Liberation Mono', monospace;
    --sans: -apple-system, BlinkMacSystemFont, 'Inter', 'Segoe UI', system-ui, sans-serif;
  }}
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: var(--sans);
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    font-size: 12px;
    -webkit-font-smoothing: antialiased;
  }}

  /* ── Header ── */
  header {{
    background: #000;
    border-bottom: 1px solid var(--border);
    padding: 0 16px;
    height: 42px;
    display: flex;
    align-items: center;
    gap: 10px;
    flex-shrink: 0;
  }}
  .logo {{
    background: #fff;
    color: #000;
    font-family: var(--mono);
    font-weight: 800;
    font-size: 9px;
    letter-spacing: -0.5px;
    padding: 2px 5px;
    border-radius: 2px;
    line-height: 1;
  }}
  header h1 {{
    font-family: var(--mono);
    font-size: 12px; font-weight: 700;
    color: #fff; letter-spacing: -0.2px;
  }}
  header .sub {{
    font-family: var(--mono);
    font-size: 11px; color: #a1a1aa;
  }}
  .stats {{ margin-left: auto; display: flex; gap: 20px; }}
  .stat {{ text-align: right; }}
  .stat-val {{
    font-family: var(--mono);
    font-size: 14px; font-weight: 800;
    color: #fff;
  }}
  .stat-lbl {{
    font-family: var(--mono);
    font-size: 8px; font-weight: 700;
    color: #a1a1aa;
    text-transform: uppercase;
    letter-spacing: 0.1em;
  }}

  /* ── Main ── */
  .main {{ display: flex; flex: 1; overflow: hidden; }}

  /* ── Left panel ── */
  .left-panel {{
    width: 58%;
    display: flex;
    flex-direction: column;
    border-right: 1px solid var(--border);
    overflow: hidden;
    background: var(--bg);
  }}
  .panel-header {{
    padding: 7px 14px;
    background: var(--surface2);
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    gap: 8px;
    font-family: var(--mono);
    font-size: 9px;
    font-weight: 700;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
    flex-shrink: 0;
  }}
  .panel-header .dot {{
    width: 5px; height: 5px; border-radius: 1px;
    background: var(--accent);
    flex-shrink: 0;
  }}

  /* Structure info strip */
  .struct-bar {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 5px 14px 0 14px;
    font-size: 11px;
    color: var(--text-dim);
    flex-shrink: 0;
  }}
  .struct-bar-row {{
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
    align-items: center;
    min-height: 22px;
    padding-bottom: 4px;
  }}
  .struct-bar-row + .struct-bar-row {{
    border-top: 1px solid var(--border);
    padding-top: 4px;
  }}
  .struct-bar span {{ white-space: nowrap; }}
  .struct-bar .val {{ color: var(--text-bright); font-weight: 600; font-family: var(--mono); font-size: 11px; }}
  .struct-bar .tag {{
    background: var(--surface2);
    border: 1px solid var(--border-strong);
    border-radius: 2px;
    padding: 1px 6px;
    color: var(--text);
    font-weight: 600;
    font-size: 10px;
    font-family: var(--mono);
    white-space: nowrap;
  }}
  .struct-bar .tag-loc {{
    background: var(--surface2);
    border-color: var(--border-strong);
    color: var(--text-dim);
  }}
  .struct-bar .tag-warn {{
    background: rgba(220,38,38,0.06);
    border-color: rgba(220,38,38,0.3);
    color: #dc2626;
  }}
  .struct-bar .evidence-text {{
    font-family: var(--mono);
    font-size: 10px;
    color: var(--text-muted);
    font-style: italic;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 340px;
    flex-shrink: 1;
  }}

  /* Table */
  .table-wrap {{ overflow-y: auto; flex: 1; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; }}
  thead th {{
    position: sticky; top: 0; z-index: 2;
    background: var(--surface2);
    border-bottom: 1px solid var(--border-strong);
    padding: 6px 8px;
    text-align: left;
    font-family: var(--mono);
    font-size: 9px; font-weight: 700;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    white-space: nowrap;
    user-select: none;
  }}
  thead th.center {{ text-align: center; }}
  tbody tr {{
    border-bottom: 1px solid var(--border);
    cursor: pointer;
    transition: background 0.08s;
  }}
  tbody tr:hover {{ background: var(--row-hover); }}
  tbody tr.active {{
    background: var(--row-active);
    box-shadow: inset 2px 0 0 var(--accent);
  }}
  td {{ padding: 6px 8px; vertical-align: middle; }}
  td.center {{ text-align: center; }}

  /* Structure group divider row */
  tr.struct-group-row {{
    background: var(--surface2);
    cursor: default !important;
  }}
  tr.struct-group-row:hover {{ background: var(--surface2) !important; }}
  tr.struct-group-row td {{
    padding: 4px 8px;
    font-family: var(--mono);
    font-size: 9px; font-weight: 700;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    border-bottom: 1px solid var(--border);
  }}

  /* Mark cell */
  .mark-cell {{ display: flex; align-items: center; gap: 6px; }}
  .mark-num {{
    background: #000;
    color: #fff; font-weight: 800; font-size: 10px;
    font-family: var(--mono);
    width: 20px; height: 20px; border-radius: 2px;
    display: flex; align-items: center; justify-content: center;
    flex-shrink: 0;
  }}
  .mark-num.review {{
    background: transparent;
    color: #dc2626;
    border: 1.5px solid #dc2626;
  }}
  /* Copy-to-clipboard cell */
  .copy-cell {{
    opacity: 0;
    transition: opacity 0.12s;
    cursor: pointer;
    user-select: none;
  }}
  tr:hover .copy-cell {{ opacity: 1; }}
  .copy-icon {{ font-size: 13px; color: var(--text-dim); }}
  .copy-icon.copied {{ color: #22c55e; }}

  /* Low-confidence row (confidence < 0.5) — amber tint, similar to amber highlight */
  tr.low-confidence {{
    background: rgba(253,224,71,0.13) !important;
  }}
  tr.low-confidence:hover {{
    background: rgba(253,224,71,0.22) !important;
  }}
  tr.low-confidence.active {{
    background: rgba(253,224,71,0.32) !important;
  }}
  .confidence-badge {{
    display: inline-block; padding: 1px 5px; border-radius: 2px;
    font-size: 9px; font-weight: 700; white-space: nowrap;
    font-family: var(--mono);
    background: rgba(253,224,71,0.25);
    color: #b45309;
    border: 1px solid #fbbf24;
  }}
  .shape-svg {{ flex-shrink: 0; }}

  /* Badges */
  .badge {{
    display: inline-block; padding: 1px 6px; border-radius: 2px;
    font-size: 9px; font-weight: 700; white-space: nowrap;
    font-family: var(--mono);
    letter-spacing: 0.02em;
  }}
  .badge-straight {{ background: var(--surface2);  color: var(--text-dim); border: 1px solid var(--border); }}
  .badge-right    {{ background: var(--surface2);  color: var(--text);     border: 1px solid var(--border-strong); }}
  .badge-ubar     {{ background: var(--accent-bg); color: var(--accent);   border: 1px solid var(--accent-dim); }}
  .badge-hoop     {{ background: #fdf4ff; color: #9333ea; border: 1px solid #d8b4fe; font-weight: 600; }}
  .badge-stirrup  {{ background: #f0fdf4; color: #16a34a; border: 1px solid #86efac; font-weight: 600; }}
  .badge-spiral   {{ background: #eef2ff; color: #4338ca; border: 1px solid #a5b4fc; font-weight: 600; }}
  .badge-support  {{ background: #fffbeb; color: #d97706; border: 1px solid #fcd34d; font-weight: 600; }}
  .badge-jbar     {{ background: #fff1f2; color: #e11d48; border: 1px solid #fda4af; font-weight: 600; }}

  .dim    {{ font-family: var(--mono); font-size: 11px; color: var(--text-dim); }}
  .dim-na {{ color: var(--text-muted); }}
  .cl-est {{ color: var(--text-dim); font-family: var(--mono); font-size: 11px; }}
  .cl-fab {{ color: var(--text-bright); font-family: var(--mono); font-size: 11px; font-weight: 700; }}
  .cl-jip {{ color: var(--text-muted); font-family: var(--mono); font-size: 10px; }}
  .location-text {{ font-size: 10.5px; color: var(--text-dim); max-width: 120px; line-height: 1.3; }}

  /* ── Right panel ── */
  .right-panel {{ flex: 1; display: flex; flex-direction: column; overflow: hidden; background: var(--bg); }}

  /* Zoom bar */
  .zoom-bar {{
    padding: 4px 10px;
    background: var(--surface2);
    border-bottom: 1px solid var(--border);
    display: flex; align-items: center; gap: 6px;
    font-family: var(--mono);
    font-size: 10px; color: var(--text-dim);
    flex-shrink: 0;
  }}
  .zoom-btn {{
    background: var(--bg); border: 1px solid var(--border);
    color: var(--text); width: 22px; height: 22px; border-radius: 2px;
    cursor: pointer; font-size: 13px;
    display: flex; align-items: center; justify-content: center;
    transition: border-color 0.1s;
  }}
  .zoom-btn:hover {{ border-color: var(--accent); }}
  .zoom-btn.text {{ width: auto; padding: 0 7px; font-size: 10px; font-weight: 700; }}

  /* Page switcher */
  .page-btn {{
    background: var(--bg); border: 1px solid var(--border);
    color: var(--text-dim); padding: 1px 7px; border-radius: 2px;
    font-family: var(--mono); font-size: 10px;
    cursor: pointer; transition: all 0.1s;
  }}
  .page-btn:hover {{ border-color: var(--border-strong); color: var(--text); }}
  .page-btn.active {{ background: #000; border-color: #000; color: #fff; font-weight: 700; }}

  #zoom-level {{ min-width: 32px; text-align: center; font-weight: 700; color: var(--text); }}
  #active-bar-label {{ margin-left: auto; font-size: 10px; color: var(--text-dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}

  /* Viewer */
  .viewer-wrap {{
    flex: 1; overflow: auto; position: relative;
    background: #e4e4e7;
  }}
  .img-container {{
    position: relative; display: inline-block; min-width: 100%;
  }}
  #pdf-img {{
    display: block; width: 100%; height: auto;
  }}

  /* Highlight overlay */
  @keyframes hl-pulse {{
    0%   {{ box-shadow: 0 0 0 0 rgba(251,191,36,0.8); }}
    60%  {{ box-shadow: 0 0 0 10px rgba(251,191,36,0); }}
    100% {{ box-shadow: 0 0 0 0 rgba(251,191,36,0); }}
  }}
  .highlight-box {{
    position: absolute;
    pointer-events: none;
    background: rgba(253,224,71,0.28);
    border-top: 2px solid #d97706;
    border-bottom: 2px solid #d97706;
    transition: top 0.18s ease, left 0.18s ease, width 0.18s ease, height 0.18s ease, opacity 0.18s ease;
    opacity: 0;
  }}
  .highlight-box.tight {{
    border-left: 2px solid #d97706;
    border-right: 2px solid #d97706;
    border-radius: 3px;
    background: rgba(253,224,71,0.35);
  }}
  .highlight-box.visible {{
    opacity: 1;
    animation: hl-pulse 0.9s ease-out;
  }}
  .hl-label {{
    position: absolute; top: -22px; left: 0;
    background: #d97706; color: #fff;
    font-family: var(--mono);
    font-size: 9px; font-weight: 800;
    letter-spacing: 0.03em;
    padding: 2px 8px; border-radius: 2px 2px 0 0;
    white-space: nowrap;
    max-width: 320px; overflow: hidden; text-overflow: ellipsis;
  }}
  .hl-evidence {{
    position: absolute; bottom: -18px; left: 0;
    background: #fff; color: var(--text-dim);
    font-family: var(--mono);
    font-size: 9px; font-weight: 500;
    padding: 2px 8px; border-radius: 0 0 2px 2px;
    border: 1px solid var(--border);
    white-space: nowrap; max-width: 380px;
    overflow: hidden; text-overflow: ellipsis;
  }}

  /* Intro tip */
  .intro-overlay {{
    position: absolute; top: 50%; left: 50%;
    transform: translate(-50%, -50%);
    background: var(--bg);
    border: 1px solid var(--border); border-radius: 3px;
    padding: 16px 22px; text-align: center;
    pointer-events: none; transition: opacity 0.3s;
    box-shadow: 0 4px 16px rgba(0,0,0,0.08);
  }}
  .intro-overlay.hidden {{ opacity: 0; }}
  .intro-overlay p {{
    font-family: var(--mono);
    font-size: 11px; color: var(--text-dim); line-height: 1.7;
  }}
  .intro-overlay .arrow {{ font-size: 18px; margin-bottom: 4px; color: var(--accent); }}

  /* No image placeholder */
  .no-page {{
    position: absolute; top: 50%; left: 50%;
    transform: translate(-50%, -50%);
    text-align: center; color: var(--text-muted);
  }}
  .no-page .icon {{ font-size: 28px; margin-bottom: 8px; opacity: 0.3; }}
  .no-page p {{ font-family: var(--mono); font-size: 11px; line-height: 1.7; }}

  /* Scrollbars */
  ::-webkit-scrollbar {{ width: 5px; height: 5px; }}
  ::-webkit-scrollbar-track {{ background: transparent; }}
  ::-webkit-scrollbar-thumb {{ background: #ccc; border-radius: 1px; }}
</style>
</head>
<body>

<header>
  <span class="logo">CN</span>
  <h1>cnstruct</h1>
  <span style="color:var(--text-muted);font-size:11px">/</span>
  <span class="sub">barlist{title_suffix}</span>
  <div class="stats">
    <div class="stat"><div class="stat-val">{struct_count}</div><div class="stat-lbl">Structures</div></div>
    <div class="stat"><div class="stat-val">{mark_count}</div><div class="stat-lbl">Marks</div></div>
    <div class="stat"><div class="stat-val">{total_qty}</div><div class="stat-lbl">Total Pcs</div></div>
    <div class="stat"><div class="stat-val">{sizes_str}</div><div class="stat-lbl">Sizes</div></div>
  </div>
</header>

<div class="main">

  <!-- LEFT: barlist table -->
  <div class="left-panel">
    <div class="panel-header">
      <div class="dot"></div>
      Barlist &mdash; select row to locate in drawing
    </div>
    <div class="struct-bar" id="struct-info-bar">
      <div class="struct-bar-row" id="struct-bar-row1">
        <span style="color:var(--text-dim);font-style:italic">Select a bar to see structure info</span>
      </div>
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
            <th class="center" title="Copy row to clipboard" style="width:28px"></th>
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
      <div class="dot"></div>
      Source Drawing &mdash; {pdf_name}
    </div>
    <div class="viewer-wrap" id="viewer">
      <div class="img-container" id="img-container">
        <img id="pdf-img" src="" alt="" style="display:none" draggable="false">
        <div class="highlight-box" id="highlight-box">
          <span class="hl-label" id="hl-label"></span>
          <span class="hl-evidence" id="hl-evidence" style="display:none"></span>
        </div>
        <div class="intro-overlay" id="intro-overlay">
          <div class="arrow">&uarr;</div>
          <p>Select a bar mark<br>in the table to highlight<br>its location in the drawing</p>
        </div>
        <div class="no-page" id="no-page" style="display:none">
          <div class="icon">&mdash;</div>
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
  return `<svg class="shape-svg" width="32" height="16" viewBox="0 0 32 16">
    <line x1="2" y1="8" x2="30" y2="8" stroke="#71717a" stroke-width="2" stroke-linecap="round"/>
  </svg>`;
}}
function svgRightAngle() {{
  return `<svg class="shape-svg" width="32" height="20" viewBox="0 0 32 20">
    <polyline points="2,18 2,4 30,4" fill="none" stroke="#000" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}}
function svgUBar() {{
  return `<svg class="shape-svg" width="32" height="20" viewBox="0 0 32 20">
    <path d="M2,4 L2,16 Q2,18 4,18 L28,18 Q30,18 30,16 L30,4" fill="none" stroke="#000" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}}

// Circular hoop — a clean ring with a visible lap gap and a small tick mark
// showing where the overlap begins, so detailers can see it's a closed loop.
//   cx,cy = 16,13  r = 9  → ring sits in a 32×26 canvas
//   Gap at top (≈ 30°) represents the lap splice zone
//   Two short end-ticks show the bar tail directions
function svgCircularHoop() {{
  const cx = 16, cy = 13, r = 9;
  // Arc from ~210° back to ~330° — leaves a ~120° gap at the top
  // In SVG angles: 0° = 3 o'clock, angles increase clockwise
  // Gap centre at 90° (top). Gap half-angle = 18°.
  // Arc start = 90+18 = 108°, Arc end = 90-18+360 = 432° = 72°
  // (draw the long arc: large-arc-flag=1)
  const toRad = a => a * Math.PI / 180;
  const startDeg = 108, endDeg = 72;
  const x1 = cx + r * Math.cos(toRad(startDeg));
  const y1 = cy + r * Math.sin(toRad(startDeg));
  const x2 = cx + r * Math.cos(toRad(endDeg));
  const y2 = cy + r * Math.sin(toRad(endDeg));
  // short tail lines extending outward from the gap ends (~20px each)
  const tailLen = 5;
  const tx1 = x1 + tailLen * Math.cos(toRad(startDeg));
  const ty1 = y1 + tailLen * Math.sin(toRad(startDeg));
  const tx2 = x2 + tailLen * Math.cos(toRad(endDeg));
  const ty2 = y2 + tailLen * Math.sin(toRad(endDeg));
  return `<svg class="shape-svg" width="32" height="26" viewBox="0 0 32 26">
    <defs>
      <radialGradient id="hoopGrad" cx="50%" cy="50%" r="50%">
        <stop offset="0%"   stop-color="#f3e8ff"/>
        <stop offset="100%" stop-color="#e9d5ff"/>
      </radialGradient>
    </defs>
    <!-- shadow ring for depth -->
    <circle cx="${{cx}}" cy="${{cy}}" r="${{r}}" fill="none" stroke="#c4b5fd" stroke-width="4.5" stroke-linecap="round"
      stroke-dasharray="100" opacity="0.35"/>
    <!-- main ring arc -->
    <path d="M${{x1.toFixed(2)}},${{y1.toFixed(2)}} A${{r}},${{r}} 0 1,1 ${{x2.toFixed(2)}},${{y2.toFixed(2)}}"
          fill="none" stroke="#7c3aed" stroke-width="2.2" stroke-linecap="round"/>
    <!-- lap tail left -->
    <line x1="${{x1.toFixed(2)}}" y1="${{y1.toFixed(2)}}" x2="${{tx1.toFixed(2)}}" y2="${{ty1.toFixed(2)}}"
          stroke="#7c3aed" stroke-width="2.2" stroke-linecap="round"/>
    <!-- lap tail right -->
    <line x1="${{x2.toFixed(2)}}" y1="${{y2.toFixed(2)}}" x2="${{tx2.toFixed(2)}}" y2="${{ty2.toFixed(2)}}"
          stroke="#7c3aed" stroke-width="2.2" stroke-linecap="round"/>
    <!-- centre dot -->
    <circle cx="${{cx}}" cy="${{cy}}" r="1.4" fill="#7c3aed" opacity="0.5"/>
  </svg>`;
}}

// Rectangular hoop — closed rectangle with a small corner-tick showing the lap
function svgRectHoop() {{
  return `<svg class="shape-svg" width="32" height="22" viewBox="0 0 32 22">
    <!-- shadow -->
    <rect x="3.5" y="3.5" width="25" height="15" rx="2" ry="2"
          fill="none" stroke="#c4b5fd" stroke-width="4" opacity="0.3"/>
    <!-- main rect (open gap at top-right corner) -->
    <path d="M24,4 L28,4 Q29,4 29,5 L29,17 Q29,18 28,18 L4,18 Q3,18 3,17 L3,5 Q3,4 4,4 L20,4"
          fill="none" stroke="#7c3aed" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    <!-- lap tail -->
    <line x1="24" y1="4" x2="26" y2="2" stroke="#7c3aed" stroke-width="2" stroke-linecap="round"/>
    <line x1="20" y1="4" x2="22" y2="2" stroke="#7c3aed" stroke-width="2" stroke-linecap="round"/>
  </svg>`;
}}

// Stirrup — green closed rectangular tie with 135° seismic hook tails at top corners.
// The tails angle inward (toward stirrup centre) per ACI seismic hook requirement.
function svgStirrup() {{
  return `<svg class="shape-svg" width="32" height="22" viewBox="0 0 32 22">
    <!-- soft shadow -->
    <rect x="4" y="7" width="24" height="12" rx="2" fill="none" stroke="#86efac" stroke-width="4" opacity="0.35"/>
    <!-- main closed rectangle body -->
    <rect x="4" y="7" width="24" height="12" rx="1.5" fill="none" stroke="#16a34a" stroke-width="2"/>
    <!-- left 135° seismic hook tail: from top-left corner going up and inward -->
    <line x1="4" y1="7" x2="8" y2="3" stroke="#16a34a" stroke-width="2" stroke-linecap="round"/>
    <!-- right 135° seismic hook tail: mirror image, from top-right going up and inward -->
    <line x1="28" y1="7" x2="24" y2="3" stroke="#16a34a" stroke-width="2" stroke-linecap="round"/>
  </svg>`;
}}

// Spiral / SPI — indigo 3-coil helix viewed from the side.
// Front arc (bottom half of each ellipse) = solid. Back arc (top half) = faint.
// Right-side spine connects the coils. Lead tail exits at top.
function svgSpiral() {{
  // Each coil at y = 8, 14, 20 with ry=3.5 (front bulge +3.5, back bulge -3.5)
  return `<svg class="shape-svg" width="32" height="28" viewBox="0 0 32 28">
    <!-- back halves (faint, going "behind") -->
    <path d="M 6,8  Q 16,4.5  26,8"  fill="none" stroke="#4338ca" stroke-width="1.5" opacity="0.28"/>
    <path d="M 6,14 Q 16,10.5 26,14" fill="none" stroke="#4338ca" stroke-width="1.5" opacity="0.28"/>
    <path d="M 6,20 Q 16,16.5 26,20" fill="none" stroke="#4338ca" stroke-width="1.5" opacity="0.28"/>
    <!-- front halves (solid) -->
    <path d="M 6,8  Q 16,11.5 26,8"  fill="none" stroke="#4338ca" stroke-width="2.2" stroke-linecap="round"/>
    <path d="M 6,14 Q 16,17.5 26,14" fill="none" stroke="#4338ca" stroke-width="2.2" stroke-linecap="round"/>
    <path d="M 6,20 Q 16,23.5 26,20" fill="none" stroke="#4338ca" stroke-width="2.2" stroke-linecap="round"/>
    <!-- right-side spine (front/visible edge of the cylinder) -->
    <line x1="26" y1="8" x2="26" y2="20" stroke="#4338ca" stroke-width="2"/>
    <!-- lead tail going up from top coil -->
    <line x1="26" y1="8" x2="26" y2="4"  stroke="#4338ca" stroke-width="2" stroke-linecap="round"/>
    <!-- trailing tail at bottom (faint) -->
    <line x1="6" y1="20" x2="6" y2="24" stroke="#4338ca" stroke-width="1.5" opacity="0.4" stroke-linecap="round"/>
  </svg>`;
}}

// Standee / Chair (bent_type_27) — amber inverted-Π shape with outward-pointing feet.
// The two legs embed into the footing; the flat top supports the bottom mat above it.
function svgStandee() {{
  return `<svg class="shape-svg" width="32" height="24" viewBox="0 0 32 24">
    <!-- top bar (the seat the rebar rests on) -->
    <line x1="6" y1="6" x2="26" y2="6" stroke="#d97706" stroke-width="2.2" stroke-linecap="round"/>
    <!-- left leg going down -->
    <line x1="6" y1="6" x2="6" y2="20" stroke="#d97706" stroke-width="2.2" stroke-linecap="round"/>
    <!-- right leg going down -->
    <line x1="26" y1="6" x2="26" y2="20" stroke="#d97706" stroke-width="2.2" stroke-linecap="round"/>
    <!-- left foot turning outward (embedment in footing) -->
    <line x1="6" y1="20" x2="2" y2="20" stroke="#d97706" stroke-width="2.2" stroke-linecap="round"/>
    <!-- right foot turning outward -->
    <line x1="26" y1="20" x2="30" y2="20" stroke="#d97706" stroke-width="2.2" stroke-linecap="round"/>
    <!-- dashed slab line — shows the bar sits at a specific elevation -->
    <line x1="1" y1="13" x2="31" y2="13" stroke="#d97706" stroke-width="1"
          stroke-dasharray="3,2.5" opacity="0.45" stroke-linecap="round"/>
  </svg>`;
}}

// J-bar / C-bar (bent_type_11) — rose/red J-shape.
// Vertical main leg, curved return at the base, short horizontal kick at top.
// Represents the mk500 "c BARS" family and similar bent verticals.
function svgJBar() {{
  return `<svg class="shape-svg" width="32" height="26" viewBox="0 0 32 26">
    <!-- short top kick (B dimension going right) -->
    <line x1="14" y1="4" x2="22" y2="4" stroke="#e11d48" stroke-width="2.2" stroke-linecap="round"/>
    <!-- main straight vertical leg (D dimension) -->
    <line x1="14" y1="4" x2="14" y2="19" stroke="#e11d48" stroke-width="2.2" stroke-linecap="round"/>
    <!-- bottom return: curves right and short (C dimension) -->
    <path d="M 14,19 Q 14,23 18,23 L 24,23"
          fill="none" stroke="#e11d48" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}}

// Hairpin / Support pin — amber tight-U clip shape, shorter and more compact than a spreader.
// Used as footing-embedded support bars (support pins, hairpin ties).
function svgHairpin() {{
  return `<svg class="shape-svg" width="32" height="20" viewBox="0 0 32 20">
    <!-- tight U clip with rounded base -->
    <path d="M 8,4 L 8,11 Q 8,16 16,16 Q 24,16 24,11 L 24,4"
          fill="none" stroke="#d97706" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
    <!-- faint slab / mat line showing it supports reinforcement above -->
    <line x1="3" y1="18" x2="29" y2="18"
          stroke="#d97706" stroke-width="1" stroke-dasharray="3,2.5" opacity="0.4" stroke-linecap="round"/>
  </svg>`;
}}

function getShapeSvg(shape) {{
  if (shape === 'circular_hoop')    return svgCircularHoop();
  if (shape === 'rectangular_hoop') return svgRectHoop();
  if (shape === 'stirrup')          return svgStirrup();
  if (shape === 'spiral')           return svgSpiral();
  if (shape === 'standee')          return svgStandee();
  if (shape === 'j_bar')            return svgJBar();
  if (shape === 'hairpin')          return svgHairpin();
  if (shape === 'u_bar')            return svgUBar();
  if (shape === 'right_angle')      return svgRightAngle();
  return svgStraight();
}}

// ── Badge HTML ────────────────────────────────────────────────────────────
function getBadge(shape, bend_type, bend_chart) {{
  const skipT = new Set(['0', 'circular_hoop', 'stirrup_per_90', 'SPI', 'spi']);
  const t = (bend_chart && !skipT.has(bend_chart)) ? ` / T${{bend_chart}}` : '';
  const defaultLabel = {{
    circular_hoop:    'Circ. Hoop',
    rectangular_hoop: 'Rect. Hoop',
    stirrup:          'Stirrup',
    spiral:           'Spiral',
    standee:          'Standee',
    j_bar:            'J-Bar',
    hairpin:          'Hairpin',
    u_bar:            'U-Bar',
    right_angle:      'Right Angle',
    straight:         'Straight',
  }}[shape] || 'Straight';
  const label = bend_type || defaultLabel;
  if (shape === 'circular_hoop' || shape === 'rectangular_hoop')
                           return `<span class="badge badge-hoop"    >${{label}}${{t}}</span>`;
  if (shape === 'stirrup') return `<span class="badge badge-stirrup" >${{label}}${{t}}</span>`;
  if (shape === 'spiral')  return `<span class="badge badge-spiral"  >${{label}}${{t}}</span>`;
  if (shape === 'standee' || shape === 'hairpin')
                           return `<span class="badge badge-support" >${{label}}${{t}}</span>`;
  if (shape === 'j_bar')   return `<span class="badge badge-jbar"    >${{label}}${{t}}</span>`;
  if (shape === 'straight')    return `<span class="badge badge-straight">${{label}}${{t}}</span>`;
  if (shape === 'right_angle') return `<span class="badge badge-right"  >${{label}}${{t}}</span>`;
  if (shape === 'u_bar')       return `<span class="badge badge-ubar"   >${{label}}${{t}}</span>`;
  return `<span class="badge">${{label}}${{t}}</span>`;
}}

// ── Copy row to clipboard ─────────────────────────────────────────────────
function copyBarRow(idx, cell) {{
  const b = BARS[idx];
  if (!b) return;
  const fields = [
    ['Mark', b.mark], ['Qty', b.qty], ['Size', b.size],
    ['BendType', b.bend_type || b.shape], ['A', b.A], ['B', b.B], ['G', b.G],
    ['Spacing', b.spacing], ['Location', b.location],
    ['EstCL', b.est_cl], ['FabCL', b.fab_cl],
    ['Structure', b.struct_label || ''],
  ];
  const tsv = fields.map(([, v]) => (v === undefined || v === null ? '' : String(v))).join('\t');
  navigator.clipboard.writeText(tsv).then(() => {{
    const icon = cell.querySelector('.copy-icon');
    if (icon) {{
      icon.classList.add('copied');
      icon.textContent = '✓';
      setTimeout(() => {{ icon.classList.remove('copied'); icon.innerHTML = '&#9113;'; }}, 1400);
    }}
  }}).catch(() => {{
    // Fallback for browsers without clipboard API
    const ta = document.createElement('textarea');
    ta.value = tsv;
    ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
  }});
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
    gh.innerHTML = `<td colspan="13">${{meta}}</td>`;
    tbody.appendChild(gh);
    lastKey = b.struct_key;
  }}

  const tr = document.createElement('tr');
  tr.dataset.idx = idx;
  // Amber tint for low-confidence rows (confidence < 0.5)
  if (typeof b.confidence === 'number' && b.confidence < 0.5) {{
    tr.classList.add('low-confidence');
  }}
  tr.innerHTML = `
    <td>
      <div class="mark-cell">
        <span class="mark-num${{b.needs_review ? ' review' : ''}}" title="${{b.review_reason || ''}}">${{b.mark}}</span>
        ${{getShapeSvg(b.shape)}}
      </div>
    </td>
    <td class="center" style="font-weight:600">${{b.qty}}</td>
    <td class="center" style="font-weight:700">${{b.size}}</td>
    <td>${{getBadge(b.shape, b.bend_type, b.bend_chart)}}</td>
    <td class="center dim">${{b.A}}</td>
    <td class="center dim${{b.B === '—' ? ' dim-na' : ''}}">${{b.B}}</td>
    <td class="center dim${{b.G === '—' ? ' dim-na' : ''}}">${{b.G}}</td>
    <td style="font-size:11.5px;white-space:nowrap">${{b.spacing}}</td>
    <td><div class="location-text">${{b.location}}</div></td>
    <td class="center cl-est">${{b.est_cl}}</td>
    <td class="center cl-fab">${{b.fab_cl}}</td>
    <td class="center cl-jip">${{b.jip}}</td>
    <td class="center copy-cell" title="Copy row to clipboard" onclick="event.stopPropagation();copyBarRow(${{idx}}, this)">
      <span class="copy-icon">&#9113;</span>
    </td>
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
let pendingHighlightBar = null;  // bar to highlight once image finishes loading

// ── Load page image ───────────────────────────────────────────────────────
function loadPage(pnum, afterLoad) {{
  const img    = document.getElementById('pdf-img');
  const noPage = document.getElementById('no-page');
  const key    = String(pnum);

  // Update page switcher buttons
  document.querySelectorAll('.page-btn').forEach(b => {{
    b.classList.toggle('active', b.dataset.page === key);
  }});

  if (PAGES[key]) {{
    // Attach load handler BEFORE setting src so it fires even for cached images.
    img.onload = function() {{
      img.onload = null;
      if (afterLoad) afterLoad();
    }};
    img.src = 'data:image/png;base64,' + PAGES[key];
    img.style.display = 'block';
    noPage.style.display = 'none';
  }} else {{
    img.onload = null;
    img.style.display = 'none';
    img.src = '';
    noPage.style.display = 'block';
    if (afterLoad) afterLoad();  // still fire so pending state clears
  }}
  currentPage = pnum;
}}

// ── Update structure info bar ─────────────────────────────────────────────
function updateStructBar(b) {{
  const bar = document.getElementById('struct-info-bar');

  // Row 1: structure-level context
  let row1 = [];
  if (b.struct_label) row1.push(`<span class="tag">${{b.struct_label}}</span>`);
  if (b.struct_dims)  row1.push(`<span style="font-weight:600;color:var(--text)">${{b.struct_dims}}</span>`);
  if (b.page)         row1.push(`<span>Pg <span class="val">${{b.page}}</span></span>`);

  // Row 2: selected bar details
  let row2 = [];
  if (b.location)  row2.push(`<span class="tag tag-loc">${{b.location}}</span>`);
  if (b.size)      row2.push(`<span>Size <span class="val">${{b.size}}</span></span>`);
  if (b.qty)       row2.push(`<span>Qty <span class="val">${{b.qty}}</span> pcs</span>`);
  if (b.spacing && b.spacing !== '—' && b.spacing !== '') row2.push(`<span>Spacing <span class="val">${{b.spacing}}</span></span>`);
  if (b.fab_cl && b.fab_cl !== '—') row2.push(`<span>Cut Length <span class="val">${{b.fab_cl}}</span></span>`);
  if (b.needs_review && b.review_reason) row2.push(`<span class="tag tag-warn">⚠ ${{b.review_reason}}</span>`);
  if (typeof b.confidence === 'number' && b.confidence < 0.5) {{
    row2.push(`<span class="confidence-badge" title="Model confidence: ${{(b.confidence*100).toFixed(0)}}%">⚡ low confidence ${{(b.confidence*100).toFixed(0)}}%</span>`);
  }}
  if (b.evidence_text) row2.push(`<span class="evidence-text" title="${{b.evidence_text}}">"${{b.evidence_text}}"</span>`);

  let html = `<div class="struct-bar-row" id="struct-bar-row1">${{row1.map(p=>`<span>${{p}}</span>`).join('')}}</div>`;
  if (row2.length) html += `<div class="struct-bar-row" id="struct-bar-row2">${{row2.join('')}}</div>`;
  bar.innerHTML = html;
}}

// ── Scroll viewer so the highlight is vertically centered ─────────────────
function scrollToHighlight(b) {{
  const img    = document.getElementById('pdf-img');
  const viewer = document.getElementById('viewer');
  const imgH   = img.offsetHeight || 1;
  const midPx  = ((b.ymin + b.ymax) / 2 / 100) * imgH;
  viewer.scrollTo({{ top: Math.max(0, midPx - viewer.clientHeight * 0.45), behavior: 'smooth' }});
}}

// ── Select bar ────────────────────────────────────────────────────────────
function selectBar(idx, tr) {{
  if (activeTr) activeTr.classList.remove('active');
  activeTr  = tr;
  activeIdx = idx;
  tr.classList.add('active');

  const b = BARS[idx];
  updateStructBar(b);

  const box   = document.getElementById('highlight-box');
  const label = document.getElementById('hl-label');
  const intro = document.getElementById('intro-overlay');
  const info  = document.getElementById('active-bar-label');

  intro.classList.add('hidden');
  info.textContent = `Mark ${{b.mark}} · ${{b.qty}} pcs ${{b.size}} · ${{b.bend_type || ''}}`;

  // If we need to switch pages, wait for the image to fully load before
  // positioning the highlight — otherwise img.offsetHeight is stale/wrong.
  if (b.page !== currentPage) {{
    loadPage(b.page, function() {{
      applyHighlight(b, box, label);
      scrollToHighlight(b);
    }});
  }} else {{
    applyHighlight(b, box, label);
    scrollToHighlight(b);
  }}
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

  // Re-trigger pulse animation on every new selection
  box.classList.remove('visible');
  void box.offsetWidth;  // force reflow so animation restarts
  box.classList.add('visible');

  if (label) label.textContent = `Mark ${{b.mark}} — ${{b.qty}} pcs ${{b.size}}`;

  // Show evidence text below the highlight box
  const evEl = document.getElementById('hl-evidence');
  if (evEl) {{
    if (b.evidence_text) {{
      evEl.textContent = '📍 ' + b.evidence_text;
      evEl.style.display = 'block';
    }} else {{
      evEl.style.display = 'none';
    }}
  }}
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
