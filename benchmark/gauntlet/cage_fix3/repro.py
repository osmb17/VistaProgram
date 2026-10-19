"""Cage Fix #3 reproduction: generation spacing vs validation spacing (zero API)."""
import io, contextlib, json, sys
sys.path.insert(0, ".")
from vistadetail.engine.classic_parity import generate_barlist_classic
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.templates.cage import CageTemplate

CASES = {
 "CRS_S1 (SR02, schedule 3 in top 5in then @6)": dict(hole_diameter_ft=3, cage_depth_ft=20, vert_bar_size="#5", vert_count=20, cover_in=3,
        ring_bar_size="#3", ring_schedule="3 #3 ties in the top 5in, #3 ties @6in oc", transverse_type="T3 Rings"),
 "ADVERSARIAL ties @24in oc (> 18 limit)": dict(hole_diameter_ft=3, cage_depth_ft=20, vert_bar_size="#5", vert_count=20, cover_in=3,
        ring_bar_size="#3", ring_schedule="#3 ties @24in oc", transverse_type="T3 Rings"),
}
for name, p in CASES.items():
    log = ReasoningLogger(None)
    with contextlib.redirect_stdout(io.StringIO()):
        rows = generate_barlist_classic(CageTemplate(), dict(p), log)
    ring = [r for r in rows if r.source_rule == "rule_cage_hoops_standard"][0]
    val = [(t, m) for (_, t, m, d, s) in log.get_lines() if s == "Validator" and ("spacing" in m.lower() or "pitch" in m.lower())]
    res = [(t, m, d) for (_, t, m, d, s) in log.get_lines() if t.strip().startswith("OUT") or "H1" in m and "RESULT" in t.upper()]
    print(f"== {name}\n  schedule: {p.get('ring_schedule')}\n  generated ring row: qty {ring.qty}, notes: {ring.notes}")
    print("  validator:", val)
    print("  H1 result line:", [(t, m, d) for (_, t, m, d, s) in log.get_lines() if "H1" in m and s == "CageRules" and "×" in m])
