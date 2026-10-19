"""'PROMISING FULL-PDF / CAGE WORKFLOW' section near the top of ALL_TESTS_AND_ANSWERS.html.

Presentation only. Reads success_regression/cases/*.json and results/latest.json; computes nothing that
feeds a score. Kept visually and structurally apart from the EASY/HARD E2E baseline on purpose.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from .common import GAUNTLET_DIR

E = lambda x: html.escape("" if x is None else str(x))
SR = GAUNTLET_DIR / "success_regression"


def _ftin(v):
    t = round(v * 4) / 4
    ft, i = int(t // 12), t - int(t // 12) * 12
    frac = {0.25: " 1/4", 0.5: " 1/2", 0.75: " 3/4"}.get(round(i - int(i), 2), "")
    return f"{ft}'-{int(i)}{frac}\""


def _row(bars, rm):
    for b in bars:
        if b["rule_mark"] == rm:
            return b
    return None


def _desc(b):
    if not b:
        return "—"
    return f"{b['qty']} {b['size']} @ {_ftin(b['length_in'])}" + (f" ({b['bend_type']})" if b.get("bend_type") and b['bend_type'] not in ("2",) else "")


def success_view() -> str:
    cases = [json.loads(p.read_text()) for p in sorted((SR / "cases").glob("SR*.json"))]
    if not cases:
        return ""
    latest = {}
    try:
        res = json.loads((SR / "results" / "latest.json").read_text())
        latest = {c["case_id"]: c for c in res.get("cases", [])}
        ran = f"Last replay {E(res.get('ran_at'))} on RebarGenerator {E(str(res.get('engine_commit'))[:7])}"
    except Exception:
        res, ran = {}, "Not replayed yet — run success_regression/run_success_regression.py"
    cards = []
    for c in cases:
        r = latest.get(c["case_id"], {})
        st = r.get("status", "NOT_RUN")
        rows = []
        for sc in c["scenarios"]:
            bars = sc["reference_output"]["bars"]
            rs = next((s for s in r.get("scenarios", []) if s["id"] == sc["id"]), {})
            rows.append(f"<tr><td>{E(sc['label'])}</td><td>{E(_desc(_row(bars, 'V1')))}</td><td>{E(_desc(_row(bars, 'H1')))}</td>"
                        f"<td>{E(_desc(_row(bars, 'B1')))}</td><td>{sc['reference_output']['weight_lb']:.1f} lb</td>"
                        f"<td><span class='pill {E(rs.get('status', 'NA'))}'>{E(rs.get('status', 'NOT_RUN'))}</span></td></tr>")
        unresolved = "".join(f"<li>{E(u)}</li>" for u in c["unresolved"])
        cards.append(
            f"<details open><summary>{E(c['title'])} <span class='pill {E(st)}'>replay {E(st)}</span> <span class='pill NA'>no gold</span></summary><div>"
            f"<p class='sub'>Structure recognized: <b>{E(c['structure']['name'])}</b> ({E(c['structure']['family'])}) · views: {E(', '.join(c['structure']['views_used']))} · "
            f"job count: {E(c['structure']['count_on_job'])}</p>"
            "<table><tr><th>Scenario</th><th>Verticals</th><th>Ties / hoops</th><th>Rack braces (engine default, not drawn)</th><th>Weight / unit</th><th>Replay</th></tr>"
            + "".join(rows) + "</table>"
            f"<div class='grid'><div class='card'><div class='k'>Unresolved (left open, not guessed)</div><ul>{unresolved}</ul></div>"
            "<div class='card'><div class='k'>Known validation warnings</div><ul>"
            "<li><b>CAGE_SPACING_VALIDATION_STALE_DEFAULT</b> — bars use the drawn spacing; the ACI check and log line read an unused 16\" default.</li>"
            "<li><b>CAGE_LINGO_REAL_CALLOUT_MISS</b> — Vista's own callout reader cannot read this drawing's tie note; the model rewrote it.</li>"
            "</ul></div></div></div></details>")
    banner = ("<div class='warn' style='margin:8px 0 12px'><b>These results are promising but are being provenance-audited to determine exactly which values "
              "came from Claude interpretation versus Vista's deterministic engine.</b> Audit status 2026-10-06: every bar quantity, length, mark and weight "
              "came from RebarGenerator's Circular Cage engine; every drawing reading, the template choice and the inputs came from Claude. None of these jobs has "
              "gold, so this is <b>not</b> a formal accuracy result and is not part of the Easy/HARD numbers.</div>")
    hyp = ("<div class='flow' style='margin:6px 0 4px'><span>FULL DRAWING CONTEXT</span><b>+</b><span>MODEL STRUCTURE UNDERSTANDING</span><b>+</b>"
           "<span>VISTA DETERMINISTIC SOLVER</span><b>=</b><span style='background:var(--passbg);color:var(--pass)'>PROMISING DETAILING WORKFLOW</span></div>"
           "<p class='sub'>Hypothesis, not a result. What the audit proved: the solver that ran (RebarGenerator Circular Cage v3.0) is not the one Vista PRO routes cages to, "
           "and none of PRO's pipeline, adapter or calculator ran. Whole-page context helped but has not been isolated by an A/B. "
           "Next honest measurement: run this workflow blind on Gauntlet G06/G07 (cages with Dane barlists).</p>")
    return ("<section id='promising' class='card band c-E2E' style='margin:6px 0 18px'>"
            "<h2 style='border-top:none;margin-top:0'>PROMISING FULL-PDF / CAGE WORKFLOW</h2>"
            f"<p class='sub'>Shown separately from the formal E2E baseline. {ran}. Category SUCCESS_REGRESSION: drawing-fact and arithmetic checks must pass; "
            "engine output is frozen as a characterization, not gold.</p>" + banner + hyp + "".join(cards)
            + blind_view()
            + cage_engine_view()
            + "<p class='sub mono'>Files: benchmark/gauntlet/success_regression/ (README.md, PROVENANCE_AUDIT_2026-10-06.md, WHOLE_PLAN_PROPOSAL.md, cases/, fingerprints/, results/)</p></section>")


def _defect_li(d: str, errata: dict) -> str:
    key = d.split(" ")[0]
    if key in errata:
        return (f"<li class='mono'><s>{E(d)}</s> <span class='pill NA'>WITHDRAWN</span>"
                f"<div class='sub' style='font-family:inherit'>{E(errata[key])}</div></li>")
    return f"<li class='mono'>{E(d)}</li>"


def cage_engine_view() -> str:
    """CAGE ENGINE IMPROVEMENT (Phase 1) — production change, kept apart from the blind baseline."""
    p = GAUNTLET_DIR / "cage_engine_phase1" / "SUMMARY.json"
    if not p.exists():
        return ""
    s = json.loads(p.read_text())
    # G06 answer-adjacent display text lives in a gitignored local file (private backup too).
    pf = GAUNTLET_DIR / "cage_engine_phase1" / "success_view.private.json"
    pv = json.loads(pf.read_text()) if pf.exists() else {}
    g = s["g06_ceiling"]
    g06 = "".join(f"<tr><td>{E(k.replace('_', ' '))}</td><td>{E(v['before'])}</td><td><b>{E(v['after'])}</b></td><td class='sub'>{E(v['note'])}</td></tr>"
                  for k, v in g.items())
    rp = "".join(f"<tr><td class='mono'>{E(r['id'])}</td><td>{r['before_rows']} rows (old solver)</td><td>{r['after_rows']} rows</td>"
                 f"<td>{r['classic_weight_lb']:.1f} / {r['after_weight_lb']:.1f} lb</td>"
                 f"<td>{r['field_counts'].get('LOST', 0)} lost · {r['field_counts'].get('CHANGED', 0)} changed</td></tr>" for r in s["replays"])
    t = s["field_totals"]
    return ("<h3 id='cage-engine' style='margin-top:20px'>CAGE ENGINE IMPROVEMENT — Phase 1 (production change)</h3>"
            "<p class='sub'>Separate from the CAGE BASELINE v1 blind result above (4/4 stays as frozen). This measures the production route: "
            "PRO now sends drilled-pier cages to the same Classic Circular Cage engine the blind runs used, and carries the Classic rows "
            "through to the final barlist without re-calculating them.</p>"
            "<div class='flow' style='margin:6px 0 8px'><span>DRAWING</span><b>→</b><span>CAGE FACTS + PROVENANCE</span><b>→</b>"
            "<span>CLASSIC ENGINE</span><b>→</b><span>CLASSIC ROWS</span><b>→</b><span style='background:var(--passbg);color:var(--pass)'>PRO BARLIST</span></div>"
            "<div class='grid'>"
            f"<div class='card' style='border-left:5px solid var(--pass)'><div class='k'>Classic → PRO final rows</div><div class='v'>{s['lost']} lost · {s['changed']} changed</div>"
            f"<div class='sub'>{t.get('IDENTICAL', 0)} identical · {t.get('PRESERVED_EQUIVALENT', 0)} preserved-equivalent · {t.get('NOT_APPLICABLE', 0)} n/a, across {len(s['replays'])} replays</div></div>"
            f"<div class='card'><div class='k'>G06 rack brace</div><div class='v' style='font-size:16px'>{pv.get('g06_rack_brace', '(private local fixture)')}</div>"
            f"<div class='sub'>{pv.get('g06_rack_brace_note', '')}</div></div>"
            f"<div class='card'><div class='k'>Bend sketches</div><div class='sub'>{E(s['bend_sketch'])}</div></div></div>"
            "<table><tr><th>G06</th><th>Before</th><th>After</th><th>Why</th></tr>" + g06 + "</table>"
            "<table style='margin-top:8px'><tr><th>Replay</th><th>Before (PRO)</th><th>After (PRO)</th><th>Weight Classic / PRO</th><th>Fabrication fields</th></tr>" + rp + "</table>"
            f"<p class='sub'>{E(s['g07'])} {E(s['other_gauntlet_cases'])}. Regressions: {len(s['regressions'])}. "
            f"Tests: PRO {E(s['tests']['pro_tests_after'])}; vistadetail {E(s['tests']['vistadetail_after'])}; upstream parity {E(s['tests']['parity_upstream_random_cases'])}.</p>"
            "<p class='sub mono'>Files: benchmark/gauntlet/cage_engine_phase1/ (SUMMARY.json, replay_results.json, G06_ceiling_*.json, bend_sketch_roundtrip.json)</p>")


def blind_view() -> str:
    """BLIND REPRODUCTION + CAGE BASELINE v1. Status/results only after grading."""
    br = GAUNTLET_DIR / "blind_reproduction"
    try:
        frz = json.loads((br / "FREEZE.json").read_text())
    except Exception:
        return ""
    rd = lambda n, d=None: (json.loads((br / n).read_text()) if (br / n).exists() else d)
    status, notes = rd("STATUS.json", {}), rd("dashboard_notes.json", {})
    cards, extra = [], ""
    for cid, title in (("G06", "G06 Round Cage"), ("G07", "G07 Square Cage")):
        g = rd(f"graded/{cid}_GRADE.json")
        if not g:
            cards.append(f"<div class='card'><div class='k'>{E(title)}</div><div class='v' style='font-size:15px'>Status: {E(status.get(cid, 'READY FOR BLIND RUN'))}</div>"
                         f"<div class='sub mono'>package: VistaSteel/blind_tests/{cid}</div></div>")
            continue
        h, t, nt = g["headline"], g["tiers"], notes.get(cid, {})
        tiers = "".join(f"<li>{E(k.replace('_', ' ').title())}: <span class='pill {E(v)}'>{E(v)}</span></li>" for k, v in t.items())
        cnt = g.get("counts")
        cnt_html = ("<div class='sub'>" + " · ".join(f"{E(k.replace('_', ' '))}: {E(v)}" for k, v in cnt.items()) + "</div>") if cnt else ""
        cards.append(f"<div class='card'><div class='k'>{E(title)} — {E(nt.get('kind', ''))}</div><div class='v'>{h['exact_family_matches']}/{h['scorable_families']} "
                     f"<small>exact family matches</small></div><ul style='margin:6px 0 0;padding-left:18px'>{tiers}</ul>{cnt_html}"
                     "<div class='sub' style='margin-top:6px'>No gold access · whole-page input · solver chosen by the worker · "
                     "deterministic Classic cage engine · one attempt, no revisions</div></div>")
        rows = "".join(f"<tr><td>{E(r['family'])}</td><td>{E(r['dane'])}</td><td>{E(r['blind'])}</td><td>{E(r['result'])}</td></tr>" for r in g["rows"])
        o, n = g["old_path_comparison"]["old"], g["old_path_comparison"]["new"]
        ol = "".join(f"<li>{E(o[k])}</li>" for k in ("F01", "F02") if k in o) or f"<li>{E(o['what'])}</li>"
        nl = "".join(f"<li>{E(n[k])}</li>" for k in ("F01", "F02") if k in n) or f"<li>{E(n['what'])}</li>"
        extra += (f"<h4 style='margin:14px 0 6px'>{E(cid)} — Dane vs blind</h4><table><tr><th>Family</th><th>Dane</th><th>Blind</th><th>Result</th></tr>{rows}</table>"
                  f"<div class='grid'><div class='card' style='border-left:5px solid var(--fail)'><div class='k'>Old PRO path</div><div class='v'>{E(o['score'])}</div>"
                  f"<ul style='margin:4px 0 0;padding-left:18px'>{ol}</ul></div>"
                  f"<div class='card' style='border-left:5px solid var(--pass)'><div class='k'>Whole page + newer Classic engine (blind)</div><div class='v'>{E(n['score'])}</div>"
                  f"<ul style='margin:4px 0 0;padding-left:18px'>{nl}</ul></div></div>"
                  f"<p class='sub'>{E(g['old_path_comparison']['fair_reading'])}</p>"
                  "<div class='card'><div class='k'>Strongest correct observations</div><ul>" + "".join(f"<li>{E(x)}</li>" for x in nt.get("highlights", [])) + "</ul>"
                  "<div class='k' style='margin-top:6px'>Remaining engine / template limitations</div><ul>" + "".join(f"<li>{E(x)}</li>" for x in nt.get("limits", [])) + "</ul>"
                  "<div class='k' style='margin-top:6px'>Caveats</div><ul>" + "".join(f"<li>{E(c)}</li>" for c in g["caveats"]) + "</ul></div>")
    base = rd("CAGE_WORKFLOW_BASELINE_v1.json")
    errata = (rd("ERRATA.json", {}) or {}).get("withdrawn_defects", {})
    if base:
        c = base["results"]["combined"]
        extra += ("<h3 id='cage-baseline' style='margin-top:20px'>CAGE BASELINE v1 — frozen \"before\" state</h3>"
                  f"<div class='grid'><div class='card' style='border-left:5px solid var(--e2e)'><div class='k'>Combined blind result</div><div class='v'>{c['exact_family_matches']}/{c['scorable_families']} "
                  "<small>independently scorable families exact</small></div><div class='sub'>Unresolved, provisional and missing-reference attributes are reported per case, not in this number.</div></div>"
                  "<div class='card'><div class='k'>What it means</div><ul><li>G06 is a strong independent gold comparison.</li>"
                  "<li>G07 tests reading only: the engine was built on that drawing, its referenced detail 1/S3.1 is missing, and its length comes from a markup.</li>"
                  "<li>No production fixes have been made yet. This is the frozen before-state every cage repair must not make worse.</li>"
                  f"<li>n = 2 blind drawings; no whole-plan test yet.</li></ul></div></div>"
                  "<div class='card' style='margin-top:8px'><div class='k'>Documented defects at freeze</div><ul>" + "".join(_defect_li(d, errata) for d in base["documented_defects"]) + "</ul>"
                  f"<div class='sub mono'>Frozen {E(base['frozen_utc'])} · benchmark/gauntlet/blind_reproduction/CAGE_WORKFLOW_BASELINE_v1.json</div></div>")
    return ("<h3 id='blind' style='margin-top:18px'>BLIND REPRODUCTION</h3>"
            "<p class='sub'>Tests whether a fresh Claude session can reproduce the successful drawing → structured inputs → deterministic "
            "cage-engine workflow without access to the answer. Results appear only after grading. "
            f"Scoring criteria frozen {E(frz.get('frozen_utc'))} (benchmark/gauntlet/blind_reproduction/SCORING_CRITERIA_FROZEN.md).</p>"
            "<div class='grid'>" + "".join(cards) + "</div>" + extra)
