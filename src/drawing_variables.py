"""Scoped resolution of dimension formulas written with drawing variables
('"L"-6"', '"T"+2"', 'L - 6in').

A formula is resolved ONLY when exactly one definition of each variable it
uses applies to the place it is used:
  * a definition scoped to the same view/structure (scope.kind == "structure"
    and the usage's structure_ref is listed in scope.refs), or
  * a definition the drawing states sheet-wide (scope.kind == "sheet", e.g. a
    general note "L = ... UNO" that names no particular detail).
A definition that exists but is scoped elsewhere (the slab schedule's "L"
used inside a headwall section) is never applied: it is returned as an
out-of-scope candidate so the estimator sees it. Two definitions in scope
that disagree make the formula ambiguous. Nothing is ever reduced to its
constant part ('"L"-6"' is never 6").
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .param_extract import normalize_dim

def parse_formula(expr: str) -> Optional[Dict[str, Any]]:
    """'"L"-6"' -> {"vars": [("+", "L")], "const_in": -6.0}. None if it is not
    a sum of variables and dimensions."""
    text = str(expr or "").strip().replace("–", "-")
    if not text:
        return None
    tokens = re.split(r"(?<=[\"'a-zA-Z0-9])\s*([+-])\s*(?=[\"'A-Za-z0-9])", text)
    terms, sign = [], "+"
    for tok in tokens:
        if tok in ("+", "-"):
            sign = tok
            continue
        tok = tok.strip()
        if not tok:
            continue
        m = re.fullmatch(r'"([A-Za-z]\w*)"|([A-Za-z])', tok)
        if m:
            terms.append((sign, "var", m.group(1) or m.group(2)))
        else:
            val = normalize_dim(tok)
            if val is None:
                return None
            terms.append((sign, "const", float(val)))
        sign = "+"
    vars_ = [(s, v) for s, k, v in terms if k == "var"]
    if not vars_:
        return None
    const = sum((v if s == "+" else -v) for s, k, v in terms if k == "const")
    return {"vars": vars_, "const_in": const}


def _in_scope(defn: Dict[str, Any], usage_ref: Optional[str]) -> bool:
    scope = defn.get("scope") or {}
    if scope.get("kind") == "sheet":
        return True
    if scope.get("kind") == "structure":
        refs = {str(r).strip().lower() for r in scope.get("refs") or []}
        return bool(usage_ref) and str(usage_ref).strip().lower() in refs
    return False


def resolve_formula(expr: str, usage_ref: Optional[str],
                    definitions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{"status": resolved|unparsable|undefined|out_of_scope|ambiguous,
        "value_in", "expression", "used": [...], "candidates": [...]}"""
    out: Dict[str, Any] = {"expression": expr, "usage_ref": usage_ref}
    f = parse_formula(expr)
    if f is None:
        return {**out, "status": "unparsable"}
    total, used, candidates = f["const_in"], [], []
    for sign, name in f["vars"]:
        defs = [d for d in definitions or [] if str(d.get("name")) == name]
        if not defs:
            return {**out, "status": "undefined", "variable": name}
        scoped = [d for d in defs if _in_scope(d, usage_ref)]
        candidates += [{k: d.get(k) for k in ("name", "value", "scope", "evidence")} for d in defs]
        if not scoped:
            return {**out, "status": "out_of_scope", "variable": name, "candidates": candidates}
        values = {normalize_dim(d.get("value")) for d in scoped}
        if len(values) != 1 or None in values:
            return {**out, "status": "ambiguous", "variable": name, "candidates": candidates}
        v = values.pop()
        total += v if sign == "+" else -v
        used.append({k: scoped[0].get(k) for k in ("name", "value", "scope", "evidence")})
    if total <= 0:
        return {**out, "status": "unparsable", "candidates": candidates}
    return {**out, "status": "resolved", "value_in": total, "used": used}
