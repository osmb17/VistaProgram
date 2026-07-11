"""
Tests for the DRAFT Catch Basin / Rectangular Utility Vault template.

These lock the DRAFT's contract, not final accuracy (conventions are pending
Dane — VistaProgram docs/DANE_QUESTIONS.md A1–A11):

  - member decomposition: floor mats T&B EW (U), wall verticals EF (L w/ foot),
    wall horizontals EF wrapping corners (U, long + short)
  - candidate formulas as coded (extent/spacing + 1, two layers)
  - EVERY row is review-flagged with its question id — the draft must never
    emit a confident row
  - shop extras (standees/spreaders/drain/trim) are NOT emitted
  - rows pass the bend-dimension gate (Type 2 uses only A/B/G)
  - lengths that already match Dane's Yara barlist exactly stay locked:
    floor transverse 11'-0", short-wall horizontals 14'-0"

No API calls — pure deterministic, fast.
"""

from __future__ import annotations


class _Log:
    def __getattr__(self, _n):
        return lambda *a, **k: None


def _yara_bars():
    from vistadetail.engine.calculator import generate_barlist
    from vistadetail.engine.templates import TEMPLATE_REGISTRY

    t = TEMPLATE_REGISTRY["Catch Basin (Draft)"]
    params = {f.name: f.default for f in t.inputs}  # defaults ARE the Yara job
    return generate_barlist(t, params, _Log(), call_ai=False)


def test_registered_as_draft():
    from vistadetail.engine.templates import TEMPLATE_REGISTRY

    t = TEMPLATE_REGISTRY["Catch Basin (Draft)"]
    assert t.version.endswith("draft")
    assert "DRAFT" in t.description


def test_member_decomposition_and_candidate_formulas():
    bars = _yara_bars()
    by_rule = {b.source_rule: b for b in bars}

    # Yara defaults: 13'-2" x 7'-0" x 4'-9", floor #8@10, vert #8@10, horiz #6@12.
    ft = by_rule["rule_cb_floor_mat_transverse"]
    assert (ft.qty, ft.size, ft.shape, ft.bend_type) == (32, "#8", "U", "2")
    assert ft.length_ft_in == "11'-0\""      # matches Dane's sheet exactly

    fl = by_rule["rule_cb_floor_mat_longitudinal"]
    assert (fl.qty, fl.size) == (18, "#8")

    wv = by_rule["rule_cb_wall_verticals"]
    assert (wv.qty, wv.size, wv.shape) == (100, "#8", "L")
    assert wv.leg_a_in == 18.0 and wv.leg_b_in == 57.0

    horiz = [b for b in bars if b.source_rule == "rule_cb_wall_horizontals"]
    assert len(horiz) == 2
    short = next(b for b in horiz if "short" in b.notes)
    assert short.length_ft_in == "14'-0\""   # matches Dane's sheet exactly
    assert all(b.qty == 20 and b.size == "#6" for b in horiz)


def test_every_row_is_review_flagged_with_question_id():
    for b in _yara_bars():
        assert b.review_flag, f"draft row without review flag: {b.notes}"
        assert "DRAFT" in b.review_flag
        assert "(A" in b.review_flag, "flag must cite its DANE_QUESTIONS id"


def test_shop_extras_not_emitted():
    notes = " ".join(b.notes.lower() for b in _yara_bars())
    for forbidden in ("standee", "spreader", "drain support", "opening trim"):
        assert forbidden not in notes


def test_rows_pass_bend_dim_gate():
    # Type 2 rows populate only A/B/G — the gate must add nothing beyond the
    # draft flag (i.e. no "bend-dim mismatch" reasons).
    for b in _yara_bars():
        assert "bend-dim mismatch" not in (b.review_flag or ""), b.review_flag


def test_marks_follow_size_series():
    bars = _yara_bars()
    for b in bars:
        if b.size == "#8":
            assert b.mark.startswith("8")
        if b.size == "#6":
            assert b.mark.startswith("6")


def test_geometry_validation_does_not_crash_on_thin_box():
    from vistadetail.engine.calculator import generate_barlist
    from vistadetail.engine.templates import TEMPLATE_REGISTRY

    t = TEMPLATE_REGISTRY["Catch Basin (Draft)"]
    params = {f.name: f.default for f in t.inputs}
    params["outside_width_ft"] = 3.0        # 36" wide with 2x18" walls -> 0 interior
    bars = generate_barlist(t, params, _Log(), call_ai=False)
    assert bars  # still produces (flagged) rows; validation warns, never crashes
