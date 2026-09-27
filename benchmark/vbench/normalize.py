"""Expected/predicted rows -> one comparable shape. Lengths in inches.

Formatting is normalised (8'-9" == 8-9 == 105 in). Fabrication values are not:
a length that differs only by estimator round-up is reported as LENGTH_ROUNDING,
never silently equalised.
"""
from __future__ import annotations

import re


def parse_len(s) -> float | None:
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip().replace("’", "'").replace("”", '"')
    m = re.fullmatch(r"(\d+)\s*[-']\s*-?\s*(\d+(?:\s+\d+/\d+|\.\d+)?)\s*\"?", t)
    if m:
        ft, inch = m.groups()
        parts = inch.split()
        val = float(parts[0])
        if len(parts) == 2:
            n, d = parts[1].split("/")
            val += float(n) / float(d)
        return int(ft) * 12 + val
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(in|\")?", t)
    return float(m.group(1)) if m else None


def fmt_len(v) -> str:
    if v is None:
        return ""
    ft, inch = divmod(round(v * 8) / 8, 12)
    i = int(inch) if float(inch).is_integer() else inch
    return f"{int(ft)}'-{i}\""


def norm_row(r: dict, origin: str) -> dict:
    return {"origin": origin, "mark": str(r.get("mark") or ""), "size": str(r.get("size")),
            "qty": int(r["qty"]), "length_in": parse_len(r.get("length_in", r.get("length"))),
            "shape": str(r.get("shape") or ""), "legs": r.get("legs") or {},
            "notes": r.get("notes", ""), "provenance": r.get("provenance", {})}


def from_barrow(b) -> dict:
    legs = {k[4]: getattr(b, k) for k in ("leg_a_in", "leg_b_in", "leg_c_in", "leg_d_in", "leg_e_in", "leg_f_in", "leg_g_in")
            if getattr(b, k, None) is not None}
    return {"mark": b.mark, "size": b.size, "qty": b.qty, "length_in": b.length_in,
            "bend_type": getattr(b, "bend_type", ""),
            "shape": b.shape, "legs": legs, "notes": b.notes, "review_flag": b.review_flag or "",
            "provenance": {"source_rule": b.source_rule, "rule_mark": getattr(b, "rule_mark", "")}}
