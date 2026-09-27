"""Static CNStruct-styled result pages (index + one page per example).

Mirrors the Classic BarlistTable columns (Mark | Size | Qty | Length | Type |
Notes) and palette so the benchmark reads like part of CNStruct. Serve with
`python -m http.server -d benchmark/runs/<run>`.
"""
from __future__ import annotations

import html
import subprocess
from pathlib import Path

from vbench.normalize import fmt_len

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2430;--mute:#6b7685;--line:#e3e7ec;--ok:#1f8a4c;--warn:#b7791f;--bad:#c53030;--acc:#2b6cb0}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 -apple-system,Segoe UI,Inter,sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 16px}
h1{font-size:20px;margin:0 0 4px}.sub{color:var(--mute);margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px}
.card h2{font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:var(--mute);margin:0 0 10px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:800px){.grid{grid-template-columns:1fr}}
table.barlist{width:100%;border-collapse:collapse;font-size:13px}
table.barlist th{text-align:left;font-weight:600;color:var(--mute);border-bottom:1px solid var(--line);padding:6px 8px}
table.barlist td{border-bottom:1px solid var(--line);padding:6px 8px}
.mono{font-family:SFMono-Regular,Menlo,monospace}.num{text-align:right}
.pill{display:inline-block;padding:2px 8px;border-radius:99px;font-size:12px;font-weight:600}
.PASS,.ACCEPTED,.MATCH{background:#e6f4ea;color:var(--ok)}.PARTIAL,.MINOR,.LENGTH_ROUNDING,.MARK_DIFFERS,.REVIEW{background:#fdf3e1;color:var(--warn)}
.OBSERVED_DIFF{background:#eef2f7;color:#4a5568}.FAIL,.FABRICATION_CRITICAL,.MISSING,.EXTRA,.WRONG_QTY,.WRONG_SIZE,.WRONG_LENGTH,.WRONG_SHAPE{background:#fde8e8;color:var(--bad)}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px}.kv div{background:var(--bg);border-radius:8px;padding:10px}
.kv b{display:block;font-size:18px}.kv span{color:var(--mute);font-size:12px}
img.plan{max-width:100%;border:1px solid var(--line);border-radius:6px}a{color:var(--acc)}
ul.checks li{margin:4px 0}
"""


def _e(s):
    return html.escape(str(s))


def _flag(r):
    f = r.get("review_flag")
    return f" <span class='pill REVIEW'>{_e(f)}</span>" if f else ""


def _table(rows):
    body = "".join(
        f"<tr><td class='mono'>{_e(r['mark'])}</td><td class='mono'>{_e(r['size'])}</td>"
        f"<td class='mono num'>{r['qty']}</td><td class='mono'>{fmt_len(r['length_in'])}</td>"
        f"<td>{_e(r['shape'])}</td><td>{_e(r['notes'])}{_flag(r)}</td></tr>"
        for r in rows)
    return ("<table class='barlist'><thead><tr><th>Mark</th><th>Size</th><th class='num'>Qty</th>"
            f"<th>Length</th><th>Type</th><th>Notes</th></tr></thead><tbody>{body}</tbody></table>")


def _diff_table(res):
    E, P = res["expected_rows"], res["vista_rows"]
    out = []
    for d in res["diff"]:
        e = E[d["expected"]] if d["expected"] is not None else None
        p = P[d["predicted"]] if d["predicted"] is not None else None
        f = d["fields"]
        def cell(k, fn):
            return (f"{fn(e) if e else '—'} → {fn(p) if p else '—'} "
                    + (f"<span class='pill {f[k]}'>{f[k]}</span>" if k in f else ""))
        out.append(f"<tr><td><span class='pill {d['status']}'>{d['status']}</span></td>"
                   f"<td class='mono'>{cell('size', lambda r: r['size'])}</td>"
                   f"<td class='mono'>{cell('qty', lambda r: r['qty'])}</td>"
                   f"<td class='mono'>{cell('length', lambda r: fmt_len(r['length_in']))}</td>"
                   f"<td class='mono'>{cell('mark', lambda r: r['mark'] or '(none)')}</td>"
                   f"<td class='mono'>{cell('shape', lambda r: r['shape'])}</td>"
                   f"<td class='mono'>{'<br>'.join(_e(c) for c in d.get('failure_classes', []))}</td>"
                   f"<td class='mono'>{_e(', '.join(sorted({k+':'+m['scoring'] for k,m in d.get('meta',{}).items() if m['scoring']!='SCORABLE'})) or ('row ' + d.get('row_scoring','')))}</td></tr>")
    return ("<table class='barlist'><thead><tr><th>Row</th><th>Size exp → Vista</th><th>Qty</th>"
            "<th>Length</th><th>Mark</th><th>Shape</th><th>Failure class</th><th>Not scored</th></tr></thead><tbody>" + "".join(out) + "</tbody></table>")


def _correct_table(res):
    """Practical vs exact, row by row (practical first)."""
    E, P = res["expected_rows"], res["vista_rows"]
    out = []
    for d in res["diff"]:
        c = d.get("correctness") or {}
        q = c.get("qty") or {}
        e = E[d["expected"]] if d["expected"] is not None else None
        p = P[d["predicted"]] if d["predicted"] is not None else None
        what = (e or p or {}).get("notes", "")
        dstr = f"{q['delta']:+d}" if q else ""
        tstr = f"(±{q['tolerance']})" if q else ""
        out.append(f"<tr><td><span class='pill {'PASS' if c.get('practical_row')=='PASS' else 'FAIL'}'>{_e(c.get('practical_row','?'))}</span></td>"
                   f"<td><span class='pill {'PASS' if c.get('exact_row')=='PASS' else 'FAIL'}'>{_e(c.get('exact_row','?'))}</span></td>"
                   f"<td>{_e(c.get('diagnostic',''))}</td>"
                   f"<td class='mono'>{q.get('expected', e['qty'] if e else '—')}</td><td class='mono'>{q.get('vista', p['qty'] if p else '—')}</td>"
                   f"<td class='mono'>{dstr}</td>"
                   f"<td class='mono'>{_e(q.get('exact','—'))}</td><td class='mono'>{_e(q.get('practical','—'))} {tstr}</td>"
                   f"<td>{_e('; '.join(c.get('why', [])))}</td><td class='sub'>{_e(what[:50])}</td></tr>")
    return ("<table class='barlist'><thead><tr><th>Practical row</th><th>Exact row</th><th>Diagnostic</th><th>Exp qty</th>"
            "<th>Vista qty</th><th>Δ</th><th>Exact qty</th><th>Practical qty</th><th>Why not practical</th><th>Row</th></tr></thead><tbody>"
            + "".join(out) + "</tbody></table>")


def _render_plan(res, d: Path, vista_root: Path):
    try:
        subprocess.run(["pdftoppm", "-r", "70", "-png", "-f", "1", "-l", "1",
                        str(vista_root / res["source_pdf"]), str(d / "plan")], check=True)
        return next(d.glob("plan*.png")).name
    except Exception:
        return None


def write(out: Path, meta: dict, results: list):
    vista_root = out.parent.parent.parent
    idx = []
    for r in results:
        d = out / r["example_id"]
        img = _render_plan(r, d, vista_root)
        fab, tr = r["metrics"]["fabrication"], r["metrics"]["trust"]
        checks = "".join(f"<li><span class='pill {'REVIEW' if 'REVIEW' in c['status'] else 'PASS'}'>{_e(c['status'])}</span> {_e(c['note'])}</li>"
                         for c in r["gold_checks"])
        page = f"""<!doctype html><meta charset=utf-8><title>{_e(r['example_id'])}</title><style>{CSS}</style><main>
<a href='../index.html'>← All examples</a>
<h1>{_e(r['example_id'])} <span class='pill {r['status']}'>{r['status']}</span></h1>
<div class='sub'>Mode: {_e(r['mode'])} · Engine: {_e(r['engine'])} · Gold: {_e(r['gold_review_status'])} · Expected: {_e(r['expected_review_status'])}</div>
<div class='card'><h2>Layers</h2><div class='kv'>{''.join(f"<div><b>{_e(v)}</b><span>{_e(k.replace('_',' '))}</span></div>" for k,v in r['layers'].items())}</div>
<p><b>Failure classes:</b> {_e(', '.join(r['failure_classes']) or 'none')}<br><b>Could the engine represent the answer?</b> {_e(r['could_engine_represent'])} {_e(' / '.join(r['representation_notes']))}<br><b>Confirmed causes:</b> {_e(', '.join(r['confirmed_causes']) or 'none')}<br><b>Other causes:</b> {_e(', '.join(f"{c['id']} ({c['status']})" for c in r['other_causes']) or 'none')}</p>
{f"<p class='sub'>Input integrity: {_e(r['input_integrity'])}</p>" if r.get('input_integrity') else ''}</div>
<div class='card'><h2>Practical correctness</h2><div class='kv'>
<div><b>{r['metrics']['correctness']['practical']}</b><span>Practically correct (structure)</span></div>
<div><b>{r['metrics']['correctness']['practical_fabrication_accuracy_pct']}%</b><span>Practical fabrication accuracy (rows)</span></div>
<div><b>{r['metrics']['correctness']['exact_fabrication_accuracy_pct']}%</b><span>Exact fabrication accuracy (rows)</span></div>
<div><b>{fab.get('practical_touch_rate_pct','—')}%</b><span>Practical touch</span></div>
<div><b>{fab.get('usable_with_minor_touch_pct','—')}%</b><span>Usable after minor edits</span></div>
<div><b>{r['metrics']['correctness']['missing_reinforcement']}</b><span>Missing reinforcement objects</span></div>
<div><b>{r['metrics']['correctness']['row_corrections']}</b><span>Ordinary row corrections</span></div></div>
{_correct_table(r)}</div>
<div class='card'><h2>Exact / scorable metrics</h2><div class='kv'>
<div><b>{_e(r['metrics']['evidence_extraction'])}</b><span>Evidence extraction</span></div>
<div><b>{_e(r['metrics']['evidence_association'])}</b><span>Evidence association</span></div>
<div><b>{fab['scorable_fields']}</b><span>Scorable fields matched</span></div>
<div><b>{fab['fabrication_critical_fields']}</b><span>Fabrication-critical fields</span></div>
<div><b>{fab['observed_only_differences']}</b><span>Observed-only differences (not scored)</span></div>
<div><b>{fab['estimator_touch_rate_pct']}%</b><span>Estimator touch rate</span></div>
<div><b>{fab['accepted_without_correction_pct']}%</b><span>Accepted without correction</span></div>
<div><b>{_e(tr['verdict'])}</b><span>Trust / review</span></div></div></div>
<div class='grid'><div class='card'><h2>Plan / drawing (input)</h2>{f"<img class='plan' src='{img}'>" if img else 'render unavailable'}
<div class='sub'>{_e(r['source_pdf'])}</div></div>
<div class='card'><h2>Engine input (from gold evidence)</h2><pre class='mono'>{_e(__import__('json').dumps(r['engine_input'].get('components') or r['engine_input']['inputs'], indent=1))}</pre>
<div class='sub'>Left to engine default: {_e(', '.join(r['engine_input'].get('left_to_engine_default', [])))}</div></div></div>
<div class='grid'><div class='card'><h2>Expected barlist (estimator)</h2>{_table(r['expected_rows'])}</div>
<div class='card'><h2>Vista barlist</h2>{_table(r['vista_rows'])}</div></div>
<div class='card'><h2>Differences</h2>{_diff_table(r)}</div>
<div class='card'><h2>Gold checks</h2><ul class='checks'>{checks}</ul></div>
</main>"""
        (d / "index.html").write_text(page)
        cr = r["metrics"]["correctness"]
        idx.append(f"<tr><td><a href='{r['example_id']}/index.html'>{_e(r['example_id'])}</a></td>"
                   f"<td><span class='pill {cr['practical']}'>{cr['practical']}</span></td>"
                   f"<td class='mono'>{cr['rows_practically_correct']}/{cr['rows']}</td>"
                   f"<td class='mono'>{cr['rows_exactly_correct']}/{cr['rows']}</td>"
                   f"<td class='mono'>{fab.get('practical_touch_rate_pct','—')}%</td>"
                   f"<td class='mono'>{fab.get('usable_with_minor_touch_pct','—')}%</td>"
                   f"<td>{_e(tr['verdict'])}</td><td class='mono'>{cr['missing_reinforcement']} / {cr['row_corrections']}</td>"
                   f"<td><span class='pill {r['status']}'>{r['status']}</span></td></tr>")
    c = meta["cost"]
    (out / "index.html").write_text(f"""<!doctype html><meta charset=utf-8><title>Vista benchmark</title><style>{CSS}</style><main>
<h1>Vista benchmark · {_e(meta['mode'])}</h1>{f"<div class='card'><h2>{_e(meta['label'])}</h2></div>" if meta.get('label') else ''}{'' if meta.get('automation_metric', True) else "<div class='card'><h2>REPRESENTATION CEILING — not automation</h2><div class='sub'>Known fabrication forms / estimator values were supplied as inputs. This answers 'CAN CNStruct represent the estimator answer', not 'can it infer it'. Do not count these numbers as automation progress.</div></div>"}<div class='sub'>{_e(meta['timestamp_utc'])} · VistaProgram {_e(meta['vistaprogram_git'].get('sha','')[:8])} · CNStruct {_e(meta['cnstruct_git'].get('sha','')[:8])} · benchmark v{_e(meta['benchmark_version'])}</div>
<div class='card'><h2>Cost</h2><div class='kv'><div><b>{c['separate_paid_model_calls']}</b><span>Separate paid model calls</span></div>
<div><b>${c['api_cost_usd']:.2f}</b><span>API cost</span></div><div><b>{'yes' if c['subscription_assisted_preparation'] else 'no'}</b><span>Subscription-assisted prep</span></div></div></div>
{_progress_card(meta.get('progress'))}
<div class='card'><h2>Examples</h2><table class='barlist'><thead><tr><th>Example</th><th>Practically correct</th><th>Rows practical</th><th>Rows exact</th><th>Practical touch</th><th>Usable after minor edits</th><th>Trust</th><th>Missing objects / row fixes</th><th>Exact status</th></tr></thead><tbody>{''.join(idx)}</tbody></table></div></main>""")


def _progress_card(p):
    if not p:
        return ""
    return ("<div class='card'><h2>Progress (practical first)</h2><div class='kv'>"
            f"<div><b>{p['structures_practically_correct']}</b><span>Structures practically correct</span></div>"
            f"<div><b>{p['rows_practically_correct']}</b><span>Fabrication rows practically correct</span></div>"
            f"<div><b>{p['rows_exactly_correct']}</b><span>Fabrication rows exactly correct</span></div>"
            f"<div><b>{p['missing_reinforcement_objects']}</b><span>Missing reinforcement objects</span></div>"
            f"<div><b>{p['rows_requiring_ordinary_correction']}</b><span>Rows needing ordinary correction</span></div>"
            f"<div><b>{p['unsupported_reinforcement_rows']}</b><span>Unsupported / extra rows</span></div></div></div>")
