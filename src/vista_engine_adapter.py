"""
Vista Engine Adapter
====================
Bridges the vendored RebarGenerator deterministic engine (`vistadetail.engine`)
into VistaProgram's parametric solver registry.

Why this exists (2026-06-10):
RebarGenerator carries ~30 validated structure templates (collar, equipment
pad, seatwall, concrete header, pipe encasement, slab-on-grade, flat slab,
wingwall, …) — several of which correspond to clean_examples gold cases that
Vision-only extraction scores 0.0–0.4 on. This adapter exposes each template
as a `StandardPlanSolver`, so the existing `caltrans_params` /
`match_standard_plan` dispatch path can produce those barlists
deterministically, exactly like the D89A headwall solver.

Design:
- One generic `VistaTemplateSolver` wraps any `BaseTemplate` subclass.
- `solve(dimensions)` accepts the template's own InputField names, plus a
  per-registration alias map for the generic names Claude tends to emit
  (length_ft, width_ft, thickness_in, …).
- Output rows always carry `bar_type="fixed_qty"` — the engine emits explicit
  counted rows; without this field rebar_calculator would re-derive
  quantities as spacing grids (see AUDIT.md, 2026-06-10 headwall bug).
- `matches()` is conservative: it only fires when a registered keyword
  appears in the structure label AND every required template input can be
  resolved from the provided dimensions. Missing inputs → no match (a flagged
  row is better than a confident hallucination — CLAUDE.md).

Registered plan codes (aliases in parametric_dispatcher._PLAN_CODE_ALIASES):
    VISTA_COLLAR, VISTA_EQUIPMENT_PAD, VISTA_SLAB_ON_GRADE, VISTA_FLAT_SLAB,
    VISTA_SEATWALL, VISTA_CONCRETE_HEADER, VISTA_PIPE_ENCASEMENT,
    VISTA_WINGWALL
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Type, cast

from .parametric_plans import (
    StandardPlanSolver,
    register_solver,
    to_ft_in,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Silent logger shim — the engine's ReasoningLogger narrates to stdout, which
# would pollute pipeline logs. We keep the engine's audit trail available at
# DEBUG level only.
# ---------------------------------------------------------------------------

class _SilentReasoningLog:
    """Duck-typed stand-in for vistadetail.engine.reasoning_logger.ReasoningLogger."""

    def _log(self, *parts: Any) -> None:
        logger.debug("vista_engine: %s", " ".join(str(p) for p in parts if p))

    def section(self, name: str) -> None: self._log("──", name)
    def rule(self, rule_name: str, description: str, source: str = "") -> None: self._log(rule_name, description)
    def step(self, text: str, detail: str = "", source: str = "") -> None: self._log(text, detail)
    def result(self, mark: str, summary: str, detail: str = "", source: str = "") -> None: self._log(mark, summary)
    def ok(self, text: str, detail: str = "", source: str = "") -> None: self._log("OK", text)
    def ai_note(self, text: str, detail: str = "", source: str = "") -> None: self._log("AI", text)
    def learned_adj(self, mark: str, field: str, original: Any, adjusted: Any, count: int) -> None:
        self._log("ADJ", mark, field, original, "→", adjusted)
    def warn(self, text: str, detail: str = "", source: str = "") -> None:
        logger.warning("vista_engine: %s %s", text, detail)
    def init(self, text: str, detail: str = "", source: str = "") -> None: self._log(text)
    def blank(self) -> None: pass
    def done(self, summary: str, detail: str = "", source: str = "") -> None: self._log("DONE", summary)
    def clear(self) -> None: pass
    def get_lines(self) -> list: return []


# ---------------------------------------------------------------------------
# Read-only engine-row observers (instrumentation side-channel)
# ---------------------------------------------------------------------------
# Lets a caller see the engine's BarRow objects BEFORE _bar_row_to_callout()
# narrows them. The list is empty by default, so production behavior is
# identical unless a caller registers an observer. Observers receive the same
# row objects production converts (the engine runs once), must not mutate them,
# and cannot affect the result: their exceptions are caught and logged.
# This module deliberately knows nothing about who observes.

EngineRowObserver = Callable[[Dict[str, Any]], None]
_ENGINE_ROW_OBSERVERS: List[EngineRowObserver] = []


def add_engine_row_observer(fn: EngineRowObserver) -> EngineRowObserver:
    """Register an observer called once per VistaTemplateSolver.solve()."""
    _ENGINE_ROW_OBSERVERS.append(fn)
    return fn


def remove_engine_row_observer(fn: EngineRowObserver) -> None:
    if fn in _ENGINE_ROW_OBSERVERS:
        _ENGINE_ROW_OBSERVERS.remove(fn)


def _notify_engine_rows(event: Dict[str, Any]) -> None:
    for fn in list(_ENGINE_ROW_OBSERVERS):
        try:
            fn(event)
        except Exception as exc:  # an observer must never affect production
            logger.warning("vista_engine_adapter: engine-row observer failed: %s", exc)


def _valid_row_refs(refs: Any, n_rows: int) -> Optional[tuple]:
    """Accept observer-supplied refs only as a tuple of exactly one hashable,
    immutable entry per engine row; anything else is ignored (no stamping)."""
    try:
        if isinstance(refs, tuple) and len(refs) == n_rows:
            for r in refs:
                if not isinstance(r, (str, tuple)):
                    return None
                hash(r)
            return refs
    except TypeError:
        pass
    return None


# ---------------------------------------------------------------------------
# BarRow → dispatcher callout-row conversion
# ---------------------------------------------------------------------------

# vistadetail shape token -> rebar_calculator `shape_type`.
#
# ONLY shapes the calculator's cut math can actually represent are mapped. It
# models three dimensions (A = first leg, B = body, G = second leg), so two- and
# three-leg bars round-trip exactly. Multi-leg tokens -- "Rect"/"Rng" closed
# hoops, "C"/"L13" C-bars, "S"/"S6" standees -- carry C/D/K/O/R legs that the
# calculator has nowhere to put. Mapping them anyway silently DROPS those legs
# and understates the cut length, which is the expensive direction of wrong for
# an estimator, so they are deliberately left unmapped and flagged for review
# instead (docs/ENGINE_ADAPTER_LENGTH_BUG.md).
_SHAPE_MAP = {
    "Str": "straight",
    "L": "l_bar",
    "U": "bent_type_2",
    "Hook": "l_bar",
}

# Engine shape tokens with legs the calculator cannot carry. Never silently
# treated as straight: the row is flagged so a detailer sees it.
_UNSUPPORTED_SHAPES = {"Rect", "Rng", "C", "L13", "S", "S6", "T1", "T14", "SPI"}


def _bar_row_to_callout(row: Any, plan_code: str) -> Dict[str, Any]:
    """Convert a vistadetail BarRow dataclass into the dict shape the
    parametric dispatcher / rebar_calculator expect."""
    mark = str(getattr(row, "mark", "") or "").strip()
    shape = str(getattr(row, "shape", "") or "Str")
    bend_type = str(getattr(row, "bend_type", "") or "").strip()
    notes = str(getattr(row, "notes", "") or "")
    ref = str(getattr(row, "ref", "") or "")
    review = str(getattr(row, "review_flag", "") or "").strip()

    out: Dict[str, Any] = {
        "quantity": int(getattr(row, "qty", 0) or 0),
        "bar_size": str(getattr(row, "size", "") or ""),
        # Explicit counted rows — see module docstring. Never omit.
        "bar_type": "fixed_qty",
        "bar_marks": [mark] if mark else [],
        "location": (notes or ref or "vista engine row").lower(),
        "description": notes or ref,
        "source": f"vista_engine:{plan_code}",
        "confidence": 1.0,
    }

    # B is the bar's OWN body dimension, never the finished length. The
    # calculator treats dim_b as the body and re-adds dim_a/dim_g as hook arms,
    # so writing the engine's total length here double-counted every bend leg
    # and overstated steel by 20-32% on bent bars
    # (docs/ENGINE_ADAPTER_LENGTH_BUG.md). Straight bars have no legs, so for
    # them the finished length IS the body.
    length_in = getattr(row, "length_in", None)
    leg_b = getattr(row, "leg_b_in", None)
    if leg_b:
        out["dim_b"] = to_ft_in(float(leg_b))
    elif length_in:
        out["dim_b"] = to_ft_in(float(length_in))

    leg_a = getattr(row, "leg_a_in", None)
    if leg_a:
        out["dim_a"] = to_ft_in(float(leg_a))
    leg_c = getattr(row, "leg_c_in", None)
    if leg_c:
        out["dim_c"] = to_ft_in(float(leg_c))
    leg_g = getattr(row, "leg_g_in", None)
    if leg_g:
        out["dim_g"] = to_ft_in(float(leg_g))

    mapped_shape = _SHAPE_MAP.get(shape)
    out["shape_type"] = mapped_shape or "straight"
    if bend_type:
        out["bend_chart_type"] = bend_type

    flags = [review] if review else []
    if mapped_shape is None:
        # The engine solved a shape whose legs this path cannot carry (closed
        # hoop, C-bar, standee). Treated as straight with only leg B as its body,
        # the row understated the bar to a fraction of its length (a 4'-9"
        # standee exported as 1'-6"). Carry the engine's full stock length as the
        # body and no hook arms, so the cut length equals what the engine
        # computed; list the legs in the review reason so a detailer can bend it.
        legs = [f"{k.upper()}={to_ft_in(float(v))}" for k in "abcdefgjkor"
                if (v := getattr(row, f"leg_{k}_in", None))]
        if length_in:
            out["dim_b"] = to_ft_in(float(length_in))
            for k in ("dim_a", "dim_c", "dim_g"):
                out.pop(k, None)
        flags.append(
            f"shape {shape!r} not representable downstream; engine finished "
            f"length {to_ft_in(float(length_in))} is authoritative"
            + (f" (legs {' '.join(legs)})" if legs else "")
            if length_in else f"shape {shape!r} not representable downstream"
        )
    if flags:
        out["notes"] = f"{notes} [engine review: {'; '.join(flags)}]".strip()
        # notes alone never reach the barlist: the calculator copies a callout's
        # needs_review / needs_review_reason onto its bar row, and from there
        # BarRecord and barlist.csv carry it. Without these two fields every
        # engine flag (draft templates, Dane-pending formulas, shapes the
        # calculator cannot represent) was dropped and the row exported as
        # fabrication-ready. Same reason format as the Classic slab path below.
        out["needs_review"] = True
        out["needs_review_reason"] = f"engine review: {'; '.join(flags)}"

    return out


# ---------------------------------------------------------------------------
# Generic template-backed solver
# ---------------------------------------------------------------------------

class VistaTemplateSolver(StandardPlanSolver):
    """Wraps one vistadetail BaseTemplate subclass as a StandardPlanSolver."""

    def __init__(
        self,
        plan_code: str,
        template_cls: Type,
        keywords: List[str],
        dim_aliases: Optional[Dict[str, str]] = None,
        plan_description: str = "",
        default_ok: Optional[List[str]] = None,
        required_inputs: Optional[List[str]] = None,
    ) -> None:
        self.plan_code = plan_code
        self.plan_description = plan_description or plan_code
        self._template_cls = template_cls
        self._keywords = [k.lower() for k in keywords]
        self._dim_aliases = dim_aliases or {}
        # Numeric fields explicitly allowed to fall back to their template
        # default when not extracted. ONLY for fields that do not apply to the
        # common case of the structure (e.g. Wingwall box_span_ft is used by
        # Type D/E only — a straight A/B/C wall never reads it). Never list
        # real geometry here; the anti-fabrication guard below stays the rule.
        self._default_ok = set(default_ok or [])
        # Inputs that must be PROVIDED even though the template has a default
        # for them (e.g. a slab's bar_size: a "#4" default would be fabricated
        # reinforcement). Missing -> no solve, same as a missing numeric input.
        self._required_inputs = set(required_inputs or [])

    # -- input resolution --------------------------------------------------

    def _resolve_inputs(self, dimensions: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Map provided dims (template names or registered aliases) onto the
        template's InputFields. Returns None if any required field is missing."""
        template = self._template_cls()
        provided: Dict[str, Any] = {}
        for key, value in (dimensions or {}).items():
            if value is None:
                continue
            name = self._dim_aliases.get(key, key)
            provided[name] = value

        missing_required = sorted(n for n in self._required_inputs if n not in provided)
        if missing_required:
            logger.debug(
                "vista_engine[%s]: required input(s) %s not provided — no solve",
                self.plan_code, missing_required,
            )
            return None

        raw: Dict[str, Any] = {}
        for f in template.inputs:
            if f.name in provided:
                raw[f.name] = provided[f.name]
                continue
            # Numeric fields are GEOMETRY — they must be read from the drawing.
            # Falling back to a template UI default here would silently invent
            # dimensions (e.g. collar width 4.396 ft), which is exactly the
            # fabrication CLAUDE.md forbids. Defaults are only acceptable for
            # case-selection fields (str choices, booleans) and numeric FLAGS
            # (Excel-convention 0.0/1.0 fields like has_vertical_dowels, plus
            # num_structures) where the default IS the standard case.
            is_flag = f.name.startswith(("has_", "is_", "use_")) or f.name == "num_structures"
            if f.name in self._default_ok:
                is_flag = True  # registration vouches: default IS the standard case
            if f.dtype in (float, int) and not is_flag and not getattr(f, "optional", False):
                logger.debug(
                    "vista_engine[%s]: required numeric input %r not provided — no solve",
                    self.plan_code, f.name,
                )
                return None
            if f.default is not None or getattr(f, "optional", False):
                pass  # parse_and_validate falls back to default / None
            else:
                logger.debug(
                    "vista_engine[%s]: required input %r not provided — no solve",
                    self.plan_code, f.name,
                )
                return None
        return raw

    # -- StandardPlanSolver protocol ----------------------------------------

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        label = (structure_label or "").lower()
        if not any(kw in label for kw in self._keywords):
            return 0.0
        if self._resolve_inputs(dimensions) is None:
            # Right structure type, but we can't run the template safely.
            return 0.4  # below MID_CONF — reported, never fired
        return 0.8

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        from vistadetail.engine.calculator import generate_barlist
        from vistadetail.engine.classic_parity import (
            UPSTREAM_PARITY_TEMPLATES, generate_barlist_classic,
        )

        raw = self._resolve_inputs(dimensions)
        if raw is None:
            raise ValueError(
                f"{self.plan_code}: missing required inputs for "
                f"{self._template_cls.__name__} (got {sorted((dimensions or {}).keys())})"
            )
        template = self._template_cls()
        # _SilentReasoningLog is an intentional duck-typed ReasoningLogger stand-in.
        if template.name in UPSTREAM_PARITY_TEMPLATES:
            # Classic (RebarGenerator) post-processing, pinned for parity —
            # see vistadetail/engine/classic_parity.py and UPSTREAM_SLAB.json.
            rows = generate_barlist_classic(template, raw, cast(Any, _SilentReasoningLog()))
        else:
            rows = generate_barlist(template, raw, cast(Any, _SilentReasoningLog()), call_ai=False)
        row_refs: Optional[tuple] = None
        if _ENGINE_ROW_OBSERVERS:
            event: Dict[str, Any] = {
                "plan_code": self.plan_code,
                "template": self._template_cls.__name__,
                "inputs": dict(raw),
                "rows": tuple(rows),
                "row_refs": None,   # an observer may supply one opaque ref per row
            }
            _notify_engine_rows(event)
            row_refs = _valid_row_refs(event.get("row_refs"), len(rows))
        callouts = [_bar_row_to_callout(r, self.plan_code) for r in rows]
        if template.name == _SLAB_TEMPLATE_NAME:
            # Classic slab rows: an engine review flag (unset structure type,
            # blank hook legs, estimated depth, ...) must reach the barlist as
            # a review reason, not only as note text.
            for r, c in zip(rows, callouts):
                # Bent Classic slab rows (hooked / turned-down mat bars): B is
                # the main segment (leg_b_in), not the row's total length;
                # writing the total into B made the calculator add the hook
                # legs a second time (an 8'-0" main with 1'-0" legs became 11'-8"
                # instead of Classic's 9'-10").
                leg_b = getattr(r, "leg_b_in", None)
                if leg_b and str(getattr(r, "shape", "") or "Str") != "Str":
                    c["dim_b"] = to_ft_in(float(leg_b))
                flag = str(getattr(r, "review_flag", "") or "").strip()
                if flag:
                    c["needs_review"] = True
                    c["needs_review_reason"] = f"engine review: {flag}"
        if row_refs is not None:
            # Opaque metadata stamped right after conversion, 1:1 by row index.
            for callout, ref in zip(callouts, row_refs):
                callout["_topology_refs"] = (ref,)
        return callouts


_PAYLOAD_LEGS = ("a", "b", "c", "d", "g", "j", "k", "o")


def classic_row_callout(row: Any, plan_code: str, template: Any, inputs: Dict[str, Any],
                        withheld: Optional[Dict[str, Any]] = None,
                        provenance: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One Classic engine row as a callout the calculator maps verbatim
    (rebar_calculator._classic_engine_bar): no length, bend-type or leg is recomputed.
    Same lossless payload shape the cage engines emit (src/cage_engine.py)."""
    import dataclasses
    import json as _json
    from pathlib import Path as _Path
    from vistadetail.engine.hooks import BAR_WEIGHT_LB_FT
    from vistadetail.engine.schema import fmt_inches
    raw = dataclasses.asdict(row)
    legs = {L: {"in": raw.get(f"leg_{L}_in"),
                "fmt": fmt_inches(raw[f"leg_{L}_in"]) if raw.get(f"leg_{L}_in") is not None else ""}
            for L in _PAYLOAD_LEGS}
    review = str(raw.get("review_flag") or "").strip()
    reasons = [f"engine: {review}"] if review else []
    if withheld:
        reasons.insert(0, f"{withheld['token']}: {withheld['why']}")
    try:
        pin = _json.loads((_Path(__file__).resolve().parents[1] / "vistadetail" / "UPSTREAM_INLET.json").read_text())
        upstream_commit = str(pin.get("upstream_commit") or "")
    except (OSError, ValueError):
        upstream_commit = ""
    payload = {
        "row": raw,
        "fmt": {"length": fmt_inches(row.length_in), "legs": legs},
        "weight_lb": round(row.qty * (row.length_in / 12.0) * BAR_WEIGHT_LB_FT.get(row.size, 0.0), 2),
        "engine": {"template": template.name, "template_version": getattr(template, "version", ""),
                   "pipeline": "vistadetail.engine.classic_parity.generate_barlist_classic",
                   "upstream": "RebarGenerator", "upstream_commit": upstream_commit},
        "contract_version": None, "dimension_authority": None,
        "inputs": dict(inputs), "provenance": dict(provenance or {}), "assumptions": [], "engine_warnings": [],
        "needs_review": bool(reasons), "review_reasons": reasons, "fabrication_withheld": withheld or None,
    }
    out: Dict[str, Any] = {
        "quantity": int(row.qty), "bar_size": str(row.size), "bar_type": "fixed_qty",
        "bar_marks": [row.mark] if row.mark else [],
        "location": raw.get("ref") or "", "description": raw.get("notes") or "",
        "shape_type": _SHAPE_MAP.get(str(row.shape or "Str"), "straight"),
        "source": f"vista_engine:{plan_code}", "confidence": 1.0,
        "classic_engine_row": payload,
    }
    if reasons:
        out["needs_review"], out["needs_review_reason"] = True, " | ".join(reasons)
    return out


class GInletSolver(VistaTemplateSolver):
    """Caltrans G1 / G3 / G4 / G5 / G6 inlets on the Classic "G Inlet" calculator
    (pinned in vistadetail/UPSTREAM_INLET.json).

    Input card:
      * inlet_type and H (y_dim_ft) are always required;
      * G1 / G3 / G5: wall thickness falls back to the 6" standard; box length and grate
        type do not apply (fixed 3'-0" x 2'-0" interior);
      * G4 / G6: wall thickness, box length and grate type are all required. Their standard
        wall is 9", not the template's 6" default, and the box length varies, so nothing
        is assumed.
    Rows leave as Classic's own rows (``classic_engine_row``, the cage engines' lane): the
    calculator maps them onto the barlist without recomputing length, bend type or legs.
    The solver never fires from a label alone: the type must arrive as an input. Rows are
    ONE inlet's bars; a count in the inputs is ignored here (it is carried as a count,
    not multiplied into the rows).
    """

    # Until the quoted inlet read supplies where H came from (printed vs worked out from
    # elevations), no inlet cut is released: bars, legs and the engine length stay visible.
    _HEIGHT_HOLD = {"token": "unverified_dimension", "field": "y_dim_ft", "fields": ["y_dim_ft"],
                    "why": "y_dim_ft: inlet height is not yet verified against a quoted drawing value — "
                           "cut length withheld until the dimension is verified; count, size and shape stay for review"}
    _FIXED_BOX = {"G1", "G3", "G5"}
    _VARIABLE_BOX = {"G4", "G6"}

    def _resolve_inputs(self, dimensions: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        dims = {self._dim_aliases.get(k, k): v for k, v in (dimensions or {}).items() if v is not None}
        inlet_type = str(dims.get("inlet_type") or "").strip().upper()
        if inlet_type not in self._FIXED_BOX | self._VARIABLE_BOX or "y_dim_ft" not in dims:
            return None
        if inlet_type in self._VARIABLE_BOX and any(k not in dims for k in ("wall_thick_in", "x_dim_ft", "grate_type")):
            return None
        template = self._template_cls()
        raw = {f.name: f.default for f in template.inputs}
        keep = {"inlet_type", "y_dim_ft", "wall_thick_in"} | ({"x_dim_ft", "grate_type"} if inlet_type in self._VARIABLE_BOX else set())
        raw.update({k: dims[k] for k in keep if k in dims})
        raw["inlet_type"] = inlet_type
        raw["num_structures"] = 1
        return raw

    def matches(self, structure_label: str, dimensions: Dict[str, Any]) -> float:
        if self._resolve_inputs(dimensions) is not None:
            return 0.8
        return 0.0

    def solve(self, dimensions: Dict[str, Any]) -> List[Dict[str, Any]]:
        from vistadetail.engine.classic_parity import generate_barlist_classic
        raw = self._resolve_inputs(dimensions)
        if raw is None:
            raise ValueError(f"{self.plan_code}: missing or unsupported inputs (got {sorted((dimensions or {}).keys())})")
        template = self._template_cls()
        rows = generate_barlist_classic(template, raw, cast(Any, _SilentReasoningLog()))
        row_refs: Optional[tuple] = None
        if _ENGINE_ROW_OBSERVERS:            # same capture contract as VistaTemplateSolver.solve
            event: Dict[str, Any] = {"plan_code": self.plan_code, "template": self._template_cls.__name__,
                                     "inputs": dict(raw), "rows": tuple(rows), "row_refs": None}
            _notify_engine_rows(event)
            row_refs = _valid_row_refs(event.get("row_refs"), len(rows))
        # Only the inlet read's OBSERVED height, with its quoted evidence, releases a cut
        # (src/inlet_read.py). Derived, unlabelled or unquoted: held, with what is known.
        trust, proof = str((dimensions or {}).get("h_trust") or ""), str((dimensions or {}).get("h_evidence") or "").strip()
        withheld: Optional[Dict[str, Any]] = None
        if not (trust == "OBSERVED" and proof):
            withheld = dict(self._HEIGHT_HOLD)
            if trust == "DERIVED" and proof:
                withheld["why"] = ("y_dim_ft: inlet height worked out from elevations, not printed: " + proof +
                                   " — cut length withheld until the dimension is verified; count, size and shape stay for review")
            elif proof:
                withheld["why"] = ("y_dim_ft: inlet height needs a detailer's check: " + proof +
                                   " — cut length withheld until the dimension is verified; count, size and shape stay for review")
        count = None
        if (dimensions or {}).get("structure_count") is not None:
            count = {"value": int(float(dimensions["structure_count"])),
                     "class": str(dimensions.get("count_trust") or "INFERRED"),
                     "evidence": str(dimensions.get("count_evidence") or "")}
        # Where H came from, kept with the inlet so the release panel can show it and a reviewer's
        # confirmed or corrected height can be recorded against it (src/inlet_approval.py).
        provenance = {"y_dim_ft": {"value": raw["y_dim_ft"], "class": trust or "UNRESOLVED",
                                   "evidence": proof, "source": "inlet_read"}}
        callouts = [classic_row_callout(r, self.plan_code, template, raw, withheld=withheld, provenance=provenance)
                    for r in rows]
        if count:
            for c in callouts:
                c["classic_engine_row"]["structure_count"] = count
        if row_refs is not None:
            for callout, ref in zip(callouts, row_refs):
                callout["_topology_refs"] = (ref,)
        return callouts


# ---------------------------------------------------------------------------
# Registrations — first wave, chosen to cover clean_examples gold cases.
# Aliases let Claude emit generic dimension names in caltrans_params.
# ---------------------------------------------------------------------------

# Classic Slab on Grade solver settings, shared by VISTA_SLAB_ON_GRADE and
# VISTA_EQUIPMENT_PAD.
_SLAB_DIM_ALIASES = {"length_ft": "slab_length_ft", "width_ft": "slab_width_ft",
                     "thickness_in": "slab_thickness_in",
                     "L_ft": "slab_length_ft", "W_ft": "slab_width_ft", "T_in": "slab_thickness_in"}
# Bar size and spacing come from the drawing, never the template's #4@12
# defaults (spacing_in is numeric, so it is already required).
_SLAB_REQUIRED_INPUTS = ("bar_size",)
# Cover falls back to the Classic company default (3", cast against earth);
# every other numeric default leaves hooks, edge bars and standees OFF (a 0
# edge depth leaves hook legs blank and flagged). None of them is geometry
# read from the drawing.
_SLAB_DEFAULT_OK = ("cover_in", "hooked_edge_depth_in", "mat_hook_leg_in",
                    "bottom_mat_hook_leg_in", "min_bars_each_way", "edge_bars_per_side",
                    "edge_return_in", "standee_qty", "standee_top_in", "standee_leg_in",
                    "standee_foot_in")
_SLAB_TEMPLATE_NAME = "Slab on Grade"


def _register_all() -> None:
    try:
        from vistadetail.engine.templates.collar import CollarTemplate
        from vistadetail.engine.templates.slab_on_grade import SlabOnGradeTemplate
        from vistadetail.engine.templates.flat_slab import FlatSlabTemplate
        from vistadetail.engine.templates.seatwall import SeatwallTemplate
        from vistadetail.engine.templates.concrete_header import ConcreteHeaderTemplate
        from vistadetail.engine.templates.pipe_encasement import PipeEncasementTemplate
        from vistadetail.engine.templates.wingwall import WingwallTemplate
        from vistadetail.engine.templates.catch_basin import CatchBasinTemplate
    except ImportError as exc:
        logger.warning("vista_engine_adapter: vendored engine unavailable: %s", exc)
        return

    try:
        from vistadetail.engine.templates.g_inlet import GInletTemplate
        register_solver(GInletSolver(
            "VISTA_G_INLET", GInletTemplate, keywords=[],
            dim_aliases={"H_ft": "y_dim_ft", "height_ft": "y_dim_ft", "T_in": "wall_thick_in",
                         "wall_thickness_in": "wall_thick_in", "L1_ft": "x_dim_ft", "box_length_ft": "x_dim_ft"},
            plan_description="Caltrans D72B/D72C G1/G3/G4/G5/G6 inlet (CNStruct Classic G Inlet engine, pinned)",
        ))
    except ImportError as exc:
        logger.warning("vista_engine_adapter: G Inlet engine unavailable: %s", exc)

    register_solver(VistaTemplateSolver(
        "VISTA_COLLAR", CollarTemplate,
        keywords=["collar"],
        dim_aliases={"length_ft": "collar_length_ft", "width_ft": "collar_width_ft",
                     "L_ft": "collar_length_ft", "W_ft": "collar_width_ft"},
        plan_description="Concrete pipe collar — #4@9oc both ways (RebarGenerator engine)",
    ))
    # Equipment / concrete pads run the SAME pinned Classic Slab on Grade
    # engine (2026-10-23). The vendored Equipment Pad template hard-codes
    # #4 @ 12" straight bars and has no bar-size or spacing input, so it
    # silently replaced drawn reinforcement; it is no longer routed. Pad type,
    # hooks and edge depth come only from drawing evidence via the bridge.
    register_solver(VistaTemplateSolver(
        "VISTA_EQUIPMENT_PAD", SlabOnGradeTemplate,
        # Not "switchboard pad" (b127586): switchboard pads are routed only by
        # parametric_dispatcher's switchboard-pad gate, never by keyword.
        keywords=["equipment pad", "concrete pad"],
        dim_aliases=dict(_SLAB_DIM_ALIASES),
        plan_description="Equipment / concrete pad (CNStruct Classic Slab on Grade engine, pinned)",
        required_inputs=list(_SLAB_REQUIRED_INPUTS),
        default_ok=list(_SLAB_DEFAULT_OK),
    ))
    register_solver(VistaTemplateSolver(
        "VISTA_SLAB_ON_GRADE", SlabOnGradeTemplate,
        keywords=["slab on grade", "slab-on-grade", "slabongrade", "sog"],
        dim_aliases=dict(_SLAB_DIM_ALIASES),
        plan_description="Slab on grade (CNStruct Classic engine, pinned in UPSTREAM_SLAB.json)",
        required_inputs=list(_SLAB_REQUIRED_INPUTS),
        default_ok=list(_SLAB_DEFAULT_OK),
    ))
    register_solver(VistaTemplateSolver(
        "VISTA_FLAT_SLAB", FlatSlabTemplate,
        keywords=["flat slab", "flatslab"],
        dim_aliases={"length_ft": "slab_length_ft", "width_ft": "slab_width_ft",
                     "L_ft": "slab_length_ft", "W_ft": "slab_width_ft"},
        plan_description="Flat slab (RebarGenerator engine)",
    ))
    register_solver(VistaTemplateSolver(
        "VISTA_SEATWALL", SeatwallTemplate,
        keywords=["seatwall", "seat wall"],
        dim_aliases={"length_ft": "wall_length_ft", "height_in": "wall_height_in",
                     "width_in": "wall_width_in",
                     "L_ft": "wall_length_ft", "H_in": "wall_height_in", "W_in": "wall_width_in"},
        plan_description="Seatwall (RebarGenerator engine)",
    ))
    register_solver(VistaTemplateSolver(
        "VISTA_CONCRETE_HEADER", ConcreteHeaderTemplate,
        keywords=["concrete header"],
        dim_aliases={"length_ft": "header_length_ft", "height_in": "header_height_in",
                     "width_in": "header_width_in",
                     "L_ft": "header_length_ft", "H_in": "header_height_in", "W_in": "header_width_in"},
        plan_description="Concrete header (RebarGenerator engine)",
    ))
    register_solver(VistaTemplateSolver(
        "VISTA_PIPE_ENCASEMENT", PipeEncasementTemplate,
        keywords=["pipe encasement", "encasement"],
        dim_aliases={"length_ft": "encasement_length_ft", "width_in": "encasement_width_in",
                     "height_in": "encasement_height_in",
                     "L_ft": "encasement_length_ft", "W_in": "encasement_width_in", "H_in": "encasement_height_in"},
        plan_description="Pipe encasement (RebarGenerator engine)",
    ))
    register_solver(VistaTemplateSolver(
        "VISTA_WINGWALL", WingwallTemplate,
        keywords=["wingwall", "wing wall"],
        dim_aliases={"length_ft": "wall_length_ft", "height_ft": "wall_height_ft",
                     "L_ft": "wall_length_ft", "H_ft": "wall_height_ft"},
        plan_description="Caltrans wingwall D84/D85 family (RebarGenerator engine)",
        # Box-culvert geometry is read only by Type D/E rules; a straight
        # A/B/C wingwall never touches it — template defaults are safe there.
        default_ok=["box_span_ft", "box_height_ft", "max_earth_cover_ft"],
    ))
    register_solver(VistaTemplateSolver(
        "VISTA_RECT_VAULT", CatchBasinTemplate,
        keywords=["catch basin", "catchbasin", "utility vault", "valve vault",
                  "stormwater vault", "rect vault"],
        dim_aliases={"length_ft": "outside_length_ft", "width_ft": "outside_width_ft",
                     "height_ft": "overall_height_ft",
                     "L_ft": "outside_length_ft", "W_ft": "outside_width_ft",
                     "H_ft": "overall_height_ft", "T_in": "wall_thickness_in"},
        plan_description="Catch basin / rectangular utility vault v0.1-DRAFT "
                         "(RebarGenerator engine; rows review-flagged pending Dane)",
        # Convention placeholders: their defaults ARE the draft convention
        # (observed on Dane's Yara sheet, flagged via DANE_QUESTIONS A3/A4).
        default_ok=["mat_hook_return_in", "wall_horiz_return_in", "vert_foot_in"],
    ))

    logger.info("vista_engine_adapter: registered 9 RebarGenerator-backed solvers")


_register_all()
