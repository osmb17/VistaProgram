"""Inlet read: type / height / count trust rules, grouping, page finding, model call (synthetic only)."""
from __future__ import annotations

import pytest

from src import inlet_read as ir


def _d(text, verbatim=None):
    return {"value_text": text, "verbatim": verbatim if verbatim is not None else f"H = {text}"}


def _e(v, verbatim):
    return {"value": v, "verbatim": verbatim}


def _inlet(**kw):
    s = {"mark": "DI-1", "inlet_type": {"value": "G1", "verbatim": "TYPE G1 INLET"},
         "height": {**_d("4'-6\""), "how": "printed"}, "top_elev_ft": None, "flowline_elev_ft": None,
         "wall_thickness": None, "box_length": None, "grate_type": None}
    s.update(kw)
    return s


# ── type ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("verbatim", ["TYPE G1 INLET", "Inlet Type G-1", "G 1 inlet per D72B"])
def test_a_quoted_supported_type_is_observed(verbatim):
    c = ir.classify_inlet(_inlet(inlet_type={"value": "G1", "verbatim": verbatim}))
    assert c["inlet_type"] == "G1" and c["supported"]


def test_a_type_whose_quote_does_not_name_it_is_dropped():
    c = ir.classify_inlet(_inlet(inlet_type={"value": "G1", "verbatim": "DRAINAGE INLET"}))
    assert c["inlet_type"] is None and not c["supported"]


def test_g10_in_the_quote_is_not_g1():
    assert ir.classify_inlet(_inlet(inlet_type={"value": "G1", "verbatim": "TYPE G10"}))["inlet_type"] is None


@pytest.mark.parametrize("t", ["G2", "GT1", "GO", "OS"])
def test_a_type_without_a_routed_calculator_is_listed_not_solved(t):
    c = ir.classify_inlet(_inlet(inlet_type={"value": t, "verbatim": f"TYPE {t} INLET"}))
    assert c["inlet_type"] == t and not c["supported"]


# ── height ───────────────────────────────────────────────────────────────

def test_a_printed_height_is_observed_and_read_by_the_code():
    h = ir.classify_inlet(_inlet())["height"]
    assert h["value_in"] == 54.0 and h["class"] == "OBSERVED" and "4'-6\"" in h["evidence"]


def test_a_height_not_in_its_quote_is_dropped():
    h = ir.classify_inlet(_inlet(height={"value_text": "4'-6\"", "verbatim": "see profile", "how": "printed"}))["height"]
    assert h["value_in"] is None and h["class"] is None


def test_a_height_text_that_is_not_one_dimension_is_dropped():
    h = ir.classify_inlet(_inlet(height={"value_text": "about 4 to 5 feet", "verbatim": "about 4 to 5 feet", "how": "printed"}))["height"]
    assert h["value_in"] is None


def test_height_from_elevations_is_derived_by_the_code_and_named():
    c = ir.classify_inlet(_inlet(height=None, top_elev_ft=_e(105.5, "TG 105.50"), flowline_elev_ft=_e(101.0, "FL 101.00")))
    h = c["height"]
    assert h["value_in"] == 54.0 and h["class"] == "DERIVED"
    assert h["breakdown"] == {"top_ft": 105.5, "flowline_ft": 101.0}


def test_a_model_computed_height_is_never_trusted_as_printed():
    c = ir.classify_inlet(_inlet(height={**_d("4'-6\""), "how": "computed_from_elevations"}))
    assert c["height"]["class"] is None        # no elevations quoted: nothing to derive from


def test_elevations_whose_quotes_fail_give_no_height():
    c = ir.classify_inlet(_inlet(height=None, top_elev_ft=_e(105.5, "see plan"), flowline_elev_ft=_e(101.0, "FL 101.00")))
    assert c["height"]["value_in"] is None


def test_flowline_above_top_is_not_a_height():
    c = ir.classify_inlet(_inlet(height=None, top_elev_ft=_e(101.0, "TG 101.00"), flowline_elev_ft=_e(105.5, "FL 105.50")))
    assert c["height"]["value_in"] is None


def test_printed_height_and_elevations_that_disagree_conflict():
    c = ir.classify_inlet(_inlet(top_elev_ft=_e(106.0, "TG 106.00"), flowline_elev_ft=_e(101.0, "FL 101.00")))
    assert c["height"]["class"] == "CONFLICT" and c["height"]["value_in"] is None


# ── G4 / G6 extras ───────────────────────────────────────────────────────

def test_g6_extras_are_read_from_their_quotes():
    c = ir.classify_inlet(_inlet(inlet_type={"value": "G6", "verbatim": "TYPE G6"},
                                 wall_thickness=_d("9\"", "T = 9\""), box_length=_d("4'-0\"", "L1 = 4'-0\""),
                                 grate_type={"value": "Type 24", "verbatim": "GRATE TYPE 24-12"}))
    assert (c["wall_thick_in"], c["box_length_in"], c["grate_type"]) == (9.0, 48.0, "Type 24")


def test_a_grate_type_not_in_its_quote_is_dropped():
    c = ir.classify_inlet(_inlet(grate_type={"value": "Type 24", "verbatim": "GRATE PER PLAN"}))
    assert c["grate_type"] is None


# ── grouping into structures ─────────────────────────────────────────────

def _c(mark, **kw):
    return ir.classify_inlet(_inlet(mark=mark, **kw))


def test_identical_inlets_become_one_structure_with_a_counted_count():
    structs = ir.inlet_structures([_c("DI-1"), _c("DI-2"), _c("DI-3")], page=2)
    assert len(structs) == 1
    p = structs[0]["caltrans_params"]
    assert (p["plan_code"], p["inlet_type"], p["H_ft"], p["h_trust"]) == ("G_INLET", "G1", 4.5, "OBSERVED")
    assert (p["structure_count"], p["count_trust"]) == (3, "INFERRED")
    assert structs[0]["page_number"] == 2 and "DI-1" in structs[0]["structure_ref"]


def test_different_heights_are_different_structures():
    structs = ir.inlet_structures([_c("DI-1"), _c("DI-2", height={**_d("5'-0\""), "how": "printed"})], page=1)
    assert sorted(s["caltrans_params"]["H_ft"] for s in structs) == [4.5, 5.0]


def test_a_derived_height_stays_derived_on_the_structure():
    c = _c("DI-1", height=None, top_elev_ft=_e(105.5, "TG 105.50"), flowline_elev_ft=_e(101.0, "FL 101.00"))
    p = ir.inlet_structures([c], page=1)[0]["caltrans_params"]
    assert p["h_trust"] == "DERIVED" and "105.5" in p["h_evidence"]


def test_unsupported_missing_height_and_conflicts_make_no_structure():
    cs = [_c("A", inlet_type={"value": "GT1", "verbatim": "TYPE GT1"}), _c("B", height=None),
          _c("C", top_elev_ft=_e(106.0, "TG 106.00"), flowline_elev_ft=_e(101.0, "FL 101.00"))]
    assert ir.inlet_structures(cs, page=1) == []
    assert len(ir.unsolved_notes(cs)) == 3


def test_a_g6_missing_an_extra_makes_no_structure():
    c = _c("A", inlet_type={"value": "G6", "verbatim": "TYPE G6"}, wall_thickness=_d("9\"", "T = 9\""))
    assert ir.inlet_structures([c], page=1) == [] and "box length" in ir.unsolved_notes([c])[0]


def test_two_readings_of_one_mark_that_differ_make_no_structure():
    cs = [_c("DI-1"), _c("DI-1", height={**_d("5'-0\""), "how": "printed"})]
    assert ir.inlet_structures(cs, page=1) == [] and "DI-1" in ir.unsolved_notes(cs)[0]


# ── page finding ─────────────────────────────────────────────────────────

def _words(*texts):
    return [{"text": t, "bbox": [100 + 60 * i, 100, 150 + 60 * i, 120]} for i, t in enumerate(texts)]


def test_find_inlet_pages_ranks_by_hits():
    pages = {1: _words("GENERAL", "NOTES"), 2: _words("TYPE", "G1", "INLET"),
             3: _words("DRAINAGE", "INLET", "SCHEDULE", "TYPE", "G1", "INLET", "D72B")}
    assert ir.find_inlet_pages(pages) == [3, 2]


def test_inlet_alone_is_not_enough():
    assert ir.find_inlet_pages({1: _words("INLET", "PROTECTION")}) == []


# ── model call ───────────────────────────────────────────────────────────

class _Block:
    def __init__(self, type, **kw):
        self.type = type
        self.__dict__.update(kw)


class _Resp:
    def __init__(self, content, stop_reason="tool_use"):
        self.content, self.stop_reason = content, stop_reason
        self.usage = type("U", (), {"input_tokens": 900, "output_tokens": 100})()


class _Client:
    def __init__(self, reply=None, raises=None):
        self.reply, self.raises, self.calls, self.messages = reply, raises, [], self

    def create(self, **kw):
        self.calls.append(kw)
        if self.raises:
            raise self.raises
        return self.reply


def _page(tmp_path):
    from PIL import Image
    p = tmp_path / "p1.png"
    Image.new("RGB", (1000, 800), "white").save(p)
    return {1: p}, {1: _words("DRAINAGE", "INLET", "SCHEDULE", "TYPE", "G1", "INLET")}


_READ = {"inlets": [_inlet(), _inlet(mark="DI-2")], "missing": []}


def test_read_inlets_returns_structures_and_counts_usage(tmp_path):
    imgs, words = _page(tmp_path)
    client, usage = _Client(_Resp([_Block("tool_use", name="inlet_data", input=_READ)])), []
    out = ir.read_inlets(client, "claude-x", imgs, words, tmp_path / "debug", on_usage=usage.append)
    assert len(out["structures"]) == 1 and out["structures"][0]["caltrans_params"]["structure_count"] == 2
    assert usage and client.calls[0]["tool_choice"] == {"type": "auto"}
    assert (tmp_path / "debug" / "calls").exists()


@pytest.mark.parametrize("reply", [_Resp([_Block("text", text="two G1 inlets")]),
                                   _Resp([_Block("tool_use", name="inlet_data", input={"inlets": "none"})]),
                                   _Resp([_Block("tool_use", name="inlet_data", input=_READ)], stop_reason="max_tokens")])
def test_a_bad_or_truncated_reply_reads_nothing(tmp_path, reply):
    imgs, words = _page(tmp_path)
    assert ir.read_inlets(_Client(reply), "claude-x", imgs, words, None)["structures"] == []


def test_an_api_error_or_no_inlet_page_reads_nothing(tmp_path):
    imgs, words = _page(tmp_path)
    assert ir.read_inlets(_Client(raises=RuntimeError("x")), "m", imgs, words, None)["structures"] == []
    c = _Client(_Resp([]))
    assert ir.read_inlets(c, "m", imgs, {1: _words("GENERAL", "NOTES")}, None)["structures"] == [] and c.calls == []


# ── review fixes ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,verbatim", [("4'", "H = 4'-6\""), ("4'-6\"", "H = 14'-6\""), ("6\"", "T = 16\""),
                                           ("4'-6", "H = 4'-6 1/2\""), ("4'-6\"", "H = 4'-6\".5")])
def test_a_value_that_is_only_part_of_the_quoted_dimension_is_dropped(text, verbatim):
    h = ir.classify_inlet(_inlet(height={"value_text": text, "verbatim": verbatim, "how": "printed"}))["height"]
    assert h["value_in"] is None


@pytest.mark.parametrize("text,verbatim,inches", [("4'-6\"", "H=4'-6\" MIN", 54.0), ("4'-6\"", "4'-6\" x 3'-0\"", 54.0),
                                                  ("4'-6", "H = 4'-6\"", 54.0), ("54\"", "H 54\"", 54.0)])
def test_a_whole_quoted_dimension_is_kept(text, verbatim, inches):
    h = ir.classify_inlet(_inlet(height={"value_text": text, "verbatim": verbatim, "how": "printed"}))["height"]
    assert h["value_in"] == inches


@pytest.mark.parametrize("text", ["1'-6\"", "13'-0\""])
def test_a_height_outside_the_calculator_range_is_listed_not_solved(text):
    c = _c("DI-1", height={**_d(text), "how": "printed"})
    assert ir.inlet_structures([c], page=1) == [] and "range" in ir.unsolved_notes([c])[0]


def test_a_fixed_box_inlet_over_the_standard_height_is_held_not_released():
    p = ir.inlet_structures([_c("DI-1", height={**_d("8'-0\""), "how": "printed"})], page=1)[0]["caltrans_params"]
    assert p["h_trust"] == "REVIEW" and "6'-6\"" in p["h_evidence"]


def test_marks_compare_without_case_or_spacing():
    structs = ir.inlet_structures([_c("DI-1"), _c("di - 1")], page=1)
    assert structs[0]["caltrans_params"]["structure_count"] == 1


def test_a_mark_read_once_well_and_once_unreadably_is_not_solved():
    cs = [_c("DI-1"), _c("DI-1", height=None)]
    assert ir.inlet_structures(cs, page=1) == [] and any("DI-1" in n and "twice" in n for n in ir.unsolved_notes(cs))


def test_every_inlet_page_is_read_best_first(tmp_path):
    # Was "other inlet pages are named as not read" (one sheet per job). Every inlet page is
    # read now; the page cap and its note are in tests/test_inlet_multipage.py.
    imgs, words = _page(tmp_path)
    imgs[2], words[2] = imgs[1], _words("TYPE", "G3", "INLET")
    client = _Client(_Resp([_Block("tool_use", name="inlet_data", input=_READ)]))
    out = ir.read_inlets(client, "m", imgs, words, None)
    assert len(client.calls) == 2 and out["pages"] == [1, 2]
    assert not any("not read" in n for n in out["notes"])


@pytest.mark.parametrize("text,inches", [("4'-6\"", 54.0), ("4'-6", 54.0), ("4' 6 1/2\"", 54.5), ("4'", 48.0), ("54\"", 54.0),
                                          ("6 1/2\"", 6.5), ("4.5'", 54.0), ("4'-6.5\"", 54.5)])
def test_one_dimension_is_parsed_exactly(text, inches):
    assert ir.one_dimension_in(text) == inches


@pytest.mark.parametrize("text", ["about 4 to 5 feet", "4'-6\" x 3'-0\"", "4", "", "4'-6\" MIN", "1/0\""])
def test_anything_else_is_not_one_dimension(text):
    assert ir.one_dimension_in(text) is None


@pytest.mark.parametrize("text,inches", [("5ft-0in", 60.0), ("4ft-6in", 54.0), ("5 ft 6 in", 66.0), ("5ft", 60.0), ("66in", 66.0),
                                          ("4 FT - 6 IN", 54.0), ("6ft-6 1/2in", 78.5), ("4.5ft", 54.0), ("5 feet 6 inches", 66.0)])
def test_dimensions_written_with_ft_and_in_are_parsed(text, inches):
    assert ir.one_dimension_in(text) == inches


@pytest.mark.parametrize("text", ["5ft-0", "5ft 6in wide", "ft", "5in-6ft", "5ftin"])
def test_malformed_ft_in_text_is_not_one_dimension(text):
    assert ir.one_dimension_in(text) is None


def test_a_height_printed_with_ft_and_in_is_observed():
    h = ir.classify_inlet(_inlet(height={"value_text": "5ft-0in", "verbatim": "H= 5ft-0in", "how": "printed"}))["height"]
    assert h["value_in"] == 60.0 and h["class"] == "OBSERVED"


def test_ft_in_value_that_is_part_of_a_longer_one_is_dropped():
    h = ir.classify_inlet(_inlet(height={"value_text": "5ft-0in", "verbatim": "H= 15ft-0in", "how": "printed"}))["height"]
    assert h["value_in"] is None
