"""Regenerates benchmark/ALL_TESTS_AND_ANSWERS.html from every run in gauntlet_runs/.

Two levels: an executive snapshot a non-engineer can read, then a drill-down per mode
and per case. Benchmark types are NEVER blended: each mode has its own panel, colour
band and caveat line. A percentage is shown only where the gold supports it.
History is rebuilt from the append-only run store every time, so nothing is lost.
"""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import MODE_LABEL
from .common import BENCH, DASHBOARD, GAUNTLET_DIR, RUNS, manifest_path, now_utc, read_json
from .compare import delta, history, load_run, summarize

E = lambda x: html.escape("" if x is None else str(x))

MODE_ORDER = ["SUBSCRIPTION_ASSISTED", "VISTA_E2E", "EXPERIMENTAL_VISTA", "LA4525_DETAILER", "DOWNSTREAM_FIDELITY", "VISTA_TEMPLATE_CEILING", "ENGINE_CEILING"]
E2E_PREF = ["SUBSCRIPTION_ASSISTED", "VISTA_E2E", "EXPERIMENTAL_VISTA"]
MODE_SHORT = {"SUBSCRIPTION_ASSISTED": "Vista E2E — subscription-assisted", "ENGINE_CEILING": "Legacy Engine Ceiling",
              "VISTA_TEMPLATE_CEILING": "Vista Template Ceiling", "DOWNSTREAM_FIDELITY": "Downstream Fidelity", "VISTA_E2E": "Vista E2E (deployed)",
              "EXPERIMENTAL_VISTA": "Best-Model Experimental Vista", "LA4525_DETAILER": "LA4525 Full-Plan Detailer Test"}
MODE_QUESTION = {
    "SUBSCRIPTION_ASSISTED": "Given only the drawing, can the real Vista pipeline produce the right barlist when a Claude subscription session answers Vista's own model requests? ($0, replayable from saved answers, not API-reproducible.)",
    "ENGINE_CEILING": "If a person hands the OLD CNStruct engine (RebarGenerator) the correct drawing facts, does it produce the right bars? Does NOT read drawings, and is NOT the template code Vista production calls.",
    "VISTA_TEMPLATE_CEILING": "If a person hands the vistadetail template that Vista production actually routes to the correct drawing facts, can it express the right bars? Only applies to structures Vista routes to a template.",
    "DOWNSTREAM_FIDELITY": "When the engine's answer is right, does Vista keep it right all the way to the final barlist?",
    "VISTA_E2E": "Given only the drawing, can Vista as deployed produce the right barlist?",
    "EXPERIMENTAL_VISTA": "Same as Vista E2E, but with the strongest available model through a benchmark-only client. Shows the ceiling, not what ships.",
    "LA4525_DETAILER": "Blind full-plan job: can Vista do a detailer's work from contract plans alone?",
}
FP_INFO = {
    "FINISHED_LENGTH_REINTERPRETATION": ("Finished length re-inflated", "high",
        "The engine's correct finished length is written into the B leg, then the calculator adds the legs again, so the cut length grows (e.g. 11'-0\" becomes 14'-6\")."),
    "SHAPE_FLATTENING": ("Bent shape flattened to straight", "high",
        "The adapter only knows straight/L/U, so other engine shapes (C, Type 13, Rect, standee...) arrive downstream as straight bars."),
    "SUPPORT_STEEL_LOSS": ("Support steel / standee dropped", "high",
        "A correct engine standee or support row never reaches the final barlist."),
    "ROW_DROP": ("Correct row dropped", "high", "A correct engine row is pruned downstream (dedup / marked-family rule)."),
    "LEG_LOSS_AT_ADAPTER": ("Bend legs lost or misplaced", "high",
        "Leg dimensions the engine computed are missing or wrong in the callout the adapter builds."),
    "RECT_CORRUPTION": ("Closed tie (Rect) corrupted", "high", "A closed rectangular tie loses its shape and/or length."),
    "TYPE13_CORRUPTION": ("Type 13 C-bar corrupted", "high", "The Type 13 C-bar loses its K/O/R legs and bend type."),
    "BARRECORD_SCHEMA_CANNOT_HOLD_LEGS_D_E_F": ("Final record cannot hold legs D/E/F", "medium",
        "BarRecord only has DimA/B/C/G, so standee and multi-bend legs cannot be represented at the very end."),
    "LENGTH_CHANGED": ("Length changed downstream", "medium", "Final cut length differs from the engine's length."),
    "QTY_CHANGED": ("Quantity changed downstream", "high", ""), "SIZE_CHANGED": ("Size changed downstream", "high", ""),
    "MARK_CHANGED": ("Mark changed downstream", "low", ""),
}
RC_INFO = {
    "FAMILY_MISSING": "Vision never found this reinforcement family", "VISION_MISREAD": "Vision misread a drawing fact",
    "MARK_RECOVERY": "Mark not recovered", "FACE_MAT_DIRECTION": "Face / mat / direction wrong",
    "QTY_RULE": "Quantity rule", "CUT_LENGTH": "Cut length", "BEND_DIMENSIONS": "Bend dimensions / legs",
    "SHAPE_WRONG": "Shape wrong", "SPACING_RULE": "Spacing", "DEDUP_MERGE": "Dropped or merged downstream",
    "ADAPTER_INFORMATION_LOSS": "Adapter information loss", "CALCULATOR_REINTERPRETATION": "Calculator reinterpretation",
    "BARRECORD_SCHEMA_LOSS": "Final-record schema loss", "SUPPORT_STEEL": "Support steel / standee lost",
    "UNATTRIBUTED": "Not attributable (no trace)", "OTHER": "Other",
    "CONTEXT_PROPAGATION": "Drawing fact read, then lost between stages", "DIMENSION_FORMAT_CONTRACT": "Dimension format contract mismatch",
    "FALSE_LEGEND_TRIGGER": "False lettered-legend trigger", "REGION_OR_STRUCTURE_WRONG": "Region / structure wrong",
    "STRUCTURE_MERGE": "Structure fragments not merged", "HOOK_LOGIC": "Hook / leg logic", "GOLD_REVIEW_REQUIRED": "Gold needs review",
}

CSS = """
:root{--bg:#f5f6f8;--card:#fff;--ink:#17202a;--mut:#5d6b78;--line:#dfe3e8;--pass:#127a3d;--passbg:#e6f4ea;--part:#9a6200;--partbg:#fff4dc;
--fail:#b3261e;--failbg:#fdeceb;--rev:#5b4bb7;--revbg:#eeebfb;--na:#6b7682;--nabg:#eef0f2;--e2e:#0b5cad;--exp:#7a3fb0;--df:#0e7a6d;--ec:#8a5a00;--la:#a3313b;}
@media (prefers-color-scheme: dark){:root{--bg:#12161b;--card:#1b2128;--ink:#e6e9ec;--mut:#9aa6b2;--line:#2d353e;--passbg:#163b24;--partbg:#3b2f12;--failbg:#45201d;--revbg:#2a2547;--nabg:#262d35;--pass:#6fd08f;--part:#f0b44c;--fail:#ff8a80;--rev:#b4a8ff;--na:#a7b1bb}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
.wrap{max-width:1240px;margin:0 auto;padding:24px 16px 80px;overflow-wrap:break-word}h1{font-size:24px;margin:0 0 2px}h2{font-size:18px;margin:34px 0 10px;padding-top:6px;border-top:1px solid var(--line)}
h3{font-size:15px;margin:18px 0 8px}.sub{color:var(--mut)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}.k{font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.03em}
.v{font-size:20px;font-weight:650;margin-top:2px}.v small{font-size:13px;font-weight:500;color:var(--mut)}
.band{border-left:5px solid var(--c);}.c-E2E{--c:var(--e2e)}.c-EXP{--c:var(--exp)}.c-DF{--c:var(--df)}.c-EC{--c:var(--ec)}.c-LA{--c:var(--la)}
table{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden;margin:6px 0 12px}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;font-size:13px}th{background:var(--nabg);font-weight:600}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:650;white-space:nowrap}
.PASS,.MATCH,.OK{background:var(--passbg);color:var(--pass)}.PARTIAL{background:var(--partbg);color:var(--part)}.FAIL,.WRONG,.ERROR{background:var(--failbg);color:var(--fail)}
.GOLD_REVIEW{background:var(--revbg);color:var(--rev)}.NOT_SCORED,.BLOCKED,.SKIPPED_ENV,.NOT_COMPARABLE,.NA,.PENDING_ANSWERS{background:var(--nabg);color:var(--na)}
.up{color:var(--pass);font-weight:650}.down{color:var(--fail);font-weight:650}.flat{color:var(--mut)}
details{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:6px 0}summary{cursor:pointer;padding:8px 12px;font-weight:600}
details>div{padding:4px 12px 12px}.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}.warn{background:var(--partbg);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.flow{display:flex;flex-wrap:wrap;gap:6px;align-items:center}.flow span{background:var(--nabg);border-radius:6px;padding:4px 8px;font-size:12px}.flow b{color:var(--mut)}
@media (max-width:820px){table{display:block;max-width:100%;overflow-x:auto}}
.nav a{margin-right:12px;color:var(--e2e);text-decoration:none;font-size:13px}.muted{color:var(--mut)}.sev-high{color:var(--fail);font-weight:650}.sev-medium{color:var(--part);font-weight:650}.sev-low{color:var(--mut)}
"""


def pill(s):
    s = "NA" if s in (None, "") else str(s)
    return f"<span class='pill {E(s.split()[0])}'>{E(s)}</span>"


def frac(d: Optional[Dict[str, int]]):
    if not d or not d.get("n"):
        return "<span class='muted'>n/a</span>"
    return f"{d['ok']}/{d['n']} <small>({100 * d['ok'] / d['n']:.0f}%)</small>"


def arrow(b, a, unit="%"):
    if b is None or a is None:
        return "<span class='flat'>—</span>"
    dd = a - b
    cls = "up" if dd > 0 else ("down" if dd < 0 else "flat")
    return f"{b:.0f}{unit} → {a:.0f}{unit} <span class='{cls}'>({dd:+.0f})</span>"


def _runs() -> List[Dict[str, Any]]:
    out = []
    for h in history():
        if (RUNS / h["run_id"] / "run.json").exists():
            r = load_run(h["run_id"])
            r["summary_calc"] = summarize(r)
            r["history"] = h
            out.append(r)
    return out


def _latest(runs, mode, config=None):
    for r in reversed(runs):
        if mode in r.get("results", {}) and (config is None or (r.get("history") or {}).get("config") == config):
            return r
    return None


def _previous(runs, cur, mode):
    prev = None
    for r in runs:
        if r is cur:
            return prev
        if mode in r.get("results", {}):
            prev = r
    return prev


def _phase_of():
    m = read_json(manifest_path(), {})
    return {c["case_id"]: c.get("phase") for c in m.get("cases", [])}


def _e2e_phase_card(runs, phase):
    ph = _phase_of()
    for mode in ("SUBSCRIPTION_ASSISTED", "VISTA_E2E"):   # paid experimental runs never feed the headline cards
        cur = _latest(runs, mode)
        if not cur:
            continue
        cs = [r for cid, r in cur["results"][mode].items() if ph.get(cid) == phase]
        if not cs:
            continue
        st = {}
        for c in cs:
            st[c.get("status")] = st.get(c.get("status"), 0) + 1
        ok = sum(((c.get("dims") or {}).get("family") or {}).get("ok", 0) for c in cs)
        n = sum(((c.get("dims") or {}).get("family") or {}).get("n", 0) for c in cs)
        stat = " ".join(f"{pill(k)}×{v}" for k, v in st.items())
        return (f"families {frac({'ok': ok, 'n': n})}<br><small>{len(cs)} case(s) · {stat}<br>{E(MODE_SHORT[mode])} · "
                f"commit {E(cur['history'].get('commit'))}</small>")
    try:
        from .subscription import QUEUE_ROOT, lane_status
        lanes = [p.name for p in QUEUE_ROOT.iterdir() if p.is_dir()] if QUEUE_ROOT.exists() else []
        waiting = sum(lane_status(l)["pending"] for l in lanes)
    except Exception:
        waiting = 0
    q = f"<br><small>{waiting} model request(s) waiting in the answer queue</small>" if waiting else ""
    return "<span class='muted'>not scored yet</span><br><small>subscription-assisted workflow ready ($0)</small>" + q



def _vtc_results(runs):
    cur = _latest(runs, "VISTA_TEMPLATE_CEILING")
    res = (cur or {}).get("results", {}).get("VISTA_TEMPLATE_CEILING", {})
    # the standalone fixture run (all curated fixtures, same commit) supersedes an older recorded run
    fx = read_json(RUNS / "_template_ceiling" / "vtc_4353be6_with_hard_fixtures.json")
    if fx and fx.get("cases") and (not cur or str(fx.get("at", "")) > str(cur.get("finished_utc", ""))):
        return fx["cases"], {"run_id": "_template_ceiling/vtc_4353be6_with_hard_fixtures.json", "finished_utc": fx.get("at")}
    return res, cur


def _vtc_card(runs):
    res, cur = _vtc_results(runs)
    if not res:
        return "<span class='muted'>not run yet</span>"
    t = [r for r in res.values() if r.get("applies") == "TEMPLATE"]
    nc = [r for r in res.values() if r.get("applies") == "NOT_CURATED"]
    na = [r for r in res.values() if r.get("applies") == "NO_TEMPLATE"]
    ok = sum((r.get("dims") or {}).get("family", {}).get("ok", 0) for r in t)
    n = sum((r.get("dims") or {}).get("family", {}).get("n", 0) for r in t)
    nx = sum(len(r.get("not_expressible") or []) for r in t)
    return (f"families {frac({'ok': ok, 'n': n})}<br><small>{len(t)} scored template case(s) · {nx} drawing fact(s) the template cannot express<br>"
            f"{len(nc)} template-routed case(s) awaiting curated facts · {len(na)} case(s) use no template</small>")


def _latest_e2e(runs, phase):
    ph = _phase_of()
    for mode in ("SUBSCRIPTION_ASSISTED", "VISTA_E2E"):
        cur = _latest(runs, mode)
        if cur:
            cs = {cid: r for cid, r in cur["results"][mode].items() if ph.get(cid) == phase}
            if cs:
                return cs, cur
    return {}, None


def _uncertainty_totals(cases):
    t = {"explicit_unresolved_upstream": 0, "unresolved_preserved": 0, "unresolved_overwritten_distinct": 0,
         "unresolved_overwritten_rows": 0, "overwritten_matching_gold": 0, "events": [], "absent_filled": []}
    for cid, r in cases.items():
        u = r.get("uncertainty") or {}
        for k in list(t):
            if isinstance(t[k], int):
                t[k] += int(u.get(k) or 0)
        t["events"] += u.get("events") or []
        t["absent_filled"] += u.get("absent_filled") or []
    return t


LOSS_COL = {"MODEL/REASONING": "UNDERSTANDING", "UNDERSTANDING": "UNDERSTANDING",
            "ORCHESTRATION": "ENGINEERING", "ENGINEERING": "ENGINEERING",
            "DOWNSTREAM PRESERVATION": "PRESERVATION", "PRESERVATION": "PRESERVATION"}


def story_view(runs) -> str:
    rv = _phase_review(runs, "EASY")
    cases, cur = _latest_e2e(runs, "EASY")
    if not rv or not cases:
        return ""
    hd, orc = rv["headline"], rv["orchestration"]
    ut = _uncertainty_totals(cases)
    items = [("Structures found", f"{hd['structures']['found_in_barlist']}/{hd['structures']['expected']}"),
             ("Model misreads", hd["model_misreads"]), ("Invented structures", hd["structures"]["invented"]),
             ("Invented families", hd["hallucinated_families"]),
             ("Families correct end-to-end", f"{hd['families']['correct']}/{hd['families']['expected_primary']}"),
             ("Correctly unresolved by model", hd["correctly_unresolved"]),
             ("Unresolved later overwritten by Vista", hd["unresolved_overwritten_downstream"]),
             ("Model requests", orc["total_requests"]), ("Requests useful to final takeoff", orc["useful"]["count"]),
             ("Requests unnecessary for final takeoff", orc["unnecessary_for_barlist"]["count"])]
    h = ("<h2 id='story'>Current Easy baseline</h2><p class='sub'>Vista commit " + E(rv["vista_commit"]) + " · 4 Easy drawings · model requests answered by a "
         "Claude subscription session (configured " + E(rv["configured_model"]) + ", served model " + E(rv["served_model"]) + ") · $0 API</p>")
    h += "<div class='grid'>" + "".join(f"<div class='card'><div class='k'>{E(k)}</div><div class='v'>{E(v)}</div></div>" for k, v in items) + "</div>"
    # where accuracy is lost (families that failed, by failure class of the earliest failure)
    cols = {"UNDERSTANDING": [], "ENGINEERING": [], "PRESERVATION": []}
    for cid, r in cases.items():
        for f in r.get("families", []):
            if f.get("primary") and f.get("correct") is False:
                cols[LOSS_COL.get(f.get("failure_class") or "", "ENGINEERING")].append(f"{cid.split('_')[0]} {f['family_id']}")
    ex = {"UNDERSTANDING": [],
          "ENGINEERING": [("G01", "Model: #4 @18 read correctly", "Vista slab template: replaced with #4 @12")],
          "PRESERVATION": [("G03", "Model: edge shape left unknown", "Vista: invented U-bars (top) and straight bars (bottom)"),
                           ("G08", "Model: tie shape left unresolved (square or Sonotube)", "Vista: converted to straight bars")]}
    sub = {"UNDERSTANDING": "drawing read wrong / family missed", "ENGINEERING": "templates, routing, rules", "PRESERVATION": "correct or unresolved information replaced downstream"}
    mx = max(1, max(len(v) for v in cols.values()))
    cells = ""
    for k in ("UNDERSTANDING", "ENGINEERING", "PRESERVATION"):
        n = len(cols[k])
        bar = f"<div style='height:10px;border-radius:5px;background:var(--fail);width:{max(4, int(100 * n / mx)) if n else 0}%;margin:6px 0'></div>" if n else "<div style='height:10px;margin:6px 0'></div>"
        exs = "".join(f"<div class='card' style='margin-top:6px;padding:8px 10px'><b>{E(c)}</b><br><small>{E(a)}</small><br><small class='down'>{E(b)}</small></div>" for c, a, b in ex[k])
        cells += (f"<div class='card'><div class='k'>{k}</div><div class='muted' style='font-size:12px'>{E(sub[k])}</div>"
                  f"<div class='v'>{n} <small>failed families</small></div>{bar}<small class='muted'>{E(', '.join(cols[k]) or 'none')}</small>"
                  + (f"<br><small>+ {ut['unresolved_overwritten_distinct']} unresolved properties overwritten (auto-detected)</small>" if k == "PRESERVATION" else "")
                  + f"{exs}</div>")
    h += "<h3>Where accuracy is lost</h3><div class='grid' style='grid-template-columns:repeat(auto-fit,minmax(260px,1fr))'>" + cells + "</div>"
    h += ("<div class='card band c-E2E' style='margin-top:12px'><div class='k'>What this means</div><p style='margin:6px 0'>On the four Easy drawings, the "
          "vision/reasoning model found every structure, read every printed bar size and count correctly, and did not invent any reinforcement family. "
          "Most remaining errors were introduced after interpretation, when Vista's templates or calculator replaced drawing-derived information, "
          "or values the model had correctly left unresolved, with defaults. That gives a clear engineering target: carry the model's understanding, "
          "including what it could not resolve, through the fabrication logic unchanged.</p><p class='muted' style='margin:0'>Four simple drawings are a small sample: "
          "this is a direction, not a verdict. The HARD set (headwalls, cages, encasement, multi-mat pads) and the LA4525 blind full-plan test have not been run yet.</p></div>")
    return h


def ceiling_view(runs) -> str:
    res, cur = _vtc_results(runs)
    ec = _latest(runs, "ENGINE_CEILING")
    ecr = (ec or {}).get("results", {}).get("ENGINE_CEILING", {})
    e2e = {}
    for phase in ("EASY", "HARD"):
        cs, _ = _latest_e2e(runs, phase)
        e2e.update(cs)
    m = read_json(manifest_path(), {})
    h = (f"<h2 id='VISTA_TEMPLATE_CEILING'>Ceilings — which one applies</h2><div class='card band c-EC'><b>Two different ceilings, never combined.</b> "
         f"<b>Vista Template Ceiling:</b> {E(MODE_QUESTION['VISTA_TEMPLATE_CEILING'])}<br><b>Legacy Engine Ceiling:</b> {E(MODE_QUESTION['ENGINE_CEILING'])}</div>")
    if not res:
        return h + "<p class='muted'>Vista Template Ceiling not run yet.</p>"
    rows = []
    for c in m.get("cases", []):
        cid = c["case_id"]
        if cid not in res:
            continue
        r = res[cid]
        lec = ecr.get(cid)
        app = {"TEMPLATE": "Vista Template Ceiling", "NOT_CURATED": "Vista Template Ceiling (facts to curate)", "NO_TEMPLATE": "no template: Vision/calculator path"}.get(r.get("applies"), r.get("applies"))
        lec_s = (f"{pill(lec.get('status'))} {frac((lec.get('dims') or {}).get('family'))}<br><small class='muted'>reference only — not Vista's path</small>" if lec else "<span class='muted'>—</span>")
        vtc_s = (f"{pill(r.get('status'))} {frac((r.get('dims') or {}).get('family'))}" if r.get("applies") == "TEMPLATE" else f"{pill(r.get('status'))}")
        nx = r.get("not_expressible") or []
        rows.append(f"<tr><td class='mono'>{E(cid)}</td><td>{E(c.get('phase'))}</td><td><b>{E(app)}</b><br><small class='muted'>{E((r.get('route') or {}).get('plan_code') or '')}</small></td>"
                    f"<td>{vtc_s}{'<br><small class=down>cannot express: ' + E(', '.join(x['fact'] for x in nx)) + '</small>' if nx else ''}</td><td>{lec_s}</td>"
                    f"<td><small>{E(r.get('why') or '')}</small></td></tr>")
    h += ("<table><tr><th>Case</th><th>Phase</th><th>Which ceiling applies</th><th>Vista Template Ceiling</th><th>Legacy Engine Ceiling</th><th>Why</th></tr>"
          + "".join(rows) + "</table>")
    # chain for template-routed cases
    for cid, r in res.items():
        if r.get("applies") != "TEMPLATE":
            continue
        d, ro = r.get("direct") or {}, r.get("routed") or {}
        er = e2e.get(cid) or {}
        und = None
        if er.get("families"):
            fam = [f for f in er["families"] if f.get("primary")]
            und = all(f.get("found") and f.get("earliest_wrong_stage") not in ("BAR TAKEOFF", "VISION") for f in fam)
        fin = er.get("dims", {}).get("family")
        steps = [("Drawing understanding (E2E model)", "PASS" if und else ("FAIL" if und is False else "NA"),
                  "model read the drawing facts correctly" if und else ("model misread" if und is False else "no E2E run yet")),
                 ("Vista Template Ceiling (correct facts → template)", d.get("status") or "NA",
                  f"{d.get('template')} inputs: {', '.join(d.get('template_inputs') or [])}" + (f" · cannot express {', '.join(x['fact'] + ' (drawing ' + x['drawing_value'] + ')' for x in d.get('not_expressible') or [])}" if d.get("not_expressible") else "")),
                 ("Perfect understanding → Vista's real routing → final", ((ro.get("final") or {}).get("status")) or "NA",
                  "extra params call(s): " + ", ".join(ro.get("param_extraction_calls") or []) + "; template received " + ", ".join(f"{k}={v}" for k, v in (((ro.get("template_output") or {}).get("inputs")) or {}).items())),
                 ("Final Vista (E2E)", er.get("status") or "NA", f"families {fin['ok']}/{fin['n']}" if fin else "")]
        flow = "".join(f"<div class='card' style='flex:1;min-width:200px'><div class='k'>{E(a)}</div><div class='v'>{pill(b)}</div><small>{E(c)}</small></div>"
                       + ("<div style='align-self:center;color:var(--mut)'>→</div>" if i < len(steps) - 1 else "") for i, (a, b, c) in enumerate(steps))
        rows_e = "".join(f"<tr><td>{E(x.get('size'))}</td><td>{E(x.get('qty'))}</td><td>{E(x.get('spacing'))}</td><td>{E(x.get('length'))}</td></tr>" for x in d.get("engine_rows") or [])
        h += (f"<h3>{E(cid)} — Drawing understanding → Vista Template Ceiling → Final Vista</h3><div style='display:flex;gap:8px;flex-wrap:wrap'>{flow}</div>"
              f"<details><summary>Template rows with correct inputs</summary><div><table><tr><th>Size</th><th>Qty</th><th>Spacing</th><th>Length</th></tr>{rows_e}</table>"
              f"<p class='muted'>Expected: " + E("; ".join(f"{f['expected'].get('qty')} {f['expected'].get('size')} @{f['expected'].get('spacing')} x {f['expected'].get('length')}" for f in d.get("families") or [])) + "</p></div></details>")
    return h


def _fmtv(v):
    if isinstance(v, dict):
        return ", ".join(f"{k} {x}" for k, x in v.items())
    return {"u": "U-bar", "str": "straight", "l": "L-bar", "closed": "closed tie"}.get(v, v) if isinstance(v, str) else v


def uncertainty_view(runs) -> str:
    cases, cur = _latest_e2e(runs, "EASY")
    if not cases:
        return ""
    rv = _phase_review(runs, "EASY") or {}
    hd = rv.get("headline") or {}
    ut = _uncertainty_totals(cases)
    cards = [("Correctly unresolved upstream (reviewed)", f"{hd.get('correctly_unresolved', '—')}<br><small>{ut['explicit_unresolved_upstream']} row-level properties auto-detected as explicitly unresolved</small>"),
             ("Unresolved preserved", f"{(hd.get('correctly_unresolved') or 0) - (hd.get('unresolved_overwritten_downstream') or 0) if hd else '—'} <small>(reviewed)</small><br><small>{ut['unresolved_preserved']} row-level properties auto-detected — the barlist has no way to say 'unresolved'</small>"),
             ("Unresolved overwritten", f"{hd.get('unresolved_overwritten_downstream', '—')} <small>(reviewed)</small><br><small>{ut['unresolved_overwritten_distinct']} properties / {ut['unresolved_overwritten_rows']} rows auto-detected · {ut['overwritten_matching_gold']} of the rows happen to match gold (still unsupported)</small>")]
    h = ("<h2 id='uncertainty'>Uncertainty preservation (automatic)</h2><p class='sub'>UNRESOLVED_OVERWRITTEN: the model explicitly left a property unresolved "
         "and a later stage replaced it with a concrete value. Counted even when the guess matches gold. Reviewed counts include structure-level items "
         "(pad count, edge condition, cover) that the row-level detector cannot see; auto counts split shape and hook legs into separate properties.</p>")
    h += "<div class='grid'>" + "".join(f"<div class='card'><div class='k'>{E(k)}</div><div class='v'>{v}</div></div>" for k, v in cards) + "</div>"
    rows = "".join(f"<tr><td class='mono'>{E(e['case'])}</td><td>{E(e.get('family') or '')}</td><td>{E(e['row_location'])}</td><td>{E(e['property'])}</td>"
                   f"<td><small>{E(e['upstream_unresolved'])}</small></td><td class='mono'>{E(_fmtv(e['downstream_value']))}</td><td>{E(e['introduced_at'])}</td>"
                   f"<td>{'no' if not e['supported_by_drawing_evidence'] else 'yes'}</td><td>{E({True: 'yes', False: 'no', None: 'n/a'}[e['matches_gold']])}</td></tr>" for e in ut["events"])
    h += ("<table><tr><th>Case</th><th>Family</th><th>Row</th><th>Property</th><th>Upstream (model)</th><th>Downstream value</th><th>Introduced at</th>"
          "<th>Drawing support</th><th>Matches gold</th></tr>" + rows + "</table>")
    if ut["absent_filled"]:
        h += "<p class='sub'>Also filled where the model gave no value (not explicitly unresolved): " + E("; ".join(f"{a['case']} {a['row_location']} {a['property']}={a['downstream_value']}" for a in ut["absent_filled"])) + "</p>"
    return h


def methodology_view(runs) -> str:
    ml = read_json(GAUNTLET_DIR / "METHODOLOGY.json", {})
    rows = "".join(f"<tr><td class='mono'>{E(v['version'])}</td><td>{E(v['date'])}</td><td><small>{E(v['what'])}</small></td><td><small>{'<br>'.join(E(x) for x in v.get('runs', []))}</small></td><td>{E(v.get('easy_result'))}</td></tr>" for v in ml.get("versions", []))
    sup = []
    sd = RUNS / "_superseded_runs"
    if sd.exists():
        for d in sorted(sd.iterdir()):
            if d.is_dir():
                t = (d / "SUPERSEDED.txt").read_text()[:1200] if (d / "SUPERSEDED.txt").exists() else "superseded (harness defect)"
                sup.append(f"<tr><td class='mono'>{E(d.name)}</td><td><small>{E(t)}</small></td></tr>")
    return ("<h2 id='methodology'>Scoring methodology changes</h2><p class='sub'>" + E(ml.get("note")) + " The BEFORE → AFTER table labels each delta "
            "<span class='pill PASS'>VISTA_CHANGED</span> or <span class='pill PARTIAL'>METHODOLOGY_CHANGED</span>.</p>"
            "<table><tr><th>Version</th><th>Date</th><th>What changed</th><th>Runs</th><th>Easy result</th></tr>" + rows + "</table>"
            + ("<h3>Preserved superseded runs</h3><table><tr><th>Run</th><th>Why superseded</th></tr>" + "".join(sup) + "</table>" if sup else ""))


def _review_line(runs, phase):
    rv = _phase_review(runs, phase)
    if not rv:
        return ""
    hd, orc = rv["headline"], rv["orchestration"]
    return (f"<br><small>model: configured {E(rv['configured_model'])}, served {E(rv['served_model'])}<br>"
            f"structures {hd['structures']['found_in_barlist']}/{hd['structures']['expected']} · invented families {hd['hallucinated_families']} · "
            f"correctly unresolved {hd['correctly_unresolved']} ({hd['unresolved_overwritten_downstream']} overwritten downstream)<br>"
            f"unnecessary requests {orc['unnecessary_for_barlist']['count']}/{orc['total_requests']} · <a href='#review-{phase}'>review</a></small>")


def _phase_review(runs, phase):
    """Reviewer adjudication stored with a run (gauntlet_runs/<run>/review/<phase>_review.json)."""
    for r in reversed(runs):
        rv = read_json(RUNS / r["run_id"] / "review" / f"{phase.lower()}_review.json")
        if rv:
            return rv
    return None


def phase_review_view(runs, phase) -> str:
    rv = _phase_review(runs, phase)
    sep = ("<div class='flow' style='margin:6px 0 10px'><b>Benchmark types (never blended):</b>"
           "<a href='#ENGINE_CEILING'><span>ENGINE CEILING</span></a><a href='#DOWNSTREAM_FIDELITY'><span>DOWNSTREAM FIDELITY</span></a>"
           "<a href='#review-EASY'><span>EASY E2E</span></a><span>HARD E2E — not run</span><a href='#LA4525'><span>LA4525 FULL-PLAN DETAILER TEST</span></a></div>")
    if not rv:
        return f"<h2 id='review-{phase}'>{phase} E2E baseline review</h2>{sep}<p class='muted'>No reviewed {phase} baseline yet.</p>"
    hd, orc, pi = rv["headline"], rv["orchestration"], rv["prompt_influence"]
    m = hd["metrics"]
    met = " · ".join(f"{k} {v[0]}/{v[1]}" for k, v in m.items() if isinstance(v, list))
    st = " ".join(f"{pill(k)}×{v}" for k, v in hd["status"].items())
    cards = [
        ("Run", f"<small class='mono'>{E(rv['run_id'])}</small><br><small>commit {E(rv['vista_commit'])} · {E(rv['mode'])} · ${rv.get('api_usd', 0):.2f}</small>"),
        ("Answering model", f"<small>configured <b>{E(rv['configured_model'])}</b><br>served <b>{E(rv['served_model'])}</b> (not exposed by the subscription app)</small>"),
        ("Cases", st),
        ("Structures (barlist)", f"{hd['structures']['found_in_barlist']}/{hd['structures']['expected']}<br><small>missed {hd['structures']['missed']} · invented {hd['structures']['invented']}</small>"),
        ("Families correct", f"{hd['families']['correct']}/{hd['families']['expected_primary']}<br><small>found {hd['families']['found']} · missing {hd['families']['missing']} · invented {hd['families']['invented']} · duplicated {hd['families']['duplicated']}</small>"),
        ("Supported bar metrics", f"<small>{E(met)}<br>mark: n/a (not on drawings)</small>"),
        ("Correctly unresolved", f"{hd['correctly_unresolved']}<br><small>{hd['unresolved_overwritten_downstream']} later overwritten by calculator defaults · {hd['missing_drawing_evidence']} missing drawing evidence · {hd['model_misreads']} model misreads</small>"),
        ("Hallucinations", f"{hd['hallucinated_families']} families<br><small>{hd['invented_attribute_values']} invented attribute values (defaults filled downstream)</small>"),
        ("Orchestration waste", f"{orc['unnecessary_for_barlist']['count']}/{orc['total_requests']} requests<br><small>{orc['extra_calls_format_parser_mismatch']} format-mismatch · {orc['extra_calls_false_heuristic_trigger']} false trigger · {orc['irrelevant']} irrelevant · {orc['context_starved']} context-starved</small>"),
        ("Downstream corruption (E2E)", f"{hd['downstream_corruption_engine_rows']} engine rows<br><small>(only G01 used a template; its rows survived intact — they were wrong before the adapter)</small>"),
    ]
    h = f"<h2 id='review-{phase}'>{phase} E2E baseline — {E(rv['label'])}</h2>{sep}"
    h += "<div class='card band c-E2E'><b>Question:</b> given only the drawing, does the real Vista pipeline produce the right barlist? Model requests answered by a fresh subscription session; scored by " + E(rv.get("scorer")) + ".</div>"
    h += "<div class='grid' style='margin-top:10px'>" + "".join(f"<div class='card'><div class='k'>{k}</div><div class='v'>{v}</div></div>" for k, v in cards) + "</div>"
    rows = []
    for c in rv["cases"]:
        ef = c.get("earliest_failure") or {}
        rows.append(f"<tr><td class='mono'>{E(c['case_id'])}</td><td>{pill(c['status'])}</td><td>{E(c['families'])}</td>"
                    f"<td><small>{'<br>'.join(E(x) for x in c.get('families_found', []))}</small></td>"
                    f"<td><small>{'<br>'.join(E(x) for x in c.get('correctly_unresolved', []))}</small></td>"
                    f"<td><small>{'<br>'.join(E(x) for x in c.get('overwritten_downstream', []) + c.get('invented_values', []))}</small></td>"
                    f"<td><small>{E(ef.get('stage') or '—')}<br><b>{E(ef.get('category') or '')}</b><br>{E(ef.get('class') or '')}</small></td></tr>")
    h += ("<h3>Per case</h3><table><tr><th>Case</th><th>Status</th><th>Families</th><th>What Vista produced</th><th>Correctly unresolved by the model</th>"
          "<th>Overwritten / invented downstream</th><th>Earliest failure</th></tr>" + "".join(rows) + "</table>")
    for c in rv["cases"]:
        if c.get("trace"):
            tr = "".join(f"<tr><td>{E(a)}</td><td>{pill('OK' if b.startswith('OK') else ('NA' if b in ('N/A',) else ('PARTIAL' if b.startswith(('PARTIAL', 'NO EFFECT', 'WRONG')) else 'FAIL')))} <small>{E(b)}</small></td><td><small>{E(t)}</small></td></tr>" for a, b, t in c["trace"])
            h += f"<details><summary>{E(c['case_id'])} — stage trace</summary><div><table><tr><th>Stage</th><th>Result</th><th>Evidence</th></tr>{tr}</table>" + (f"<p class='muted'>{E(c.get('counterfactual'))}</p>" if c.get("counterfactual") else "") + "</div></details>"
    f_rows = "".join(f"<tr><td><b>{E(f['id'])}</b></td><td>{E(f['class'])}</td><td>{E(f.get('case') or ', '.join(f.get('cases', [])))}</td><td><small>{E(f['text'])}</small></td></tr>" for f in orc["findings"])
    h += "<h3>Top root causes</h3><table><tr><th>Finding</th><th>Class</th><th>Case</th><th>What happens</th></tr>" + f_rows + "</table>"
    o_rows = [("Total model requests", orc["total_requests"]), ("Useful", f"{orc['useful']['count']} — {orc['useful']['detail']}"),
              ("Unnecessary for the barlist", f"{orc['unnecessary_for_barlist']['count']} — {orc['unnecessary_for_barlist']['detail']}"),
              ("Duplicate structure fragments", f"{orc['duplicate_structure_fragments']['count']} — {orc['duplicate_structure_fragments']['detail']}"),
              ("Page map improved takeoff?", orc["page_map_improved_takeoff"]),
              ("Round-1 structure discovery reached the takeoff?", orc["round1_structure_discovery_contributed_to_takeoff"]),
              ("Round-1 evidence affected downstream behaviour?", orc["round1_evidence_affected_downstream"])]
    h += "<h3>Orchestration</h3><table>" + "".join(f"<tr><th style='width:30%'>{E(a)}</th><td><small>{E(b)}</small></td></tr>" for a, b in o_rows) + "</table>"
    p_rows = "".join(f"<tr><td class='mono'>{E(cid)}</td><td><small>{E(pi['worked_example_1S3']['per_case'].get(cid))}</small></td><td><small>{E(pi['retrieval_labels']['per_case'].get(cid))}</small></td></tr>"
                     for cid in pi["retrieval_labels"]["per_case"])
    h += ("<h3>Prompt / retrieval influence risk</h3><table><tr><th>Case</th><th>Hard-coded 1/S3 worked example</th><th>Reviewed-similar retrieval labels</th></tr>" + p_rows + "</table>"
          f"<p class='muted'>{E(pi['retrieval_labels']['risk'])} {E(pi['worked_example_1S3']['risk'])}</p>")
    h += ("<h3>BEFORE → AFTER (next change)</h3><table><tr><th>Measure</th><th>BEFORE (this baseline)</th><th>AFTER</th></tr>"
          + "".join(f"<tr><td>{E(a)}</td><td>{E(b)}</td><td class='muted'>pending</td></tr>" for a, b in [
              ("Families correct", f"{hd['families']['correct']}/{hd['families']['expected_primary']}"), ("Structures", f"{hd['structures']['found_in_barlist']}/{hd['structures']['expected']}"),
              ("Unnecessary requests", f"{orc['unnecessary_for_barlist']['count']}/{orc['total_requests']}"), ("Unresolved overwritten downstream", hd["unresolved_overwritten_downstream"]),
              ("Invented attribute values", hd["invented_attribute_values"])]) + "</table>")
    h += "<h3>Benchmark problems found</h3><ul>" + "".join(f"<li><small>{E(x)}</small></li>" for x in rv.get("benchmark_problems_found", [])) + "</ul>"
    return h


def exec_view(runs) -> str:
    last = runs[-1] if runs else None
    fz = (last or {}).get("freeze", {})
    commit = fz.get("vista", {})
    ec, df = _latest(runs, "ENGINE_CEILING"), _latest(runs, "DOWNSTREAM_FIDELITY")
    total_cost, total_secs = 0.0, 0.0
    for r in runs:
        total_secs += float(r.get("seconds") or 0)
        for s in r["summary_calc"].values():
            total_cost += s.get("cost_usd", 0)
        for p in (read_json(RUNS / r["run_id"] / "probe.json") or {}).values():
            if isinstance(p, dict):
                total_cost += ((p.get("summary") or {}).get("total_usd") or 0)
    ecs = (ec or {}).get("summary_calc", {}).get("ENGINE_CEILING", {})
    dfs = (df or {}).get("summary_calc", {}).get("DOWNSTREAM_FIDELITY", {})
    sub = _latest(runs, "SUBSCRIPTION_ASSISTED")
    lane = (((sub or {}).get("freeze", {}).get("model_config", {}) or {}).get("SUBSCRIPTION_ASSISTED") or {}).get("lane")
    config = ("<small>Engine Ceiling, Downstream Fidelity, golden tests: <b>local, $0</b><br>"
              f"E2E: <b>subscription-assisted</b>{(' lane ' + E(lane)) if lane else ''} ($0)<br>Paid API: <b>off</b> (opt-in flag only)</small>")
    # regressions vs previous comparable run, any mode
    regs, fixed = 0, 0
    for mode in MODE_ORDER:
        cur = _latest(runs, mode)
        prev = _previous(runs, cur, mode) if cur else None
        if cur and prev:
            dd = delta(prev, cur)
            regs += len([x for x in dd["regressed"] if x[0] == mode])
            fixed += len([x for x in dd["fixed"] if x[0] == mode])
    # biggest remaining failure categories (latest run of each mode, never blended)
    cats = []
    for mode in ("SUBSCRIPTION_ASSISTED", "VISTA_E2E", "DOWNSTREAM_FIDELITY", "ENGINE_CEILING"):
        cur = _latest(runs, mode)
        if not cur:
            continue
        s = cur["summary_calc"].get(mode, {})
        src = s.get("fingerprints") if mode == "DOWNSTREAM_FIDELITY" else s.get("root_causes")
        for k, v in sorted((src or {}).items(), key=lambda kv: -kv[1])[:3]:
            name = FP_INFO.get(k, (RC_INFO.get(k, k),))[0]
            cats.append(f"{E(name)} <span class='muted'>×{v} · {E(MODE_SHORT[mode])}</span>")
    lp = ((ec or {}).get("legacy_engine_ceiling") or {}).get("progress") or {}
    cards = [
        ("Vista commit tested", f"{E(commit.get('short'))} <small>{E((commit.get('subject') or '')[:48])}</small>"),
        ("Date", f"{E(((last or {}).get('finished_utc') or '')[:16].replace('T', ' '))} UTC <small>{E((last or {}).get('run_id'))}</small>"),
        ("Configuration", config),
        ("Easy benchmark (Phase 1, E2E)", _e2e_phase_card(runs, "EASY") + _review_line(runs, "EASY")),
        ("Hard benchmark (Phase 2, E2E)", _e2e_phase_card(runs, "HARD")),
        ("LA4525 Full-Plan Detailer Test", "<span class='muted'>not run</span><br><small>blind input set incomplete — see LA4525 section</small>"),
        ("Vista Template Ceiling <small>(facts given → Vista's own templates)</small>", _vtc_card(runs)),
        ("Legacy Engine Ceiling <small>(facts given → old CNStruct engine; NOT Vista's path)</small>", f"families {frac(ecs.get('families'))}"
         + (f"<br><small>legacy 9-example suite: {E(lp.get('structures_practically_correct'))} structures, {E(lp.get('rows_practically_correct'))} rows</small>" if lp else "")),
        ("Downstream Fidelity", f"engine rows kept intact {frac({'ok': (dfs.get('rows') or {}).get('preserved', 0), 'n': (dfs.get('rows') or {}).get('truth', 0)})}"
         f"<br><small>{(dfs.get('status') or {}).get('PASS', 0)} template paths clean · {(dfs.get('status') or {}).get('FAIL', 0)} corrupt correct engine rows</small>"),
        ("Change vs previous baseline", f"{fixed} fixed · <span class='{'down' if regs else 'flat'}'>{regs} regression(s)</span>"),
        ("Biggest remaining failure categories", "<small>" + ("<br>".join(cats[:6]) or "none recorded") + "</small>"),
        ("API cost (all runs)", f"${total_cost:.2f}"),
        ("Runtime (all runs)", f"{total_secs / 60:.1f} min"),
    ]
    h = "<div class='grid'>" + "".join(f"<div class='card'><div class='k'>{k}</div><div class='v'>{v}</div></div>" for k, v in cards) + "</div>"
    rows = []
    for mode in MODE_ORDER:
        cur = _latest(runs, mode)
        if not cur:
            continue
        prev = _previous(runs, cur, mode)
        if not prev:
            rows.append(f"<tr><td>{E(MODE_SHORT[mode])}</td><td colspan=5 class='muted'>first baseline ({E(cur['run_id'])}) — no earlier run to compare</td></tr>")
            continue
        full_d = delta(prev, cur)
        d = full_d["modes"].get(mode, {})
        cause = full_d.get("change_cause") or ("NONE" if full_d.get("benchmark_code_same", True) else "METHODOLOGY_CHANGED")
        warn = {"NONE": " <span class='pill NA'>no Vista or methodology change</span>",
                "VISTA_CHANGED": " <span class='pill PASS'>VISTA_CHANGED</span>",
                "METHODOLOGY_CHANGED": " <span class='pill PARTIAL'>METHODOLOGY_CHANGED — score moves are the benchmark, not Vista</span>",
                "VISTA_AND_METHODOLOGY_CHANGED": " <span class='pill PARTIAL'>VISTA + METHODOLOGY changed — not all of this delta is Vista</span>"}.get(cause, "")
        if not full_d.get("gold_same", True) and cause != "NONE":
            warn += " <span class='pill PARTIAL'>gold / case list / gold confidence changed</span>"
        fb, fa = d.get("families_before") or {}, d.get("families_after") or {}
        fam = arrow(100 * fb["ok"] / fb["n"] if fb.get("n") else None, 100 * fa["ok"] / fa["n"] if fa.get("n") else None)
        dims = ", ".join(f"{k} {arrow(v['before'], v['after'])}" for k, v in d.get("dims", {}).items() if k != "family" and v["before"] is not None)
        cor = d.get("corrupted_rows")
        nreg = len([x for x in full_d["regressed"] if x[0] == mode])
        rows.append(f"<tr><td>{E(MODE_SHORT[mode])}</td><td>{E(prev['history'].get('commit'))} → {E(cur['history'].get('commit'))}</td>"
                    f"<td>{fam}</td><td>{dims or '—'}</td><td>{'' if not cor else f'{cor[0]} → {cor[1]}'}</td>"
                    f"<td class='{'down' if nreg else 'flat'}'>{nreg}</td><td class='mono'>{E(cur['run_id'])}{warn}</td></tr>")
    h += ("<h3>BEFORE → AFTER (each benchmark type compared only with itself)</h3><table><tr><th>Benchmark</th><th>Commit</th><th>Families correct</th>"
          "<th>Dimensions</th><th>Downstream corrupted rows</th><th>Regressions</th><th>Run</th></tr>" + "".join(rows) + "</table>")
    return h


def _dims_cells(dims):
    order = ["family", "mark", "size", "qty", "spacing", "mat", "direction", "shape", "legs", "length", "routing"]
    return "".join(f"<td>{frac(dims.get(k)) if dims and k in dims else '<span class=muted>n/a</span>'}</td>" for k in order)


def _fam_table(fams):
    if not fams:
        return "<p class='muted'>No scored families.</p>"
    head = ("<tr><th>Family</th><th>In score?</th><th>Expected</th><th>Vista final</th><th>Vision saw</th><th>Fields</th>"
            "<th>Result</th><th>Earliest wrong stage</th><th>Root cause</th></tr>")
    rows = []
    for f in fams:
        ex = f.get("expected") or {}
        exs = " ".join(f"{k}={E(v)}" for k, v in ex.items() if v not in (None, "", {}, []))
        vs = f.get("vista")
        vss = "<span class='down'>not found</span>" if not vs else " ".join(
            f"{k}={E(vs.get(k))}" for k in ("mark", "size", "qty", "spacing", "mat", "shape", "length", "legs") if vs.get(k) not in (None, "", {}))
        vi = f.get("vision")
        vis = "<span class='muted'>—</span>" if not vi else " ".join(f"{k}={E(vi.get(k))}" for k in ("mark", "size", "qty", "spacing", "mat", "text") if vi.get(k) not in (None, "", {}))
        flds = " ".join(f"<span class='pill {E(v)}'>{E(k)}</span>" for k, v in (f.get("fields") or {}).items()
                        if (f.get("scoring") or {}).get(k) == "SCORABLE" or v == "WRONG")
        res = "excluded" if not f.get("primary") else ("<span class='pill PASS'>correct</span>" if f.get("correct") else "<span class='pill FAIL'>wrong</span>")
        rows.append(f"<tr><td>{E(f.get('family_id'))} {E(f.get('label'))}</td><td>{'yes' if f.get('primary') else E(f.get('row_scoring'))}</td>"
                    f"<td class='mono'>{exs}</td><td class='mono'>{vss}</td><td class='mono'>{vis}</td><td>{flds}</td><td>{res}</td>"
                    f"<td>{E(f.get('earliest_wrong_stage') or '')}<br><small class='muted'>{E(f.get('failure_class') or '')}</small></td>"
                    f"<td>{E(f.get('root_cause') or '')}<br><small class='muted'>{E(f.get('why') or '')}</small></td></tr>")
    return "<table>" + head + "".join(rows) + "</table>"


def _df_table(r):
    rows = []
    for x in r.get("rows", []):
        t = x["truth"]
        legs = " ".join(f"{k}={v:.2f}".rstrip("0").rstrip(".") for k, v in (t.get("legs") or {}).items() if v is not None)
        st = x.get("earliest_wrong_stage")
        rows.append(f"<tr><td>{E(t.get('mark') or '—')}</td><td>{E(t.get('size'))}</td><td>{E(t.get('qty'))}</td><td>{E(t.get('shape'))} {E(t.get('bend_type'))}</td>"
                    f"<td>{E(round(t['length_in'], 2) if t.get('length_in') else '')}</td><td class='mono'>{E(legs)}</td>"
                    f"<td>{pill('OK') if not st else pill('FAIL')}</td><td>{E(st or '')}</td><td class='mono'>{E(json.dumps(x.get('fields_wrong') or {}, ensure_ascii=False))}</td>"
                    f"<td>{E(', '.join(x.get('fingerprints') or []))}</td></tr>")
    return ("<table><tr><th>Mark</th><th>Size</th><th>Qty</th><th>Engine shape</th><th>Engine length (in)</th><th>Engine legs (in)</th>"
            "<th>Preserved?</th><th>First wrong stage</th><th>What changed</th><th>Fingerprints</th></tr>" + "".join(rows) + "</table>")


def mode_panel(runs, mode) -> str:
    cls = {"VISTA_E2E": "E2E", "SUBSCRIPTION_ASSISTED": "E2E", "EXPERIMENTAL_VISTA": "EXP", "DOWNSTREAM_FIDELITY": "DF", "ENGINE_CEILING": "EC"}[mode]
    cur = _latest(runs, mode)
    h = f"<h2 id='{mode}'>{E(MODE_SHORT[mode])}</h2><div class='card band c-{cls}'><b>Question:</b> {E(MODE_QUESTION[mode])}"
    if mode == "ENGINE_CEILING":
        h += "<br><b>Caution:</b> high scores here do <u>not</u> mean Vista read these drawings. Inputs are hand-verified facts; engine = RebarGenerator Classic."
    if mode == "EXPERIMENTAL_VISTA":
        h += "<br><b>Caution:</b> benchmark-only model client using the PAID API (opt-in only). Not the configuration Vista ships with."
    if mode == "SUBSCRIPTION_ASSISTED":
        h += ("<br><b>Label:</b> SUBSCRIPTION_ASSISTED. The answering model is self-reported by the subscription session and unverified. "
              "Answers are stored and replayed, so a rerun after a code change is $0 for unchanged requests.")
    h += "</div>"
    if not cur:
        return h + "<p class='muted'>Not run yet.</p>"
    if mode == "ENGINE_CEILING" and cur.get("legacy_engine_ceiling", {}).get("progress"):
        lp = cur["legacy_engine_ceiling"]["progress"]
        h += (f"<p class='card'><b>Legacy vbench suite (9 examples, includes provisional gold):</b> structures practically correct {E(lp.get('structures_practically_correct'))} · "
              f"rows practically correct {E(lp.get('rows_practically_correct'))} · rows exactly correct {E(lp.get('rows_exactly_correct'))} · "
              f"missing reinforcement objects {E(lp.get('missing_reinforcement_objects'))} · run <span class='mono'>{E(cur['legacy_engine_ceiling'].get('run'))}</span></p>")
    fz = cur.get("freeze", {})
    mc = (fz.get("model_config") or {}).get(mode)
    h += (f"<p class='sub'>Latest run <span class='mono'>{E(cur['run_id'])}</span> · commit <b>{E(fz.get('vista', {}).get('short'))}</b>"
          f" · RebarGenerator {E(fz.get('rebargenerator', {}).get('short'))}{' · model ' + E(mc.get('model')) + ' ' + E(mc.get('effort') or '') if mc and mode in ('VISTA_E2E', 'EXPERIMENTAL_VISTA') else ''}</p>")
    res = cur["results"][mode]
    if mode == "DOWNSTREAM_FIDELITY":
        head = "<tr><th>Case</th><th>Role</th><th>Status</th><th>Engine rows kept</th><th>First wrong stage</th><th>Fingerprints</th><th>Dims (qty/size/mark/shape/legs/length)</th></tr>"
        rows, det = [], []
        for cid, r in sorted(res.items(), key=lambda kv: (not kv[1].get("gauntlet_case"), kv[0])):
            dm = r.get("dims") or {}
            rows.append(f"<tr><td><a href='#df-{E(cid)}'>{E(cid)}</a>{'' if r.get('gauntlet_case') else ' <small class=muted>(suite)</small>'}</td><td>{E(r.get('role') or r.get('how', '')[:60])}</td>"
                        f"<td>{pill(r.get('status'))}</td><td>{r.get('preserved_rows', '?')}/{r.get('truth_rows', '?')}</td>"
                        f"<td>{E(r.get('earliest_wrong_stage_counts') or '')}</td><td>{E(', '.join(f'{k}×{v}' for k, v in (r.get('fingerprint_counts') or {}).items()))}</td>"
                        f"<td>{' · '.join(f'{k} {frac(v)}' for k, v in dm.items())}</td></tr>")
            ec = r.get("engine_correctness")
            det.append(f"<details id='df-{E(cid)}'><summary>{E(cid)} — {pill(r.get('status'))} {E(r.get('title') or '')}</summary><div>"
                       f"<p class='sub'>{E(r.get('how'))}{' · Dane golden table match: ' + E(ec.get('matches_dane_golden')) if ec else ''}"
                       f"{' · ' + E(r.get('note')) if r.get('note') else ''}</p>{_df_table(r)}"
                       f"{'<p>Extra final rows: ' + E(r.get('extras')) + '</p>' if r.get('extras') else ''}</div></details>")
        return h + "<table>" + head + "".join(rows) + "</table>" + "".join(det)
    head = ("<tr><th>Case</th><th>Structure</th><th>Tier</th><th>Gold</th><th>Status</th><th>Families</th><th>Mark</th><th>Size</th><th>Qty</th>"
            "<th>Spacing</th><th>Mat</th><th>Dir</th><th>Shape</th><th>Legs</th><th>Length</th><th>Routing</th><th>Extra rows</th><th>Cost / time</th>"
            + ("<th>vbench verdict</th>" if mode == "ENGINE_CEILING" else "") + "</tr>")
    rows, det = [], []
    for cid, r in res.items():
        c = r.get("cost") or {}
        dims = dict(r.get("dims") or {})
        rows.append(f"<tr><td><a href='#{mode}-{E(cid)}'>{E(cid)}</a></td><td>{E(r.get('title') or r.get('family'))}</td><td>{E(r.get('tier'))}</td>"
                    f"<td>{E(r.get('gold_quality'))}</td><td>{pill(r.get('status'))}</td>{_dims_cells(dims)}<td>{E(r.get('hallucinated_rows', ''))}</td>"
                    f"<td>{'$' + format(c.get('usd', 0), '.3f') if c else ''} {E(str(r.get('seconds') or '') + 's' if r.get('seconds') else '')}</td>"
                    + (f"<td>{pill(r.get('vbench_status'))}</td>" if mode == "ENGINE_CEILING" else "") + "</tr>")
        extra = ""
        if r.get("reason"):
            extra += f"<p class='warn'>{E(r['reason'])}</p>"
        if r.get("error"):
            extra += f"<details><summary>error</summary><div class='mono'>{E(r['error'])[-2000:]}</div></details>"
        if r.get("caveats"):
            extra += "<p class='sub'>Caveats: " + " · ".join(E(x) for x in r["caveats"]) + "</p>"
        if r.get("dispatcher_trace"):
            extra += "<p class='sub'>Dispatcher: " + E(json.dumps(r["dispatcher_trace"])[:600]) + f" · engine invoked: {E(r.get('engine_invoked'))}</p>"
        if (r.get("run") or {}).get("trace_dir"):
            extra += f"<p class='sub mono'>Raw trace: {E(os.path.relpath(r['run']['trace_dir'], BENCH))}</p>"
        if r.get("artifact"):
            extra += f"<p class='sub mono'>Artifact: {E(os.path.relpath(r['artifact'], BENCH) if os.path.isabs(r['artifact']) else r['artifact'])}</p>"
        det.append(f"<details id='{mode}-{E(cid)}'><summary>{E(cid)} — {pill(r.get('status'))} {E(r.get('title') or '')}</summary><div>"
                   f"{extra}{_fam_table(r.get('families'))}"
                   f"{'<h3>Rows Vista produced that match no expected family</h3><pre class=mono>' + E(json.dumps(r.get('extras'), indent=1)[:3000]) + '</pre>' if r.get('extras') else ''}"
                   f"</div></details>")
    return h + "<table>" + head + "".join(rows) + "</table>" + "".join(det)


def fingerprints(runs) -> str:
    h = "<h2 id='fingerprints'>Recurring failure fingerprints</h2><p class='sub'>Grouped per benchmark type. Counts come from the latest run of each type; a fingerprint is counted only where a case actually hits it.</p>"
    any_ = False
    for mode in ("DOWNSTREAM_FIDELITY", "EXPERIMENTAL_VISTA", "VISTA_E2E", "ENGINE_CEILING"):
        cur = _latest(runs, mode)
        if not cur:
            continue
        groups: Dict[str, Dict[str, Any]] = {}
        for cid, r in cur["results"][mode].items():
            if mode == "DOWNSTREAM_FIDELITY":
                for x in r.get("rows", []):
                    for fp in x.get("fingerprints", []):
                        g = groups.setdefault(fp, {"cases": set(), "items": 0, "examples": []})
                        g["cases"].add(cid)
                        g["items"] += 1
                        if len(g["examples"]) < 3:
                            t = x["truth"]
                            g["examples"].append(f"{cid}: {t.get('mark') or '—'} {t.get('size')} {t.get('shape')} — {json.dumps(x.get('fields_wrong'), ensure_ascii=False)[:140]}")
            else:
                for f in r.get("families", []):
                    if f.get("primary") and f.get("root_cause"):
                        g = groups.setdefault(f["root_cause"], {"cases": set(), "items": 0, "examples": []})
                        g["cases"].add(cid)
                        g["items"] += 1
                        if len(g["examples"]) < 3:
                            g["examples"].append(f"{cid} {f.get('family_id')} {f.get('label')}: {f.get('why')}")
        if not groups:
            continue
        any_ = True
        rows = []
        for k, g in sorted(groups.items(), key=lambda kv: (-len(kv[1]["cases"]), -kv[1]["items"])):
            name, sev, desc = FP_INFO.get(k, (RC_INFO.get(k, k), "high" if k in ("FAMILY_MISSING", "QTY_RULE", "CUT_LENGTH", "DEDUP_MERGE") else "medium", ""))
            rows.append(f"<tr><td><b>{E(name)}</b><br><span class='mono muted'>{E(k)}</span><br><small>{E(desc)}</small></td><td>{len(g['cases'])}</td><td>{g['items']}</td>"
                        f"<td class='sev-{sev}'>{sev}</td><td>{E(', '.join(sorted(g['cases'])))}</td><td class='mono'>{'<br>'.join(E(x) for x in g['examples'])}</td></tr>")
        unit = "engine rows" if mode == "DOWNSTREAM_FIDELITY" else "families"
        h += (f"<h3>{E(MODE_SHORT[mode])} <small class='muted'>({E(cur['run_id'])})</small></h3><table><tr><th>Root cause / fingerprint</th><th>Cases</th>"
              f"<th>Affected {unit}</th><th>Severity</th><th>Affected structures</th><th>Examples</th></tr>" + "".join(rows) + "</table>")
    return h if any_ else h + "<p class='muted'>No failures recorded yet.</p>"


def history_view(runs) -> str:
    rows = []
    for r in reversed(runs):
        hh = r["history"]
        parts = []
        for mode, s in r["summary_calc"].items():
            if mode == "DOWNSTREAM_FIDELITY":
                parts.append(f"{MODE_SHORT[mode]}: rows kept {s['rows']['preserved']}/{s['rows']['truth']}")
            elif s.get("families", {}).get("n"):
                parts.append(f"{MODE_SHORT.get(mode, mode)}: families {s['families']['ok']}/{s['families']['n']}")
            else:
                parts.append(f"{MODE_SHORT.get(mode, mode)}: {s['status']}")
        dl = read_json(RUNS / r["run_id"] / "delta.json")
        dtxt = "first baseline" if not dl else f"fixed {len(dl['fixed'])}, regressions {len(dl['regressed'])}, known failures fixed {len(dl['known_failures_fixed'])}"
        tests = (r.get("tests") or {}).get("summary", "")
        rows.append(f"<tr><td class='mono'>{E(r['run_id'])}</td><td>{E((r.get('finished_utc') or '')[:16])}</td><td><b>{E(hh.get('commit'))}</b></td>"
                    f"<td>{E(hh.get('label'))}</td><td>{E(hh.get('config') or 'zero-cost')}</td><td>{'<br>'.join(E(p) for p in parts)}</td><td>{E(tests)}</td><td>{E(dtxt)}</td></tr>")
    return ("<h2 id='history'>Improvement history</h2><p class='sub'>Every run is kept (benchmark/gauntlet_runs/, append-only). Newest first.</p>"
            "<table><tr><th>Run</th><th>UTC</th><th>Commit</th><th>Change / label</th><th>Config</th><th>Results</th><th>Golden tests</th><th>Δ vs previous</th></tr>"
            + "".join(rows) + "</table>")


LA_NEEDED_BLIND = [
    ("Contract civil sheets", "the plan/profile and site sheets that locate the LA4525 structures and reference structural details"),
    ("Contract structural sheets / details", "every structural sheet the civil sheets point to (headwall, pads, sump, etc.)"),
    ("Referenced standard plans", "any Caltrans / LACDPW standard plan sheets named on the contract sheets, as they existed at bid"),
    ("Specifications / general notes", "cover, lap, hook and material notes that a detailer reads before detailing"),
    ("Addenda / RFIs issued before detailing", "only if they existed before the placing drawings were produced"),
]
LA_GRADING = ["Vista placing drawings / P-sheets and every revision (P1, R1, ...)", "Release barlists LA4525-1, -2, -2R1, -3, -3R1 (already on disk under data/gold/box_fullplan_examples — must move to the vault before the blind run)",
              "Bend diagrams and the submittal package", "Estimator takeoff / estimate (reveals quantities)", "Detailer or estimator corrections",
              "Our prior LA4525 knowledge: tests/fixtures/la4525_headwall_topology.json, the LA4525 workflow notes and open questions (Q1-Q19)"]


def la4525_view() -> str:
    flow = "".join(f"<span>{E(s)}</span><b>→</b>" for s in ["Contract Plans", "Structures Found", "Relevant Views Connected",
                                                         "Reinforcement Families Reconstructed", "Engineering", "Fabrication Pieces", "Final Barlist"]) + "<span>Human Review Required</span>"
    bm = read_json(BENCH / "blind" / "LA4525" / "blind_manifest.json") or {}
    gm = read_json(BENCH / "grading_vault" / "LA4525" / "grading_manifest.json") or {}
    sc = read_json(BENCH / "blind" / "LA4525" / "scorecard.json")
    dims = ["Structures found / expected", "Relevant sheets found", "Civil → structural references followed", "Plan / section / detail relationships",
            "Reinforcement families found / expected", "Correctly resolved families", "Marks (where derivable from blind input)", "Size · spacing · quantity",
            "Face / mat / direction", "Topology and fabricated shapes", "Bends / legs / hooks", "Openings / penetrations", "Support steel / standees",
            "Cut lengths", "Evidence / provenance", "Correctly unresolved questions (credited)", "Hallucinated / invented reinforcement (penalised)",
            "Final fabrication / barlist correctness", "Detailer decisions still required", "Major successes", "Major failures"]
    body = "" if sc else ("<p class='warn'><b>Not run yet.</b> The blind input set is not on disk. The solver will only ever see BLIND INPUT "
                          "(copied under neutral names, empty retrieval memory, fresh answer lane, audit hook on every file open). "
                          "GRADING TRUTH stays sealed in benchmark/grading_vault/LA4525 until the blind run is finished. "
                          "A correct \"unresolved\" is scored better than invented reinforcement.</p>")
    body += (f"<div class='grid'><div class='card'><div class='k'>Blind input documents registered</div><div class='v'>{len(bm.get('documents', []))}</div></div>"
             f"<div class='card'><div class='k'>Grading-truth documents registered</div><div class='v'>{len(gm.get('documents', []))}</div></div>"
             f"<div class='card'><div class='k'>Solver-code leak scan</div><div class='v'><small>no LA4525 identifiers in src/ or vistadetail/</small></div></div></div>")
    body += ("<h3>Still needed for a fair blind run</h3><table><tr><th>BLIND INPUT (what the detailer had)</th><th>Why</th></tr>"
             + "".join(f"<tr><td>{E(a)}</td><td>{E(b)}</td></tr>" for a, b in LA_NEEDED_BLIND) + "</table>"
             "<table><tr><th>GRADING TRUTH (sealed until the blind run ends)</th></tr>" + "".join(f"<tr><td>{E(x)}</td></tr>" for x in LA_GRADING) + "</table>")
    body += "<h3>Scorecard (populated after the blind run)</h3><table><tr><th>Measure</th><th>Result</th></tr>" + "".join(
        f"<tr><td>{E(x)}</td><td class='muted'>{E((sc or {}).get(x, 'pending'))}</td></tr>" for x in dims) + "</table>"
    body += "<h3>Per structure</h3><p class='muted'>Headwall, pads, sump, etc. each get a panel after grading.</p>"
    return f"<h2 id='LA4525'>LA4525 — Full Plan Detailer Test</h2><div class='card band c-LA'><b>Question:</b> {E(MODE_QUESTION['LA4525_DETAILER'])}<div class='flow' style='margin-top:8px'>{flow}</div></div>{body}"


def probes_view(runs) -> str:
    rows, seen = [], set()
    srcs = [(d.name, read_json(d / "probe.json") or {}) for d in sorted(RUNS.glob("*_probe"))]
    srcs += [(r["run_id"], read_json(RUNS / r["run_id"] / "probe.json") or {}) for r in runs]
    for rid, p in srcs:
        for m, v in p.items():
            s = (v or {}).get("summary") if isinstance(v, dict) else None
            if not s:
                continue
            key = (m, v.get("at_utc"))
            if key in seen:      # the same probe attached to several runs is shown once
                continue
            seen.add(key)
            rows.append(f"<tr><td class='mono'>{E(rid)}</td><td>{E(m)}</td><td>{pill('PASS' if s.get('clean') else 'FAIL')}</td>"
                        f"<td>{E(s.get('accepted_model_id'))}</td><td>{E(s.get('effort_param_accepted'))}</td><td>{E(s.get('temperature0_accepted'))}</td>"
                        f"<td>{E(s.get('thinking_blocks_seen'))}</td><td>{E(s.get('small_max_tokens_stop_reason'))}</td><td>${E(s.get('total_usd'))}</td>"
                        f"<td>{E('; '.join(s.get('unexpected') or []))} <small class='muted'>SDK {E(s.get('sdk_version'))}</small></td></tr>")
    return ("<h2 id='probes'>Model compatibility probes</h2><p class='sub'>A probe must be clean before any model-backed E2E case runs.</p>"
            "<table><tr><th>Run</th><th>Model</th><th>Clean?</th><th>Accepted id</th><th>Effort ok</th>"
            "<th>Temperature 0 ok</th><th>Thinking blocks</th><th>Small max_tokens stop</th><th>Cost</th><th>Notes</th></tr>" + "".join(rows) + "</table>")


def queue_view() -> str:
    from .subscription import QUEUE_ROOT, lane_status
    lanes = sorted(p.name for p in QUEUE_ROOT.iterdir() if p.is_dir()) if QUEUE_ROOT.exists() else []
    rows = "".join(f"<tr><td class='mono'>{E(s['lane'])}</td><td>{s['pending']}</td><td>{s['pending_answered_not_imported']}</td><td>{s['done']}</td>"
                   f"<td>{s['rejected']}</td><td>{s['cached_answers']}</td></tr>" for s in (lane_status(l) for l in lanes))
    return ("<h2 id='queue'>Subscription answer queue</h2><p class='sub'>Model requests Vista made that wait for a subscription session "
            "(folder <span class='mono'>VistaSteel/GauntletQueue/&lt;lane&gt;/pending</span>). A case is scored only after it runs with zero pending requests.</p>"
            + ("<table><tr><th>Lane</th><th>Pending</th><th>Answered, not imported</th><th>Imported</th><th>Rejected</th><th>Cached answers</th></tr>" + rows + "</table>"
               if lanes else "<p class='muted'>No lane created yet.</p>"))


def manifest_view() -> str:
    m = read_json(manifest_path(), {})
    rows = "".join(f"<tr><td class='mono'>{E(c['case_id'])}</td><td>{E(c.get('title'))}</td><td>{E(c.get('role'))}</td><td>{E(c.get('tier'))}</td>"
                   f"<td>{E(c.get('gold_quality'))}</td><td>{E(', '.join(c.get('modes', [])))}</td><td>{E(', '.join(c.get('scorable', [])) or '—')}</td>"
                   f"<td><small>{' · '.join(E(x) for x in c.get('caveats', []))}</small></td></tr>" for c in m.get("cases", []))
    rules = m.get("rules", {})
    return ("<h2 id='manifest'>The Gauntlet (permanent case list)</h2><p class='sub'>" + E(rules.get("primary_score_note")) + "</p>"
            "<table><tr><th>Case</th><th>Structure</th><th>Why it is here</th><th>Tier</th><th>Gold quality</th><th>Benchmarks</th><th>Scored dimensions</th><th>Caveats</th></tr>"
            + rows + "</table>")


def legacy_view() -> str:
    p = BENCH / "ALL_TESTS_AND_ANSWERS.pre-gauntlet.html"
    if not p.exists():
        return ""
    return ("<h2 id='legacy'>Legacy benchmark (before the Gauntlet)</h2><div class='card band c-EC'>The previous version of this page is preserved unchanged at "
            "<span class='mono'>benchmark/ALL_TESTS_AND_ANSWERS.pre-gauntlet.html</span>. Its headline (\"23 / 38 rows practically correct · 2 / 9 structures\") is an "
            "<b>Engine Ceiling</b> result: hand-verified drawing facts fed to RebarGenerator's Classic engine. It never measured Vista reading drawings. "
            "The Gauntlet's Engine Ceiling panel reproduces it on the current commit.</div>")


def method_view() -> str:
    return ("<h2 id='method'>How to read this page</h2><div class='card'><ul>"
            "<li><b>Family</b> = one expected group of bars (e.g. \"#8 @12 top transverse, mark 810\"). <b>Families correct</b> = every scored field matches.</li>"
            "<li><b>Gold quality</b>: A_RECONCILED (table weights add up to the sheet weight), B_RULES_CONFIRMED, C_PROVISIONAL (only listed fields count), "
            "D_DRAFT and P_PENDING never count.</li>"
            "<li><b>Earliest wrong stage</b>: DRAWING → PAGE MAP → BAR TAKEOFF → DISPATCHER/TEMPLATE → ENGINE → TOPOLOGY TAP → ADAPTER → CALCULATOR → FINAL BARLIST. "
            "Failure class: MODEL/REASONING, ORCHESTRATION, ENGINEERING, DOWNSTREAM PRESERVATION, GOLD/SCORING.</li>"
            "<li>Cut lengths match within 1 inch; quantities must be exact; percentages appear only where the gold supports them.</li>"
            "<li><b>SUBSCRIPTION_ASSISTED</b>: the real Vista pipeline runs locally; each model request it makes is answered once in a Claude subscription session and saved. Reruns replay saved answers for $0.</li>"
            "<li>Rerun after a change: <span class='mono'>cd VistaProgram/benchmark &amp;&amp; ../.venv/bin/python -m gauntlet.run --label \"what changed\" --phase EASY</span></li></ul></div>")


def write() -> str:
    runs = _runs()
    from .manager import MCSS, manager_view
    nav = "".join(f"<a href='#{a}'>{E(b)}</a>" for a, b in [("promising", "Promising cage workflow"), ("week", "Summary"), ("lost", "Where it breaks"), ("targets", "Fixes"),
                                                           ("hard", "Hard"), ("la-next", "LA4525"), ("full", "Full results")])
    tech_nav = "".join(f"<a href='#{a}'>{E(b)}</a>" for a, b in [("story", "Easy baseline"), ("exec", "Snapshot"), ("VISTA_TEMPLATE_CEILING", "Ceilings"), ("uncertainty", "Uncertainty"), ("review-EASY", "Easy review"), ("SUBSCRIPTION_ASSISTED", "E2E (subscription)"), ("queue", "Answer queue"),
                                                           ("LA4525", "LA4525 plan"), ("DOWNSTREAM_FIDELITY", "Downstream"), ("ENGINE_CEILING", "Engine Ceiling"),
                                                           ("fingerprints", "Fingerprints"), ("history", "History"), ("methodology", "Methodology"), ("probes", "Probes"), ("manifest", "Gauntlet")])
    helpers = {"phase_review": _phase_review, "latest": _latest, "latest_e2e": _latest_e2e, "history": history}
    from .success_view import success_view
    body = ("<div class='nav topnav' style='margin:0 0 14px'>" + nav + "</div>" + success_view() + manager_view(runs, helpers)
            + f"<details id='full' style='margin-top:40px'><summary style='font-size:16px;padding:12px'>Full technical results (click to open)</summary><div style='padding:0 12px'><div class='sub'>Regenerated {E(now_utc().strftime('%Y-%m-%d %H:%M UTC'))} from {len(runs)} run(s). "
            "Benchmark types are kept separate on purpose; never read one as another. Engine Ceiling is never drawing-reading accuracy.</div><div class='nav' style='margin:10px 0'>" + tech_nav + "</div>"
            + story_view(runs)
            + "<h2 id='exec'>Executive snapshot</h2>" + exec_view(runs)
            + ceiling_view(runs) + uncertainty_view(runs)
            + phase_review_view(runs, "EASY")
            + mode_panel(runs, "SUBSCRIPTION_ASSISTED") + queue_view() + la4525_view()
            + mode_panel(runs, "VISTA_E2E") + mode_panel(runs, "EXPERIMENTAL_VISTA")
            + mode_panel(runs, "DOWNSTREAM_FIDELITY") + mode_panel(runs, "ENGINE_CEILING")
            + fingerprints(runs) + history_view(runs) + methodology_view(runs) + probes_view(runs) + manifest_view() + legacy_view() + method_view()
            + "</div></details>")
    page = (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Vista Benchmark</title><style>{CSS}{MCSS}.topnav{{position:sticky;top:0;z-index:5;background:var(--bg);padding:8px 0;border-bottom:1px solid var(--line)}}</style></head><body><div class='wrap'>{body}</div></body></html>")
    DASHBOARD.write_text(page)
    return str(DASHBOARD)
