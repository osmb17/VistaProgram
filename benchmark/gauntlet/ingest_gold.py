"""Turn a locally transcribed estimator barlist into a Gauntlet gold fixture.

Run this on the machine that holds the confidential PDFs (see GOLD_HANDOFF.md).
It reads a WORKSHEET — one row per reinforcement family, CSV or JSON, written by
whoever reads the two paired PDFs — and emits `benchmark/gauntlet/gold/<case_id>.private.json`
(gitignored by `benchmark/gauntlet/**/*.private.json`).

It is a transcription check, not an estimator:

* it never computes a quantity, length, spacing or leg;
* it never invents a scoring level — the worksheet must state, per family,
  which fields the INPUT DRAWING establishes (`scorable`);
* a worksheet row missing a required fact is REJECTED with the row named;
* `origin=ESTIMATOR_ALLOWANCE` rows are forced out of the primary score, so an
  estimator's added bars can never be counted as a drawing-extraction miss.

Usage
    python3 -m benchmark.gauntlet.ingest_gold validate <gold.json> [--case-id ID] [--paired]
    python3 -m benchmark.gauntlet.ingest_gold build <worksheet.csv|.json> -o <gold.json> [--paired]
    python3 -m benchmark.gauntlet.ingest_gold template [--csv]

Nothing here reads a PDF, calls a model, or prints drawing content: the summary
it writes to stdout is counts and page numbers only.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .gold_schema import DIMENSIONS, ORIGINS, QUALITY_LEVELS, SCHEMA, summarize, validate_gold

#: Worksheet columns the transcriber must supply for every family.
REQUIRED_COLS = ("family_id", "label", "size", "qty", "shape", "evidence",
                 "origin", "scorable", "drawing_page", "barlist_page")
#: Optional ones; absent means "not on the sheet", never a default value.
OPTIONAL_COLS = ("mark", "length", "legs", "spacing", "mat", "direction",
                 "drawing_ref", "barlist_row", "allowance_bars", "allowance_why", "note")

_TRUE = {"1", "true", "yes", "y"}


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _int(v: Any, field: str, where: str, problems: List[str]) -> Optional[int]:
    t = _s(v)
    if not t:
        return None
    try:
        return int(float(t))
    except ValueError:
        problems.append(f"{where}: {field} {t!r} is not a number")
        return None


def _legs(v: Any, where: str, problems: List[str]) -> Dict[str, str]:
    """'A=1-0;B=2-5' or a JSON object -> {'A': '1-0', 'B': '2-5'}."""
    if isinstance(v, dict):
        return {str(k).strip().upper(): _s(x) for k, x in v.items()}
    out: Dict[str, str] = {}
    for part in _s(v).replace(",", ";").split(";"):
        if not part.strip():
            continue
        if "=" not in part:
            problems.append(f"{where}: legs entry {part!r} is not LETTER=value")
            continue
        k, val = part.split("=", 1)
        out[k.strip().upper()] = val.strip()
    return out


def _scoring(raw: Any, row: Dict[str, Any], origin: str, where: str,
             problems: List[str]) -> Dict[str, str]:
    """`scorable` names the dimensions the INPUT DRAWING establishes.

    Everything else is reported, never scored. The level for a non-scorable
    dimension is derived from the gold itself — NOT_ON_INPUT when the gold has
    no value, OBSERVED_ONLY when it does (the value is on the estimator sheet
    but the drawing does not establish it). Nothing is guessed: the transcriber
    decides what goes in `scorable`.
    """
    want = {t.strip().lower() for t in _s(raw).replace(",", " ").split() if t.strip()}
    if "all" in want:
        want = set(DIMENSIONS)
    unknown = want - set(DIMENSIONS) - {"all"}
    if unknown:
        problems.append(f"{where}: scorable names unknown dimension(s) {sorted(unknown)}; "
                        f"allowed: {', '.join(DIMENSIONS)}")
    has = {"family": True, "mark": bool(_s(row.get("mark"))), "size": bool(_s(row.get("size"))),
           "qty": _s(row.get("qty")) != "", "spacing": _s(row.get("spacing")) != "",
           "mat": bool(_s(row.get("mat"))), "direction": bool(_s(row.get("direction"))),
           "shape": bool(_s(row.get("shape"))), "legs": bool(_s(row.get("legs"))),
           "length": bool(_s(row.get("length")))}
    sc: Dict[str, str] = {}
    for d in DIMENSIONS:
        if d in want:
            if not has[d]:
                problems.append(f"{where}: scorable lists {d!r} but the worksheet has no {d} value")
                sc[d] = "NOT_ON_INPUT"
            else:
                sc[d] = "SCORABLE"
        else:
            sc[d] = "OBSERVED_ONLY" if has[d] else "NOT_ON_INPUT"
    if origin in ("ESTIMATOR_ALLOWANCE", "DRAWING_PLUS_ALLOWANCE") and sc.get("qty") == "SCORABLE":
        problems.append(f"{where}: origin {origin} cannot have a SCORABLE qty — the estimator's "
                        f"count is not a drawing quantity. Remove 'qty' from scorable.")
    return sc


def family_from_row(row: Dict[str, Any], idx: int, problems: List[str]) -> Dict[str, Any]:
    where = f"worksheet row {idx + 1} ({_s(row.get('family_id')) or 'no family_id'})"
    for c in REQUIRED_COLS:
        if _s(row.get(c)) == "":
            problems.append(f"{where}: required column {c!r} is empty — supply it or drop the row; "
                            f"this tool will not infer it")
    origin = _s(row.get("origin")).upper() or "DRAWING"
    if origin not in ORIGINS:
        problems.append(f"{where}: origin {origin!r} is not one of {', '.join(ORIGINS)}")
    sc = _scoring(row.get("scorable"), row, origin, where, problems)
    legs = _legs(row.get("legs"), where, problems)

    fam: Dict[str, Any] = {
        "family_id": _s(row.get("family_id")) or f"F{idx + 1:02d}",
        "label": _s(row.get("label")),
        "mark": _s(row.get("mark")),
        "size": _s(row.get("size")),
        "qty": _int(row.get("qty"), "qty", where, problems),
        "length": _s(row.get("length")) or None,
        "shape": _s(row.get("shape")),
        "legs": legs,
        "spacing": _int(row.get("spacing"), "spacing", where, problems),
        "mat": _s(row.get("mat")) or None,
        "direction": _s(row.get("direction")) or None,
        # A pure allowance is never in the primary score; a mixed row still is,
        # with its qty demoted above.
        "row_scoring": "NOT_ON_INPUT" if origin == "ESTIMATOR_ALLOWANCE" else "SCORABLE",
        "scoring": sc,
        "evidence": _s(row.get("evidence")),
        "origin": origin,
    }
    prov = {k: v for k, v in (
        ("drawing_page", _int(row.get("drawing_page"), "drawing_page", where, problems)),
        ("barlist_page", _int(row.get("barlist_page"), "barlist_page", where, problems)),
        ("drawing_ref", _s(row.get("drawing_ref")) or None),
        ("barlist_row", _s(row.get("barlist_row")) or None),
        ("note", _s(row.get("note")) or None)) if v is not None}
    if prov:
        fam["provenance"] = prov
    bars = _int(row.get("allowance_bars"), "allowance_bars", where, problems)
    why = _s(row.get("allowance_why"))
    if origin in ("ESTIMATOR_ALLOWANCE", "DRAWING_PLUS_ALLOWANCE"):
        if bars is None or not why:
            problems.append(f"{where}: origin {origin} requires allowance_bars and allowance_why "
                            f"(how many bars the estimator added, and why)")
        fam["allowance"] = {"bars": bars or 0, "why": why}
    elif bars is not None or why:
        problems.append(f"{where}: allowance_bars/allowance_why are set but origin is {origin}")
    return fam


def read_worksheet(path: Path) -> Dict[str, Any]:
    """CSV (one family per row) or JSON ({meta..., "families": [...]})."""
    if path.suffix.lower() == ".json":
        d = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(d, dict) or "families" not in d:
            raise SystemExit(f"{path}: JSON worksheet needs an object with a 'families' list")
        return d
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if any(_s(v) for v in r.values())]
    meta_path = path.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    return {**meta, "families": rows}


def build(worksheet: Dict[str, Any], paired: bool) -> tuple:
    problems: List[str] = []
    for k in ("case_id", "quality", "source"):
        if not _s(worksheet.get(k)):
            problems.append(f"worksheet meta: {k!r} is required "
                            f"(CSV: put it in <worksheet>.meta.json)")
    q = _s(worksheet.get("quality"))
    if q and q not in QUALITY_LEVELS:
        problems.append(f"worksheet meta: quality {q!r} is not one of {', '.join(QUALITY_LEVELS)}")
    fams = [family_from_row(r, i, problems) for i, r in enumerate(worksheet.get("families") or [])]
    if not fams:
        problems.append("worksheet has no family rows")
    gold: Dict[str, Any] = {
        "schema": SCHEMA,
        "case_id": _s(worksheet.get("case_id")),
        "quality": q,
        "source": _s(worksheet.get("source")),
        "families": fams,
    }
    for k in ("transcribed", "reconciliation", "input_note", "note",
              "drawing_source", "barlist_source", "pairing"):
        if _s(worksheet.get(k)):
            gold[k] = _s(worksheet[k])
    ok, vproblems = validate_gold(gold, case_id=gold["case_id"] or None,
                                  require_provenance=paired)
    return gold, problems + ([] if ok else vproblems)


TEMPLATE_JSON = {
    "case_id": "G12_ucsb_pole_base",
    "quality": "C_PROVISIONAL",
    "source": "<estimator barlist PDF, file name only>",
    "drawing_source": "<engineering drawing PDF, file name only>",
    "barlist_source": "<estimator barlist PDF, file name only>",
    "pairing": "<which drawing pages pair with which barlist pages, and how you confirmed it>",
    "transcribed": "<YYYY-MM-DD by whom, from what (text layer / image), verified by whom>",
    "families": [{
        "family_id": "F01", "label": "#5 vertical cage bars",
        "size": "#5", "qty": 4, "shape": "Str", "length": "5-6",
        "legs": "", "spacing": "", "mark": "", "mat": "", "direction": "vertical",
        "origin": "DRAWING",
        "scorable": "family size qty shape",
        "drawing_page": 1, "drawing_ref": "Detail 4 section, right-side callout",
        "barlist_page": 1, "barlist_row": "line 1",
        "evidence": "'#5 VERTICAL REBAR TYPICAL OF 4' on the section",
    }],
}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="ingest_gold", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="check an existing gold fixture")
    v.add_argument("gold", type=Path)
    v.add_argument("--case-id")
    v.add_argument("--paired", action="store_true",
                   help="require page-level provenance on every family")
    b = sub.add_parser("build", help="worksheet -> gold fixture")
    b.add_argument("worksheet", type=Path)
    b.add_argument("-o", "--out", type=Path, required=True)
    b.add_argument("--paired", action="store_true")
    b.add_argument("--force", action="store_true", help="write even if validation failed")
    t = sub.add_parser("template", help="print a starter worksheet")
    t.add_argument("--csv", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "template":
        if a.csv:
            w = csv.writer(sys.stdout)
            w.writerow(REQUIRED_COLS + OPTIONAL_COLS)
            r = TEMPLATE_JSON["families"][0]
            w.writerow([r.get(c, "") for c in REQUIRED_COLS + OPTIONAL_COLS])
            print("# plus a <worksheet>.meta.json with case_id, quality, source,"
                  " drawing_source, barlist_source, pairing, transcribed", file=sys.stderr)
        else:
            print(json.dumps(TEMPLATE_JSON, indent=1))
        return 0

    if a.cmd == "validate":
        gold = json.loads(a.gold.read_text(encoding="utf-8"))
        ok, problems = validate_gold(gold, case_id=a.case_id, require_provenance=a.paired)
    else:
        gold, problems = build(read_worksheet(a.worksheet), a.paired)
        ok = not problems
        if ok or a.force:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(json.dumps(gold, indent=1) + "\n", encoding="utf-8")
            print(f"wrote {a.out}{' (FORCED, invalid)' if not ok else ''}")

    if problems:
        print(f"\n{len(problems)} problem(s):", file=sys.stderr)
        for pr in problems:
            print(f"  - {pr}", file=sys.stderr)
    if gold.get("families"):
        print("\n" + json.dumps(summarize(gold), indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
