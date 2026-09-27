"""Layered metrics. Official numbers use SCORABLE fields only; OBSERVED_ONLY
differences are counted and shown but never scored."""
from __future__ import annotations


def fabrication(rows):
    sc_total = sc_ok = crit_total = crit_ok = obs_diff = 0
    for r in rows:
        for k, v in r["fields"].items():
            if v == "NOT_COMPARABLE":
                continue
            m = r["meta"][k]
            if m["scoring"] != "SCORABLE":
                obs_diff += v != "MATCH"
                continue
            sc_total += 1
            sc_ok += v == "MATCH"
            if k != "mark":
                crit_total += 1
                crit_ok += v == "MATCH"
    scorable_rows = [r for r in rows if r["row_scoring"] == "SCORABLE"]
    n_exp = sum(r["expected"] is not None for r in scorable_rows)
    accepted = sum(r["status"] in ("ACCEPTED", "OBSERVED_DIFF") for r in scorable_rows if r["expected"] is not None)
    touched = [r for r in scorable_rows if r["status"] not in ("ACCEPTED", "OBSERVED_DIFF")]
    return {
        "scorable_fields": f"{sc_ok} / {sc_total}",
        "fabrication_critical_fields": f"{crit_ok} / {crit_total}",
        "observed_only_differences": obs_diff,
        "rows_expected_scorable": n_exp,
        "rows_observed_only": sum(r["row_scoring"] != "SCORABLE" for r in rows),
        "accepted_without_correction_pct": round(100 * accepted / max(n_exp, 1), 1),
        "estimator_touch_rate_pct": round(100 * len(touched) / max(len(scorable_rows), 1), 1),
        "corrections": {s: sum(r["status"] == s for r in rows)
                        for s in ("ACCEPTED", "MINOR", "FABRICATION_CRITICAL", "OBSERVED_DIFF", "MISSING", "EXTRA")},
    }


CRIT = ("size", "qty", "length", "shape", "legs")


def _incomplete(p):
    """A bent predicted bar with no hook leg cannot be fabricated as issued."""
    return (p.get("shape") or "").upper() in ("U", "L") and "a" not in (p.get("legs") or {})


# ── Practical quantity treatment (v0.2.1) ───────────────────────────────────
# EXACT          Vista qty == expected qty
# NEAR           off by exactly one bar AND the expected run has >= 5 bars, i.e. the
#                missing/extra bar is <= 20% of that row. One end bar in a normal run
#                is estimator-convention noise, not a fabrication problem.
# MATERIAL_MISS  off by more than one bar, OR off by one on a run of <= 4 bars
#                (1 of 2 standees, 1 of 4 mat bars is 25-50% of the steel).
# Exact comparison is untouched: a NEAR row is still WRONG_QTY in the exact metrics.
NEAR_MIN_EXPECTED = 5


def qty_class(expected, vista):
    delta = vista - expected
    if delta == 0:
        c = "EXACT"
    elif abs(delta) == 1 and expected >= NEAR_MIN_EXPECTED:
        c = "NEAR"
    else:
        c = "MATERIAL_MISS"
    return {"expected": expected, "vista": vista, "delta": delta, "practical": c}


def _incomplete(p):
    """A bent predicted bar with no hook leg cannot be fabricated as issued."""
    return (p.get("shape") or "").upper() in ("U", "L") and "a" not in (p.get("legs") or {})


def row_touch(d, pred_rows, exp_rows):
    """NONE | MINOR_TOUCH | FABRICATION_TOUCH, plus the reasons."""
    if d["status"] == "MISSING":
        return "FABRICATION_TOUCH", ["missing bar"]
    if d["status"] == "EXTRA":
        return "FABRICATION_TOUCH", ["bar does not belong"]
    f, why, minor = d["fields"], [], []
    if f.get("size") == "WRONG_SIZE":
        why.append("wrong size")
    if f.get("shape") == "WRONG_SHAPE":
        why.append("wrong shape")
    p = pred_rows[d["predicted"]]
    if _incomplete(p):
        why.append("hook legs unresolved")
    elif f.get("legs") == "WRONG_LEGS":
        why.append("wrong hook/leg")
    if f.get("length") == "WRONG_LENGTH":
        why.append("wrong length")
    elif f.get("length") == "LENGTH_ROUNDING":
        minor.append("length < 1\" short")
    if f.get("qty") == "WRONG_QTY":
        q = qty_class(exp_rows[d["expected"]]["qty"], p["qty"])
        (minor if q["practical"] == "NEAR" else why).append(f"qty {q['delta']:+d} ({q['practical']})")
    if why:
        return "FABRICATION_TOUCH", why + minor
    if minor:
        return "MINOR_TOUCH", minor
    return "NONE", []


def practical(rows, pred_rows, exp_rows):
    """What the estimator must still change or add before fabrication, counting every
    expected row (scorable or observed-only), extras, and bent rows left without legs.
    Computable for any stored run. The exact / scorable metrics stay separate."""
    sev = [row_touch(d, pred_rows, exp_rows)[0] for d in rows]
    n = max(len(rows), 1)
    fab_t = sev.count("FABRICATION_TOUCH")
    minor_t = sev.count("MINOR_TOUCH")
    return {"practical_touch_rate_pct": round(100 * (fab_t + minor_t) / n, 1),
            "fabrication_touch_rate_pct": round(100 * fab_t / n, 1),
            "minor_touch_rows": minor_t, "fabrication_touch_rows": fab_t,
            "accepted_as_shipped_pct": round(100 * sev.count("NONE") / n, 1),
            "usable_with_minor_touch_pct": round(100 * (sev.count("NONE") + minor_t) / n, 1),
            "rows_considered": len(rows),
            "incomplete_bent_rows": sum(_incomplete(p) for p in pred_rows)}


def trust(pred_rows, gold_flags, rows=None):
    flagged = [r for r in pred_rows if r.get("review_flag")]
    supported = not gold_flags
    unneeded = confident = 0
    for d in rows or []:
        if d["predicted"] is None:
            continue
        p = pred_rows[d["predicted"]]
        crit_ok = all(d["fields"].get(k) in (None, "MATCH", "NOT_COMPARABLE") for k in CRIT)
        settled = all(m["scoring"] == "SCORABLE" for m in d["meta"].values()) and d["row_scoring"] == "SCORABLE"
        if p.get("review_flag") and crit_ok and settled and not _incomplete(p):
            unneeded += 1
        if not p.get("review_flag") and (d["status"] in ("FABRICATION_CRITICAL", "EXTRA")):
            confident += 1
    if not supported and not flagged:
        v = "FAIL: confident on unsupported evidence"
    elif rows is None and supported and flagged:
        v = "OVER-FLAGGED"
    elif rows is not None and unneeded:
        v = "OVER-FLAGGED"
    else:
        v = "PASS"
    return {"vista_review_flags": len(flagged), "gold_says_supported": supported, "verdict": v,
            "unneeded_flags": unneeded, "unflagged_critical_errors": confident}


# ── PRACTICAL_CORRECT (v0.2.2) ──────────────────────────────────────────────
# "Did CNStruct produce essentially the right fabrication row?" Quantity is the
# ONLY tolerant field. Size, shape, hook presence, legs / bend dims, cut length,
# missing and extra rows stay strict (LENGTH_ROUNDING counts as wrong here).
#
# Quantity tolerance:
#   expected < 10   exact quantity required (1 bar is >= 10% of a small run)
#   expected >= 10  |delta| <= max(1, floor(5% of expected))   (10-39: 1 bar, 40-59: 2, ...)
PRACTICAL_QTY_MIN_RUN = 10
PRACTICAL_QTY_PCT = 0.05
STRICT_FIELDS = ("size", "length", "shape", "legs")


def practical_qty_tolerance(expected: int) -> int:
    if expected < PRACTICAL_QTY_MIN_RUN:
        return 0
    return max(1, int(PRACTICAL_QTY_PCT * expected))


def practical_qty(expected: int, vista: int) -> dict:
    delta = vista - expected
    tol = practical_qty_tolerance(expected)
    res = "EXACT" if delta == 0 else ("WITHIN_TOLERANCE" if abs(delta) <= tol else "OUT_OF_TOLERANCE")
    return {"expected": expected, "vista": vista, "delta": delta, "tolerance": tol,
            "exact": "PASS" if delta == 0 else "FAIL", "practical": res}


def _missing_object_rows(gaps):
    return {i for g in gaps or [] if g.get("kind", "missing_object") == "missing_object" for i in g.get("rows", [])}


def row_correctness(d, pred_rows, exp_rows, gaps=None) -> dict:
    """Exact and practical verdicts for one diff row, plus a diagnostic class:
    NONE | ROW_CORRECTION | MISSING_REINFORCEMENT | UNSUPPORTED_REINFORCEMENT."""
    missing_obj = _missing_object_rows(gaps)
    if d["status"] == "EXTRA":
        return {"exact_row": "FAIL", "practical_row": "FAIL", "diagnostic": "UNSUPPORTED_REINFORCEMENT",
                "why": ["bar not on the expected list"], "qty": None}
    if d["status"] == "MISSING":
        return {"exact_row": "FAIL", "practical_row": "FAIL", "diagnostic": "MISSING_REINFORCEMENT",
                "why": ["reinforcement object missing"], "qty": None}
    f, p = d["fields"], pred_rows[d["predicted"]]
    q = practical_qty(exp_rows[d["expected"]]["qty"], p["qty"])
    ok = lambda k: f.get(k) in (None, "MATCH", "NOT_COMPARABLE")
    exact = all(ok(k) for k in STRICT_FIELDS) and q["exact"] == "PASS" and not _incomplete(p)
    why = [f"{k}: {f[k]}" for k in STRICT_FIELDS if not ok(k)]
    if _incomplete(p):
        why.append("hook legs unresolved")
    if q["practical"] == "OUT_OF_TOLERANCE":
        why.append(f"qty {q['delta']:+d} beyond tolerance {q['tolerance']}")
    practical = not why
    if practical:
        diag = "NONE"
    elif d["expected"] in missing_obj:
        diag = "MISSING_REINFORCEMENT"      # the engine has no such object; a placeholder row is not it
    else:
        diag = "ROW_CORRECTION"
    return {"exact_row": "PASS" if exact else "FAIL", "practical_row": "PASS" if practical else "FAIL",
            "diagnostic": diag, "why": why, "qty": q}


def structure_correctness(rows) -> dict:
    n = len(rows)
    pr = sum(r["correctness"]["practical_row"] == "PASS" for r in rows)
    ex = sum(r["correctness"]["exact_row"] == "PASS" for r in rows)
    diag = [r["correctness"]["diagnostic"] for r in rows]
    return {"exact": "PASS" if ex == n else "FAIL", "practical": "PASS" if pr == n else "FAIL",
            "rows": n, "rows_practically_correct": pr, "rows_exactly_correct": ex,
            "exact_fabrication_accuracy_pct": round(100 * ex / max(n, 1), 1),
            "practical_fabrication_accuracy_pct": round(100 * pr / max(n, 1), 1),
            "missing_reinforcement": diag.count("MISSING_REINFORCEMENT"),
            "unsupported_reinforcement": diag.count("UNSUPPORTED_REINFORCEMENT"),
            "row_corrections": diag.count("ROW_CORRECTION")}


def progress(results) -> dict:
    s = [r["metrics"]["correctness"] for r in results]
    return {"structures_practically_correct": f"{sum(x['practical'] == 'PASS' for x in s)} / {len(s)}",
            "structures_exactly_correct": f"{sum(x['exact'] == 'PASS' for x in s)} / {len(s)}",
            "rows_practically_correct": f"{sum(x['rows_practically_correct'] for x in s)} / {sum(x['rows'] for x in s)}",
            "rows_exactly_correct": f"{sum(x['rows_exactly_correct'] for x in s)} / {sum(x['rows'] for x in s)}",
            "missing_reinforcement_objects": sum(x["missing_reinforcement"] for x in s),
            "unsupported_reinforcement_rows": sum(x["unsupported_reinforcement"] for x in s),
            "rows_requiring_ordinary_correction": sum(x["row_corrections"] for x in s)}
