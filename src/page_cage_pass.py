"""Page-level cage pass: one cage interpretation per drawing page, whatever the extraction split.

Why (production, PRO v21/v22, 2026-11-08): a dense page is cut into drawing regions and
``extract_bar_takeoff`` runs once per region, then a whole-page recovery pass may run and be
adopted by a quality score. Each invocation dispatched ONLY its own structures, so the reads of
one cage detail landed in different invocations: the plan view, the section and the labelled
detail were each solved alone and refused; the recovery pass shipped two callout-only reads as
two generic structures (4 #6 twice, 3 + 6 #3 ties, a cut-ready printed 5'-6"); and a refusal
named after the detail withheld the one pass that did solve. ``associate_cage_views`` (#23/#25)
can only combine reads that reach it together.

How:
  1. ``defer_cage_reads`` (inside ``extract_bar_takeoff``, only when the pipeline passes a
     collector): every structure that carries ``cage_params`` is taken out of the invocation
     BEFORE dispatch and kept, with the invocation it came from. Callout-only structures stay in
     the invocation exactly as before; a copy of each cage-like callout-only read is kept too,
     only so that it can be recognised as a view of a cage.
  2. ``run_page_cage_pass`` (pipeline, after every invocation of the page): all deferred reads,
     in the page frame, go through ONE ``apply_parametric_solvers`` call, so association sees
     every view of every cage on the page. Callout-only copies that did not become a view of a
     cage are dropped (their invocation already produced their rows); those that did become a
     view have their invocation rows removed from the page, so a family is never listed twice.
     Cage rows, refusals and review items come only from this pass.

No model call is made here (no schema-fallback extractor). A page with no cage_params read
collects nothing and is processed exactly as before.
"""
from __future__ import annotations

import copy
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def defer_cage_reads(extracted_data: Optional[Dict[str, Any]], collector: List[Dict[str, Any]],
                     invocation: str) -> Dict[str, Any]:
    """Remove cage_params structures from this invocation (kept in ``collector``) and copy
    cage-like callout-only reads into it. Returns the invocation's remaining data."""
    from .parametric_dispatcher import _detail_keys, _is_callout_only_cage_view
    keep: List[Any] = []
    for s in (extracted_data or {}).get("structures") or []:
        if isinstance(s, dict) and isinstance(s.get("cage_params"), dict):
            collector.append({"struct": copy.deepcopy(s), "invocation": invocation, "kind": "cage_params"})
            continue
        if _is_callout_only_cage_view(s) and _detail_keys(s):
            collector.append({"struct": copy.deepcopy(s), "invocation": invocation, "kind": "callouts_only"})
        keep.append(s)
    out = dict(extracted_data or {})
    out["structures"] = keep
    return out


def markup_notes(comments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """PDF comments in the cage_params evidence form (``verbatim`` / ``authority``)."""
    from .pdf_comments import describe
    return [{"verbatim": describe(c), "text": c.get("text"), "author": c.get("author"), "date": c.get("date"),
             "authority": "MARKUP", "evidence_view": "PDF comment"} for c in comments if c.get("text")]


def run_page_cage_pass(collector: List[Dict[str, Any]], page_bars: List[Any], *, job_id: str,
                       page_number: int, page_map: Optional[Dict[str, Any]],
                       engine_review: Optional[List[Dict[str, Any]]],
                       comments: Optional[List[Dict[str, Any]]] = None,
                       pdf_path: Any = None) -> Tuple[List[Any], Dict[str, Any]]:
    """Solve every deferred cage read of the page together. Returns (page bars, summary).

    ``comments``: the page's PDF comments (src/pdf_comments.read_pdf_comments). Each cage read carries
    them as ``cage_params["_markup_notes"]`` (MARKUP evidence, never DESIGN)."""
    from .bar_takeoff import convert_barlist_to_records
    from .parametric_dispatcher import apply_parametric_solvers, associate_cage_views
    from .rebar_calculator import generate_full_barlist

    summary: Dict[str, Any] = {"deferred": len(collector), "cages": 0, "refused": 0,
                               "views_removed_rows": 0, "invocations": sorted({e["invocation"] for e in collector})}
    if not any(e["kind"] == "cage_params" for e in collector):
        return page_bars, summary
    structs = []
    for e in collector:
        s = copy.deepcopy(e["struct"])
        s["page_number"] = page_number
        s["_page_cage_invocation"] = e["invocation"]
        s["_page_cage_kind"] = e["kind"]
        if comments and isinstance(s.get("cage_params"), dict):
            s["cage_params"]["_markup_notes"] = markup_notes(comments)
        structs.append(s)
    associated = associate_cage_views(structs)
    # A callout-only copy that did not become a view of a cage is not this pass's to solve:
    # its own invocation already produced its rows.
    solve = [s for s in associated if s.get("_page_cage_kind") == "cage_params" or s.get("view_of")]
    view_names = {(str(s.get("structure_ref") or ""), str(s.get("structure_label") or ""))
                  for s in solve if s.get("_page_cage_kind") == "callouts_only" and s.get("view_of")}
    if view_names:
        before = len(page_bars)
        page_bars = [b for b in page_bars
                     if (str(getattr(b, "structure_ref", "") or ""), str(getattr(b, "structure_label", "") or ""))
                     not in view_names]
        summary["views_removed_rows"] = before - len(page_bars)
    # Engineering Investigator V1 (src/cage_investigator.py): page evidence, and typed
    # diameter candidates for reads with none, BEFORE the one solve.
    from . import cage_investigator as inv
    inv_mode = inv.mode()
    findings: List[Dict[str, Any]] = []
    steps: List[Dict[str, Any]] = []
    evidence: List[Dict[str, Any]] = []
    if inv_mode != "off":
        evidence = inv.collect_page_evidence(pdf_path, page_number, comments or [], solve)
        steps.append({"step": "collect_evidence", "status": "done"})
        steps.append({"step": "diameter_candidates",
                      "status": "done" if inv.enrich_cage_reads(solve, evidence, findings) else "skipped"})
        steps.append({"step": "typed_overlay_dimensions",
                      "status": "done" if inv.contest_typed_overlays(solve, evidence, findings) else "skipped"})
    try:
        ex = apply_parametric_solvers({"job_id": job_id, "structures": solve}, page_map, param_extractor=None)
    except Exception as exc:  # never lose the page's other rows
        logger.warning("Page %d: page-level cage pass failed (non-fatal): %s", page_number, exc)
        return page_bars, summary
    if inv_mode == "full":
        inv.investigate_solved(ex.get("structures") or [], findings, page_bars, evidence, steps)
        inv.apply_findings_to_rows(ex.get("structures") or [], findings)
    if inv_mode != "off":
        refs = [str(s.get("structure_ref") or s.get("structure_label") or "") for s in ex.get("structures") or []
                if isinstance(s, dict) and not s.get("view_of")
                and (s.get("parametric_plan") or isinstance(s.get("engine_refusal"), dict))]
        summary["investigation"] = inv.report(refs, page_number, evidence, findings, steps)
    for s in ex.get("structures") or []:
        if isinstance(s, dict) and isinstance(s.get("engine_refusal"), dict):
            summary["refused"] += 1
            if engine_review is not None:
                ref = s.get("structure_ref") or s.get("structure_label")
                qs = [f["question"] for f in findings if f.get("question") and f["structure_ref"] == ref]
                engine_review.append({"job_id": job_id, "page_number": page_number, **s["engine_refusal"],
                                      **({"investigation_questions": qs} if qs else {})})
        if isinstance(s, dict) and s.get("parametric_plan"):
            summary["cages"] += 1
    rows = [s for s in ex.get("structures") or [] if isinstance(s, dict) and not s.get("view_of")]
    twice, refused_twins = resolve_cage_read_twice(
        [s for s in rows if s.get("parametric_plan") and not isinstance(s.get("engine_refusal"), dict)])
    if twice:
        summary["cage_read_twice"] = [list(p) for p in twice]
        logger.warning("Page %d: one printed cage callout solved as two cages %s; every row of those "
                       "cages withheld, unidentified twin(s) %s refused", page_number, twice, refused_twins)
    for s in rows:
        if _name(s) in refused_twins:
            from .parametric_dispatcher import _withhold_cage
            _withhold_cage(s, str(s.get("parametric_plan")), "CAGE_READ_TWICE", refused_twins[_name(s)])
            summary["refused"] += 1
            if engine_review is not None:
                engine_review.append({"job_id": job_id, "page_number": page_number, **s["engine_refusal"]})
    rows = [s for s in rows if _name(s) not in refused_twins]
    if rows:
        cage_records = convert_barlist_to_records(generate_full_barlist({**ex, "structures": rows}), job_id, page_number)
        solved = [s for s in rows if s.get("parametric_plan") and not isinstance(s.get("engine_refusal"), dict)]
        flag_cage_read_twice(twice, cage_records)
        page_bars, absorbed = absorb_solved_cage_duplicates(solved, page_bars, cage_records)
        if absorbed:
            summary["cross_view_rows"] = absorbed
            if isinstance(summary.get("investigation"), dict):
                summary["investigation"]["cross_view_rows"] = absorbed
            logger.info("Page %d: %d generic row(s) quoting callouts a solved cage consumed moved onto that "
                        "cage as cross-view observations", page_number, len(absorbed))
        page_bars = list(page_bars) + list(cage_records)
        summary["records"] = len(cage_records)
    logger.info("Page %d: page-level cage pass — %d deferred read(s) from %s → %d cage(s), %d refused, "
                "%d duplicate view row(s) removed", page_number, summary["deferred"], summary["invocations"],
                summary["cages"], summary["refused"], summary["views_removed_rows"])
    return page_bars, summary


# ── A solved cage is not counted twice by an unlinked read of its callouts ─────────────────
# Benchmark 2026-11-11 (Opus 5.5, UCSB pole base r3): this pass solved "Detail B" into 3 rows, and
# a region crop of the same section came back as a generic structure with no cage_params and no
# detail number ("Pole Foundation detail (no detail number visible)"). It is not a cage read, so
# it is never collected here, and ``reconcile_withheld_cages`` only covers WITHHELD cages by
# name. Its rows quoted the exact callouts the cage consumed: 6 rows for 3 (one cut-ready).

_MIN_CALLOUT_CHARS = 10          # normalised; "#3 TIES" alone is not a callout identity


def _size_key(raw: Any) -> str:
    import re
    m = re.search(r"(\d{1,2})", str(raw or ""))
    return m.group(1) if m else ""


def _consumed_callouts(struct: Dict[str, Any]) -> List[Tuple[str, str, str, str]]:
    """Printed callouts a solved cage consumed: (normalised text, bar size, verbatim, view).

    Taken from what the reads quoted verbatim -- the cage's own ``cage_params`` bar groups, the
    ``cage_params`` of every other view combined into it, and those views' model callouts.
    Notes, cover notes and PDF comments are not bar callouts and are not used."""
    from .engine_review import _norm
    out: List[Tuple[str, str, str, str]] = []

    def add(text: Any, size: Any, view: str) -> None:
        n = _norm(text)
        if len(n) >= _MIN_CALLOUT_CHARS:
            out.append((n, _size_key(size), str(text), view))

    def from_params(cp: Any, view: str) -> None:
        for key, val in (cp or {}).items() if isinstance(cp, dict) else ():
            if str(key).startswith("_") or not isinstance(val, list):
                continue
            for e in val:
                if isinstance(e, dict) and e.get("verbatim"):
                    add(e["verbatim"], e.get("bar_size"), str(e.get("evidence_view") or view))

    primary = str(struct.get("structure_ref") or struct.get("structure_label") or "")
    from_params(struct.get("cage_params"), primary)
    for v in ((struct.get("cage_views") or {}).get("views") or []):
        name = str(v.get("view") or v.get("structure_ref") or "view")
        from_params(v.get("cage_params"), name)
        for c in v.get("model_callouts") or []:
            if isinstance(c, dict):
                add(c.get("evidence_text"), c.get("bar_size"), name)
    unbuilt = _unbuilt_group_texts(struct)
    return [o for o in out if o[0] not in unbuilt]


CAGE_READ_TWICE_TOKEN = "cage_read_twice"


def _name(s: Any) -> str:
    g = (lambda k: s.get(k)) if isinstance(s, dict) else (lambda k: getattr(s, k, None))
    return str(g("structure_ref") or g("structure_label") or "")


# A reference field the model filled with a placeholder names no detail ("Unknown" -> UNKNOWN).
_PLACEHOLDER_KEYS = frozenset({"UNKNOWN", "DETAILNA", "NOTSHOWN", "DETAILTBD", "NOTVISIBLE", "NOTLABELED"})


def resolve_cage_read_twice(solved: List[Dict[str, Any]]) -> Tuple[List[Tuple[str, str]], Dict[str, str]]:
    """Find solved cages of one page that quote the same printed bar callout.

    A page prints one callout per bar family. Two cages solved under different names that both
    quote it (normalised verbatim, at least ``_MIN_CALLOUT_CHARS``) are one printed detail read
    twice, e.g. a whole-page schema read attached to a structure the model named after a
    neighbouring detail (GPT-5.1 UCSB pole base r3: "Electrical Power Ground Box" carried the
    pole cage's callouts and released "4 #6 3-6" beside the withheld Detail B).

    Identity comes only from an explicit detail identifier, as in ``associate_cage_views``
    rule 1b: when exactly one cage of a pair has one, the other is not a second structure and
    is refused (its facts stay in the review item, it produces no rows, so no bar family is
    listed twice). The reads are not merged: they are not shown to agree. When both or neither
    have an identifier, both keep their rows. Every row of every paired cage is withheld
    (``flag_cage_read_twice``).

    Returns (sorted name pairs, {refused twin name: reason})."""
    from .parametric_dispatcher import _detail_keys
    texts: Dict[str, set] = {}
    ident: Dict[str, bool] = {}
    for s in solved:
        texts.setdefault(_name(s), set()).update(t for t, *_ in _consumed_callouts(s))
        ident[_name(s)] = ident.get(_name(s), False) or bool(set(_detail_keys(s)) - _PLACEHOLDER_KEYS)
    names = sorted(texts)
    pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1:] if texts[a] & texts[b]]
    refused: Dict[str, str] = {}
    for a, b in pairs:
        if ident[a] != ident[b]:
            keep, twin = (a, b) if ident[a] else (b, a)
            refused[twin] = (f"{CAGE_READ_TWICE_TOKEN}: this read quotes the printed callouts of detail {keep!r} "
                             f"under another name; it is not solved as a second cage. Its facts are kept here "
                             f"for review; confirm which structure the bars belong to.")
    return pairs, refused


def flag_cage_read_twice(pairs: List[Tuple[str, str]], cage_records: List[Any]) -> None:
    """Withhold every row of a cage paired by ``resolve_cage_read_twice``; each names the other.
    Nothing is merged or dropped here."""
    partners: Dict[str, List[str]] = {}
    for a, b in pairs:
        partners.setdefault(a, []).append(b)
        partners.setdefault(b, []).append(a)
    for r in cage_records:
        others = partners.get(_name(r))
        if not others:
            continue
        token = (f"{CAGE_READ_TWICE_TOKEN}: the same printed callout is also read as cage "
                 f"{'; '.join(sorted(others))} — which structure owns these bars is unresolved")
        reason = str(getattr(r, "needs_review_reason", "") or "")
        if CAGE_READ_TWICE_TOKEN not in reason:
            r.needs_review_reason = f"{reason} | {token}" if reason else token
        r.needs_review = True


_MAIN_GROUPS = ("vertical_bars", "longitudinal_bars")


def _unbuilt_group_texts(struct: Dict[str, Any]) -> set:
    """Normalised texts of bar groups the cage quoted but does not build.

    The engine runs the FIRST vertical / longitudinal group; a later group of a different
    size becomes its own (withheld) family row (src/param_solver_bridge._extra_bar_families),
    but a later group of the SAME size with different text is neither built nor flagged
    ("(4) #8 CORNER" beside "(8) #8 VERT"). Its bars exist only in a generic row, so that
    row is not a duplicate and must never be absorbed. A text some view lists first is built."""
    from .engine_review import _norm
    from .param_solver_bridge import _bar_size
    first_texts, later = set(), set()
    params = [struct.get("cage_params")] + [v.get("cage_params") for v in
                                            ((struct.get("cage_views") or {}).get("views") or [])]
    for cp in params:
        if not isinstance(cp, dict):
            continue
        for key in _MAIN_GROUPS:
            entries = [e for e in cp.get(key) or [] if isinstance(e, dict) and e.get("verbatim")]
            if not entries:
                continue
            first = entries[0]
            first_texts.add(_norm(first["verbatim"]))
            size = _bar_size(first.get("bar_size")) or _bar_size(first.get("verbatim"))
            for e in entries[1:]:
                if (_bar_size(e.get("bar_size")) or _bar_size(e.get("verbatim"))) == size:
                    later.add(_norm(e["verbatim"]))
    return later - first_texts


def _cage_keys(struct: Dict[str, Any]) -> set:
    from .parametric_dispatcher import _detail_keys
    keys = set(_detail_keys(struct))
    for v in ((struct.get("cage_views") or {}).get("views") or []):
        keys |= set(_detail_keys(v))
    return keys


def _same_place(a: Any, b: Any) -> bool:
    """Two page-pixel [x, y, w, h] boxes cover the same printed text (>= half the smaller box)."""
    try:
        ax, ay, aw, ah = (float(t) for t in a)
        bx, by, bw, bh = (float(t) for t in b)
    except (TypeError, ValueError):
        return False
    iw = min(ax + aw, bx + bw) - max(ax, bx)
    ih = min(ay + ah, by + bh) - max(ay, by)
    small = min(aw * ah, bw * bh)
    return iw > 0 and ih > 0 and small > 0 and iw * ih >= 0.5 * small


def absorb_solved_cage_duplicates(solved: List[Dict[str, Any]], page_bars: List[Any],
                                  cage_records: List[Any]) -> Tuple[List[Any], List[Dict[str, Any]]]:
    """Move generic rows that are provably a solved cage's own printed callouts onto that cage.

    A non-engine row of this page is the same callout a solved cage consumed only when ALL hold:
      * its evidence text, normalised, equals a callout text the cage's reads quoted verbatim
        (``_consumed_callouts``), and exactly one solved cage on the page consumed that text;
      * its bar size equals that callout's bar size (when both state one);
      * its structure names no detail identifier, or one the cage (or a view of it) also has;
      * and it is placed: either its bbox and the cage row citing the same text cover the same
        printed text, or -- when either location is unknown -- the same generic structure quotes
        at least two different callouts of that cage. A bbox elsewhere on the sheet is a second
        printing of the text, never the same callout.
    Anything else stays in the barlist untouched. Each absorbed row is kept as a cross-view
    observation (the full row summary, the callout it duplicates and which view printed it) in
    the returned list and on the cage rows of the same bar size (``cross_view_duplicate``).
    Returns (kept page bars, absorbed observations)."""
    from .engine_review import _bar_summary, _norm
    from .parametric_dispatcher import _detail_keys
    if not solved or not page_bars:
        return list(page_bars), []

    def g(b: Any, k: str) -> Any:
        return b.get(k) if isinstance(b, dict) else getattr(b, k, None)

    def cage_id(s: Dict[str, Any]) -> Tuple[str, str]:
        return (str(s.get("structure_ref") or ""), str(s.get("structure_label") or ""))

    def rec_id(b: Any) -> Tuple[str, str]:
        return (str(g(b, "structure_ref") or ""), str(g(b, "structure_label") or ""))

    owners: Dict[str, Dict[int, Tuple[str, str, str]]] = {}
    for i, s in enumerate(solved):
        for n, size, verbatim, view in _consumed_callouts(s):
            owners.setdefault(n, {}).setdefault(i, (size, verbatim, view))
    if not owners:
        return list(page_bars), []
    cage_ids = {cage_id(s): i for i, s in enumerate(solved)}
    keys = [_cage_keys(s) for s in solved]
    located: Dict[Tuple[int, str], List[Any]] = {}
    for r in cage_records:
        i = cage_ids.get(rec_id(r))
        n = _norm(g(r, "evidence_text"))
        if i is not None and n in owners and g(r, "bbox_xywh"):
            located.setdefault((i, n), []).append(g(r, "bbox_xywh"))

    candidates: List[Tuple[Any, int, str]] = []
    for b in page_bars:
        if g(b, "classic_engine_row") or rec_id(b) in cage_ids:
            continue
        n = _norm(g(b, "evidence_text"))
        hit = owners.get(n) if len(n) >= _MIN_CALLOUT_CHARS else None
        if not hit or len(hit) != 1:
            continue                                  # not a consumed callout, or two cages share it
        (i, (size, _verbatim, _view)), = hit.items()
        if size and _size_key(g(b, "bar_size")) and size != _size_key(g(b, "bar_size")):
            continue
        bkeys = set(_detail_keys({"structure_ref": g(b, "structure_ref"),
                                  "governing_detail_ref": g(b, "governing_detail_ref"),
                                  "section_ref": g(b, "section_ref")}))
        if bkeys and not (bkeys & keys[i]):
            continue                                  # names another detail: a different structure
        candidates.append((b, i, n))
    texts_per_read: Dict[Tuple[Tuple[str, str], int], set] = {}
    for b, i, n in candidates:
        texts_per_read.setdefault((rec_id(b), i), set()).add(n)

    absorbed_ids, absorbed = set(), []
    for b, i, n in candidates:
        boxes, box = located.get((i, n)) or [], g(b, "bbox_xywh")
        if boxes and box:
            if not any(_same_place(box, x) for x in boxes):
                continue                              # the same words printed elsewhere on the sheet
            basis = "same printed callout (text, bar size and location)"
        elif len(texts_per_read[(rec_id(b), i)]) >= 2:
            basis = "same printed callouts (text and bar size; the read quotes several of the cage's callouts)"
        else:
            continue
        size, verbatim, view = owners[n][i]
        absorbed_ids.add(id(b))
        absorbed.append({**_bar_summary(b), "bbox_xywh": box, "source_evidence_json": g(b, "source_evidence_json"),
                         "consumed_verbatim": verbatim, "consumed_from_view": view,
                         "absorbed_by": solved[i].get("structure_ref") or solved[i].get("structure_label"),
                         "absorbed_by_label": solved[i].get("structure_label"), "basis": basis})
    if not absorbed:
        return list(page_bars), []

    for r in cage_records:                            # the observation, on the cage's own rows
        i = cage_ids.get(rec_id(r))
        if i is None:
            continue
        mine = [a for a in absorbed if a["absorbed_by"] == (solved[i].get("structure_ref") or solved[i].get("structure_label"))
                and _size_key(a["bar_size"]) == _size_key(g(r, "bar_size"))]
        if not mine:
            continue
        note = "cross_view_duplicate: " + "; ".join(
            f'another read "{a["structure_ref"]}" listed the printed callout "{a["consumed_verbatim"]}" as its own '
            f'row ({a["bar_size"]} x {a["quantity"] if a["quantity"] is not None else "?"}'
            + (f', length {a["cut_length"]}' if a.get("cut_length") else "")
            + ") -- the same steel, counted once here; kept as an observation, not a row"
            for a in mine)
        reason = g(r, "needs_review_reason")
        r.needs_review_reason = f"{reason} | {note}" if reason else note
    return [b for b in page_bars if id(b) not in absorbed_ids], absorbed
