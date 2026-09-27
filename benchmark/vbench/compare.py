"""Run-to-run comparison.  python -m vbench.compare runs/<before> runs/<after>
Writes <after>/compare.html and compare.json; never touches <before>."""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

from vbench.normalize import fmt_len
from vbench.report import CSS
from vbench import metrics as Mx


def _load(run):
    return {json.loads(f.read_text())["example_id"]: json.loads(f.read_text())
            for f in sorted(Path(run).glob("*/result.json"))}


def _rowkey(res, d):
    e = res["expected_rows"][d["expected"]] if d["expected"] is not None else None
    return (e["size"], e["length_in"], e["notes"]) if e else None


def compare(before, after):
    B, A = _load(before), _load(after)
    out = []
    for ex in A:
        a, b = A[ex], B.get(ex)
        rows = []
        if b:
            bd = {_rowkey(b, d): d for d in b["diff"] if d["expected"] is not None}
            for d in a["diff"]:
                if d["expected"] is None:
                    continue
                k = _rowkey(a, d)
                db = bd.get(k)
                e = a["expected_rows"][d["expected"]]
                pa = a["vista_rows"][d["predicted"]] if d["predicted"] is not None else None
                pb = b["vista_rows"][db["predicted"]] if db and db["predicted"] is not None else None
                shp = lambda p: p and (p["shape"] + ("" if not p.get("legs") else " " + ",".join(
                    f"{k}={fmt_len(v)}" for k, v in sorted(p["legs"].items()) if k != "b")))
                rows.append({"expected": {"qty": e["qty"], "length": fmt_len(e["length_in"]),
                                          "shape": e["shape"] + ("" if not e.get("legs") else " " + ",".join(
                                              f"{k}={v}" for k, v in sorted(e["legs"].items()) if k != "b"))},
                             "baseline": {"qty": pb and pb["qty"], "length": pb and fmt_len(pb["length_in"]),
                                          "shape": shp(pb), "status": db and db["status"]},
                             "current": {"qty": pa and pa["qty"], "length": pa and fmt_len(pa["length_in"]),
                                         "shape": shp(pa), "status": d["status"]},
                             "scoring": {k2: m["scoring"] for k2, m in d.get("meta", {}).items() if m["scoring"] != "SCORABLE"},
                             "changed": bool((pb is None) != (pa is None) or (pb and pa and (
                                 pb["qty"], pb["length_in"], pb["shape"], pb.get("legs")) != (
                                 pa["qty"], pa["length_in"], pa["shape"], pa.get("legs"))))})
        fm = lambda r: r["metrics"]["fabrication"] if r else {}
        prac = lambda r: r and Mx.practical(r["diff"], r["vista_rows"], r["expected_rows"])
        rescored = None
        if b:
            from vbench import run as R
            rb = R.evaluate(ex, "engine_ceiling", [dict(x) for x in b["vista_rows"]], b.get("engine_params_resolved"),
                            b.get("engine_input"))
            f = rb["metrics"]["fabrication"]
            rescored = {k: f.get(k) for k in ("scorable_fields", "fabrication_critical_fields", "estimator_touch_rate_pct",
                                              "accepted_without_correction_pct", "practical_touch_rate_pct",
                                              "fabrication_touch_rate_pct")}
            rescored.update(status=rb["status"], trust=rb["layers"]["trust"], classes=rb["failure_classes"])
            rescored["correctness"] = rb["metrics"].get("correctness")
        out.append({"example": ex, "baseline_status": b and b["status"], "current_status": a["status"],
                    "baseline_practical": prac(b), "current_practical": prac(a),
                    "baseline_rescored_current_scoring": rescored,
                    "current_correctness": a["metrics"].get("correctness"),
                    "baseline": {k: fm(b).get(k) for k in ("scorable_fields", "fabrication_critical_fields", "estimator_touch_rate_pct", "accepted_without_correction_pct")},
                    "current": {k: fm(a).get(k) for k in ("scorable_fields", "fabrication_critical_fields", "estimator_touch_rate_pct", "accepted_without_correction_pct")},
                    "baseline_trust": b and b["layers"]["trust"], "current_trust": a["layers"]["trust"],
                    "baseline_classes": b and b["failure_classes"], "current_classes": a["failure_classes"],
                    "rows": rows, "engine_output_changed": any(r["changed"] for r in rows)})
    return out


def write(before, after):
    res = compare(before, after)
    Path(after, "compare.json").write_text(json.dumps(res, indent=1))
    e = html.escape
    body = [f"<h1>Baseline vs current engine</h1><div class='sub'>{e(str(before))} → {e(str(after))}</div>"]
    body.append("<div class='card'><h2>Summary</h2><table class='barlist'><thead><tr><th>Example</th><th>Status</th>"
                "<th>Scorable fields</th><th>Critical fields</th><th>Touch</th><th>Accepted</th><th>Practical touch (fabrication)</th><th>Trust</th><th>Engine output changed</th></tr></thead><tbody>")
    for r in res:
        b, c = r["baseline"], r["current"]
        body.append(f"<tr><td>{e(r['example'])}</td><td><span class='pill {r['baseline_status']}'>{r['baseline_status']}</span> → <span class='pill {r['current_status']}'>{r['current_status']}</span></td>"
                    f"<td class='mono'>{b['scorable_fields']} → {c['scorable_fields']}</td><td class='mono'>{b['fabrication_critical_fields']} → {c['fabrication_critical_fields']}</td>"
                    f"<td class='mono'>{b['estimator_touch_rate_pct']}% → {c['estimator_touch_rate_pct']}%</td><td class='mono'>{b['accepted_without_correction_pct']}% → {c['accepted_without_correction_pct']}%</td>"
                    f"<td class='mono'>{(r['baseline_practical'] or {}).get('practical_touch_rate_pct')}% ({(r['baseline_practical'] or {}).get('fabrication_touch_rate_pct')}%) → {r['current_practical']['practical_touch_rate_pct']}% ({r['current_practical']['fabrication_touch_rate_pct']}%)</td>"
                    f"<td>{e(str(r['baseline_trust']))[:12]} → {e(r['current_trust'])[:12]}</td><td>{'YES' if r['engine_output_changed'] else 'no'}</td></tr>")
    body.append("</tbody></table></div>")
    body.append("<div class='card'><h2>Same baseline engine output, re-scored with today's scoring</h2>"
                "<div class='sub'>Historical runs keep their stored scores. This table re-scores the baseline's stored "
                "rows under the current gold / rule status, so the engine change is isolated from the scoring change.</div>"
                "<table class='barlist'><thead><tr><th>Example</th><th>Baseline (re-scored)</th><th>Current</th>"
                "<th>Critical fields</th><th>Touch (scorable)</th><th>Practical touch</th></tr></thead><tbody>")
    for r in res:
        x, c, cp = r.get("baseline_rescored_current_scoring") or {}, r["current"], r["current_practical"]
        body.append(f"<tr><td>{e(r['example'])}</td><td>{e(str(x.get('status')))}</td><td>{e(r['current_status'])}</td>"
                    f"<td class='mono'>{x.get('fabrication_critical_fields')} → {c['fabrication_critical_fields']}</td>"
                    f"<td class='mono'>{x.get('estimator_touch_rate_pct')}% → {c['estimator_touch_rate_pct']}%</td>"
                    f"<td class='mono'>{x.get('practical_touch_rate_pct')}% → {cp['practical_touch_rate_pct']}%</td></tr>")
    body.append("</tbody></table></div>")
    for r in res:
        body.append(f"<div class='card'><h2>{e(r['example'])}</h2><table class='barlist'><thead><tr><th>Expected qty / length</th><th>Baseline</th><th>Current</th><th>Not scored</th></tr></thead><tbody>")
        for x in r["rows"]:
            body.append(f"<tr><td class='mono'>{x['expected']['qty']} / {x['expected']['length']} / {e(x['expected']['shape'])}</td>"
                        f"<td class='mono'>{x['baseline']['qty']} / {x['baseline']['length']} / {e(str(x['baseline']['shape']))} <span class='pill {x['baseline']['status']}'>{x['baseline']['status']}</span></td>"
                        f"<td class='mono'>{x['current']['qty']} / {x['current']['length']} / {e(str(x['current']['shape']))} <span class='pill {x['current']['status']}'>{x['current']['status']}</span></td>"
                        f"<td class='mono'>{e(', '.join(f'{k}:{v}' for k,v in x['scoring'].items()))}</td></tr>")
        body.append("</tbody></table></div>")
    Path(after, "compare.html").write_text(f"<!doctype html><meta charset=utf-8><title>Baseline vs current</title><style>{CSS}</style><main>{''.join(body)}</main>")
    return res


if __name__ == "__main__":
    for r in write(Path(sys.argv[1]), Path(sys.argv[2])):
        print(f"{r['example']:16s} {r['baseline_status']}->{r['current_status']}  sc {r['baseline']['scorable_fields']}->{r['current']['scorable_fields']}  "
              f"crit {r['baseline']['fabrication_critical_fields']}->{r['current']['fabrication_critical_fields']}  touch {r['baseline']['estimator_touch_rate_pct']}->{r['current']['estimator_touch_rate_pct']}  "
              f"acc {r['baseline']['accepted_without_correction_pct']}->{r['current']['accepted_without_correction_pct']}  changed={r['engine_output_changed']}  trust {str(r['baseline_trust'])[:4]}->{r['current_trust'][:4]}")
        for x in r["rows"]:
            if x["changed"]:
                print("     ", x)
