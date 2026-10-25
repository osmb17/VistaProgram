"""
Rule functions for Slab on Grade template.

Geometry: rectangular concrete slab or pad, single mat or double (T&B) mat.
The template is GEOMETRY. It is also used for AT&T hooked pads, equipment /
switchboard double-mat pads and 1/S3-type pads, so the estimator rules are
chosen by the explicit `structure_family` input (estimator_policy.py), never
by the template name:

  slab_on_grade            SOG_SPACING_COUNT             floor(D/S)+1
  att_hooked_pad           ATT_HOOKED_PAD_SPACING_COUNT  floor(D/S)+1
  equipment_double_mat_pad EQUIPMENT_DOUBLE_MAT_SPACING_COUNT  ceil((D-2c)/S)
  unclassified / pending   legacy floor(D/S), review note when the family would matter

  main length = span_dim_in - 2 × cover_in   (exact raw value)
  fabrication length = raw rounded UP to the whole inch for every mat bar
                       (VISTA_MAT_BAR_WHOLE_INCH_UP; bar role, not structure
                       type). Edge bars, returns and hook legs are NOT rounded.

Mat bar ends (mat_hooks.py): straight, hooked one end (L) or both ends (U).
Hook leg = depth at hooked edge (drawing) - 6" (MAT_HOOK_LEG_FROM_EDGE_DEPTH,
confirmed); a manual override wins and is noted; with neither, the leg stays
unresolved and flagged. No hook length is ever defaulted.
min_bars_each_way (drawing note such as "3 bars EW min") raises a mat count to
that minimum; 0 = no minimum. A double mat whose top and bottom fabricate
differently (e.g. top hooked, bottom straight) produces separate rows.

Marks:
  G1 — bars spanning the LONG direction  (qty from width)
  G2 — bars spanning the SHORT direction (qty from length)
  G3 — perimeter edge bars (only when has_edge_beam = yes)
"""

from __future__ import annotations

from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params, fmt_inches
from vistadetail.engine import estimator_policy as policy
from vistadetail.engine import mat_hooks as mh
from vistadetail.engine import edge_bars as eb
from vistadetail.engine import standees as sd

SAME_AS_TOP = "same as top"
EDGE_EVIDENCE_DEFAULT = "template default"
EDGE_EVIDENCE_DRAWING = "drawing"
STANDEE_SIZE_NOT_SUPPLIED = "not supplied"
SAME_SOURCE = "same as above"


def _mat_params(p: Params) -> tuple[str, float, float]:
    size    = str(getattr(p, "bar_size", "#4"))
    spacing = float(getattr(p, "spacing_in", 12.0))
    cover   = float(getattr(p, "cover_in", 3.0))
    return size, spacing, cover


def _family(p: Params) -> str:
    return policy.resolve_family(getattr(p, "structure_family", None))


def _mat_ends(p: Params) -> list[tuple[str, mh.MatEnds, int]]:
    """[(label, ends, multiplier)] — one entry per distinct fabricated mat."""
    depth = float(getattr(p, "hooked_edge_depth_in", 0.0) or 0.0)
    src = getattr(p, "hooked_edge_depth_source", mh.DEPTH_FROM_DRAWING)
    prov = getattr(p, "hook_leg_provenance", mh.PROV_NOT_SUPPLIED)
    top_raw = getattr(p, "mat_ends", mh.END_STRAIGHT)
    top = mh.resolve_ends(top_raw, depth_in=depth, depth_source=src,
                          override_in=getattr(p, "mat_hook_leg_in", 0.0), override_provenance=prov)
    if str(getattr(p, "mats", "single")).lower() != "double":
        return [("", top, 1)]
    b_raw = str(getattr(p, "bottom_mat_ends", SAME_AS_TOP))
    b_ov = float(getattr(p, "bottom_mat_hook_leg_in", 0.0) or 0.0)
    if b_raw == SAME_AS_TOP and not b_ov:
        bottom = top
    else:
        bottom = mh.resolve_ends(top_raw if b_raw == SAME_AS_TOP else b_raw, depth_in=depth, depth_source=src,
                                 override_in=b_ov or float(getattr(p, "mat_hook_leg_in", 0.0) or 0.0),
                                 override_provenance=prov)
    if top.key() == bottom.key():
        return [("T&B", top, 2)]
    return [("top mat", top, 1), ("bottom mat", bottom, 1)]


def _mat_rows(p: Params, log: ReasoningLogger, *, mark: str, span_in: float,
              perp_in: float, rule: str, label: str) -> list[BarRow]:
    size, spacing, cover = _mat_params(p)
    fam = _family(p)
    exact = span_in - 2 * cover
    main, fab_note = policy.mat_main_length(fam, exact)
    cnt = policy.mat_count(fam, perp_in, spacing, cover)
    min_qty, min_note = policy.apply_explicit_minimum(cnt.qty, getattr(p, "min_bars_each_way", 0))
    if min_note:
        log.step(f"{mark}: {min_note}", source="SlabOnGradeRules")

    log.step(f"{label} bars ({mark}): {span_in:.2f} − 2×{cover:g} cover = {exact:.2f} in = {fmt_inches(exact)}",
             detail="span − 2×cover_in", source="SlabOnGradeRules")
    log.step(f"Qty {mark} per mat = {cnt.formula}",
             detail=f"{cnt.rule_id} (structure_family={fam})", source="SlabOnGradeRules")
    if cnt.review_note:
        log.warn(cnt.review_note, source="SlabOnGradeRules")
    if fab_note:
        log.step(f"Fabrication length {mark}: {fab_note}", source="SlabOnGradeRules")

    rows = []
    for mat_label, ends, mult in _mat_ends(p):
        geo = mh.mat_bar_geometry(size, main, ends)
        qty = min_qty * mult
        where = f" {mat_label}" if mat_label else ""
        if mult == 2:
            log.step(f"Double mat (T&B), same fabrication: {mark} qty ×2", source="SlabOnGradeRules")
        if geo.review_flag:
            log.warn(f"{mark}{where}: {geo.review_flag}", source="SlabOnGradeRules")
        if ends.rule_id:
            log.step(f"{mark}{where}: hook leg {fmt_inches(ends.leg_in)} = {fmt_inches(ends.depth_in)} depth at "
                     f"hooked edge ({ends.depth_provenance}) - 6\"", detail=ends.rule_id, source="SlabOnGradeRules")
        log.result(mark, f"{size} × {qty} @ {fmt_inches(geo.length_in)} {geo.shape}{where} [{label.lower()}]",
                   detail=geo.note or "straight mat bar", source="SlabOnGradeRules")
        notes = f"@{spacing:g}oc EW{where}"
        for extra in (geo.note, fab_note, min_note):
            if extra:
                notes += f"; {extra}"
        flags = " | ".join(x for x in (cnt.review_note, geo.review_flag) if x)
        rows.append(BarRow(mark=mark, size=size, qty=qty, length_in=geo.length_in, shape=geo.shape,
                           bend_type=geo.bend_type, leg_a_in=geo.leg_a_in, leg_b_in=geo.leg_b_in,
                           leg_g_in=geo.leg_g_in, notes=notes, source_rule=rule, review_flag=flags))
    return rows


# ---------------------------------------------------------------------------
# G1 — bars spanning the LONG way
# ---------------------------------------------------------------------------

def rule_sog_long_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Mat bars spanning the long dimension; qty across the slab width.
    Main length = slab_length_in − 2×cover. Mark G1."""
    return _mat_rows(p, log, mark="G1", span_in=p.slab_length_ft * 12, perp_in=p.slab_width_ft * 12,
                     rule="rule_sog_long_bars", label="Long")


# ---------------------------------------------------------------------------
# G2 — bars spanning the SHORT way
# ---------------------------------------------------------------------------

def rule_sog_short_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """Mat bars spanning the short dimension; qty across the slab length.
    Main length = slab_width_in − 2×cover. Mark G2."""
    return _mat_rows(p, log, mark="G2", span_in=p.slab_width_ft * 12, perp_in=p.slab_length_ft * 12,
                     rule="rule_sog_short_bars", label="Short")


# ---------------------------------------------------------------------------
# G3 — perimeter / thickened-edge bars (optional)
# ---------------------------------------------------------------------------

def rule_sog_edge_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Continuous bars running in a thickened perimeter edge beam.

    Two long sides + two short sides, edge_bars_per_side each:
      G3 (long):  qty = 2 × edge_bars_per_side @ slab_length − 2×cover
      G3 (short): qty = 2 × edge_bars_per_side @ slab_width  − 2×cover

    Design intent (size, bars/side, corner continuity, return + provenance) is
    kept separate from the fabricated pieces (edge_bars.py). The form
    (straight / U / lapped L / straight + corner L G4) is an input; nothing
    chooses it. Default form 'straight' reproduces the old rows exactly.

    Only generated when has_edge_beam = yes.
    """
    if str(getattr(p, "has_edge_beam", "no")).lower() != "yes":
        log.step("No thickened edge beam — G3 skipped",
                 detail="has_edge_beam = no", source="SlabOnGradeRules")
        return []

    _, _, cover = _mat_params(p)
    size    = str(getattr(p, "edge_bar_size", "#4"))
    n_side  = int(getattr(p, "edge_bars_per_side", 2))
    len_in  = p.slab_length_ft * 12
    wid_in  = p.slab_width_ft  * 12
    long_len  = len_in - 2 * cover
    short_len = wid_in - 2 * cover

    req = eb.make_requirement(size, n_side, long_len, short_len,
                              continuity=getattr(p, "edge_corner_continuity", eb.CONT_NOT_SPECIFIED),
                              return_in=getattr(p, "edge_return_in", 0.0),
                              return_provenance=getattr(p, "edge_return_provenance", eb.RET_NOT_SUPPLIED))
    form = str(getattr(p, "edge_fab_form", eb.FORM_STRAIGHT))
    log.step(f"Edge bars (G3) design intent: {req.describe()}", detail=f"fabrication form: {form}",
             source="SlabOnGradeRules")
    evidence_flag = ""
    if str(getattr(p, "edge_bar_evidence", EDGE_EVIDENCE_DEFAULT)) != EDGE_EVIDENCE_DRAWING:
        evidence_flag = (f"edge bars {n_side}/side {size} are template inputs/defaults, not tied to drawing "
                         f"evidence or an approved rule; confirm size, count and shape")
        log.warn(f"G3: {evidence_flag}", source="SlabOnGradeRules")

    rows = []
    for pc in eb.fabricate(req, form):
        flags = " | ".join(x for x in (evidence_flag, pc.review_flag) if x)
        if pc.review_flag:
            log.warn(f"G3 {pc.role}: {pc.review_flag}", source="SlabOnGradeRules")
        label = {"long run": "Thickened edge, long sides", "short run": "Thickened edge, short sides",
                 "corner": "Thickened edge, corner bars"}[pc.role]
        log.result("G4" if pc.role == "corner" else "G3",
                   f"{size} × {pc.qty} @ {fmt_inches(pc.length_in)} {pc.shape} [{pc.role}]",
                   detail=pc.note, source="SlabOnGradeRules")
        rows.append(BarRow(
            mark="G4" if pc.role == "corner" else "G3",
            size=size, qty=pc.qty, length_in=pc.length_in, shape=pc.shape, bend_type=pc.bend_type,
            leg_a_in=pc.leg_a_in, leg_b_in=pc.leg_b_in, leg_g_in=pc.leg_g_in,
            notes=label if (form == eb.FORM_STRAIGHT and not pc.review_flag
                            and req.continuity == eb.CONT_NOT_SPECIFIED and req.return_in is None)
            else f"{label}; {pc.note}",
            source_rule="rule_sog_edge_bars",
            review_flag=flags,
        ))
    return rows


# ---------------------------------------------------------------------------
# ST — standees (explicit only)
# ---------------------------------------------------------------------------

def rule_sog_standees(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    Mat standees, ONLY when the estimator supplies them (standee_qty > 0).

    Representation, not a rule: no presence, count, height, top or foot is ever
    inferred (STANDEE_SUPPORT_STEEL is still pending with Dane). The row is the
    Type 27 standee from standees.py; values carry their source, and anything
    missing or REVIEW_REQUIRED leaves the row flagged.
    """
    qty = int(getattr(p, "standee_qty", 0) or 0)
    if qty <= 0:
        return []
    size = str(getattr(p, "standee_bar_size", STANDEE_SIZE_NOT_SUPPLIED))
    if size == STANDEE_SIZE_NOT_SUPPLIED:
        log.warn(f"Standees: quantity {qty} given but no bar size; no standee row generated "
                 f"(size is never assumed)", source="SlabOnGradeRules")
        return []
    base = str(getattr(p, "standee_source", sd.SRC_ESTIMATOR_OVERRIDE))
    src = {f: base for f in ("qty", "size", "top", "leg", "foot")}
    for f, key in (("qty", "standee_qty_source"), ("leg", "standee_leg_source")):
        v = str(getattr(p, key, SAME_SOURCE))
        if v != SAME_SOURCE:
            src[f] = v
    spec = sd.make_spec(size, qty, getattr(p, "standee_top_in", 0.0), getattr(p, "standee_leg_in", 0.0),
                        getattr(p, "standee_foot_in", 0.0), src)
    rows = sd.standee_rows(spec, mark="ST", source_rule="rule_sog_standees")
    r = rows[0]
    log.step(f"ST standees supplied: {r.notes}", source="SlabOnGradeRules")
    if r.review_flag:
        log.warn(f"ST: {r.review_flag}", source="SlabOnGradeRules")
    log.result("ST", f"{size} × {qty} @ {fmt_inches(r.length_in)} S (Type 27)", source="SlabOnGradeRules")
    return rows


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def rule_validate_sog(p: Params, log: ReasoningLogger) -> list[BarRow]:
    """
    ACI 360R-10 / ACI 318-19 checks for slab on grade.
    """
    size, spacing, cover = _mat_params(p)

    if cover < 3.0:
        log.warn(
            f"Cover {cover:g} in < 3 in — SOG is cast against earth"
            f" (ACI 318-19 Table 20.6.1.3.1 requires 3 in)",
            detail="ACI 318-19 Table 20.6.1.3.1",
            source="Validator",
        )
    else:
        log.ok(
            f"{size}@{spacing:g}oc, {cover:g}\" cover  [ACI 318-19 §26.4.1 / Table 20.6.1.3.1]",
            detail="ACI 318-19 §26.4.1 / Table 20.6.1.3.1",
            source="Validator",
        )

    if p.slab_thickness_in < 4.0:
        log.warn(
            f"Slab thickness {p.slab_thickness_in} in < 4 in — verify design",
            detail="ACI 360R-10: minimum practical SOG thickness is 4 in",
            source="Validator",
        )
    else:
        log.ok(
            f"Slab thickness {p.slab_thickness_in} in  [ACI 360R-10]",
            detail="ACI 360R-10 slab on grade", source="Validator",
        )

    max_sp = min(3 * p.slab_thickness_in, 18.0)
    if spacing > max_sp:
        log.warn(
            f"Spacing {spacing:g} in > min(3t, 18) = {max_sp:g} in  [ACI 318-19 §24.4.3.3]",
            detail="temperature/shrinkage max spacing",
            source="Validator",
        )

    return []
