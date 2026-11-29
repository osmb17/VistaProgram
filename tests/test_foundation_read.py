"""Foundation read: pile count / pile length trust rules, page finding, model call, attach.

Synthetic values only.
"""
from __future__ import annotations

import pytest

from src import foundation_read as fr


def _v(value, verbatim):
    return {"value": value, "verbatim": verbatim}


def _support(**kw):
    s = {"location": "PIER 1", "pile_type": '24" DIA CIDH',
         "pile_count": {"value": None, "verbatim": "", "how": "not_found"},
         "cutoff_elev_ft": None, "specified_tip_elev_ft": None, "design_tip_elev_ft": None,
         "pile_length_ft": None}
    s.update(kw)
    return s


# ── quote_holds ──────────────────────────────────────────────────────────

def test_quote_holds_signed_decimal():
    assert fr.quote_holds(55.0, "+55.0")
    assert fr.quote_holds(310.0, "310.0 (a)")
    assert fr.quote_holds(30, "CIDH 24\"X30'")


def test_quote_fails_without_the_value():
    assert not fr.quote_holds(55.0, "see table")
    assert not fr.quote_holds(55.0, "")
    assert not fr.quote_holds(55.0, None)


def test_quote_sign_must_match():
    assert not fr.quote_holds(-12.5, "12.5")
    assert fr.quote_holds(-12.5, "EL -12.5")
    assert fr.quote_holds(-12.5, "EL −12.5")


def test_quote_reads_circled_numbers():
    assert fr.quote_holds(6, "①–⑥ PILE ROWS")


# ── diameter ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", ['24" DIA CIDH', "CIDH 24 in", "2'-0\" CISS", 'CIDH 24"X30\''])
def test_diameter_formats(text):
    assert fr.classify_support(_support(pile_type=text))["diameter_in"] == 24.0


def test_diameter_unreadable():
    assert fr.classify_support(_support(pile_type="CIDH"))["diameter_in"] is None


# ── count ────────────────────────────────────────────────────────────────

def test_printed_count_is_observed():
    c = fr.classify_support(_support(pile_count={"value": 4, "verbatim": "4 PILES", "how": "printed_in_table"}))
    assert c["count"]["value"] == 4 and c["count"]["class"] == "OBSERVED"
    assert "4 PILES" in c["count"]["evidence"]


def test_counted_symbols_are_inferred():
    c = fr.classify_support(_support(pile_count={"value": 4, "verbatim": "4 symbols", "how": "pile_symbols_counted_on_plan"}))
    assert c["count"] == {"value": 4, "class": "INFERRED", "evidence": c["count"]["evidence"]}


def test_printed_and_counted_disagree_is_conflict():
    c = fr.classify_support(_support(
        pile_count={"value": 10, "verbatim": "10 PILES", "how": "printed_note"},
        alt_counts=[{"value": 12, "verbatim": "12 rows", "how": "coordinate_rows_counted"}]))
    assert c["count"]["class"] == "CONFLICT" and c["count"]["value"] is None
    assert "10 PILES" in c["count"]["evidence"] and "12 rows" in c["count"]["evidence"]


def test_printed_and_counted_agree_is_observed():
    c = fr.classify_support(_support(
        pile_count={"value": 6, "verbatim": "6 PILES", "how": "printed_in_table"},
        alt_counts=[{"value": 6, "verbatim": "6 rows", "how": "coordinate_rows_counted"}]))
    assert c["count"]["value"] == 6 and c["count"]["class"] == "OBSERVED"


def test_count_not_found():
    c = fr.classify_support(_support())
    assert c["count"]["value"] is None and c["count"]["class"] is None


def test_count_quote_fails_is_dropped():
    c = fr.classify_support(_support(pile_count={"value": 4, "verbatim": "see plan", "how": "printed_note"}))
    assert c["count"]["value"] is None
    assert any("count" in m for m in c["missing"])


def test_counted_rows_quoted_as_a_range():
    c = fr.classify_support(_support(pile_count={"value": 6, "verbatim": "\u2464\u2013\u2469 EAST PILE ROWS",
                                                 "how": "coordinate_rows_counted"}))
    assert c["count"]["value"] == 6 and c["count"]["class"] == "INFERRED"


def test_a_range_does_not_support_a_printed_count():
    c = fr.classify_support(_support(pile_count={"value": 6, "verbatim": "PILES 5-10", "how": "printed_note"}))
    assert c["count"]["value"] is None


def test_a_range_that_does_not_add_up_fails():
    c = fr.classify_support(_support(pile_count={"value": 5, "verbatim": "8-14", "how": "coordinate_rows_counted"}))
    assert c["count"]["value"] is None


def test_count_must_be_whole_positive():
    c = fr.classify_support(_support(pile_count={"value": 0, "verbatim": "0", "how": "printed_note"}))
    assert c["count"]["value"] is None


# ── length ───────────────────────────────────────────────────────────────

def test_printed_length_is_observed():
    c = fr.classify_support(_support(pile_length_ft=_v(30, "CIDH 24\"X30'")))
    assert c["length_in"]["value"] == 360.0 and c["length_in"]["class"] == "OBSERVED"


def test_printed_length_wins_over_elevations_when_they_agree():
    c = fr.classify_support(_support(pile_length_ft=_v(30, "X30'"), cutoff_elev_ft=_v(55.0, "+55.0"),
                                     specified_tip_elev_ft=_v(25.0, "+25")))
    assert c["length_in"]["class"] == "OBSERVED" and c["length_in"]["value"] == 360.0


def test_printed_length_and_elevations_disagree_is_conflict():
    c = fr.classify_support(_support(pile_length_ft=_v(30, "X30'"), cutoff_elev_ft=_v(55.0, "+55.0"),
                                     specified_tip_elev_ft=_v(42.0, "+42")))
    assert c["length_in"]["class"] == "CONFLICT" and c["length_in"]["value"] is None


def test_derived_length_from_elevations():
    c = fr.classify_support(_support(cutoff_elev_ft=_v(55.0, "+55.0"), specified_tip_elev_ft=_v(25.0, "+25"),
                                     design_tip_elev_ft=_v(40.0, "+40")))
    L = c["length_in"]
    assert L["value"] == 360.0 and L["class"] == "DERIVED"
    assert L["breakdown"] == {"cutoff_ft": 55.0, "tip_ft": 25.0}


def test_cutoff_missing_leaves_length_unset():
    c = fr.classify_support(_support(specified_tip_elev_ft=_v(310.0, "310.0")))
    assert c["length_in"]["value"] is None and c["length_in"]["class"] is None
    assert any("cut-off" in m for m in c["missing"])


def test_design_tip_alone_is_not_used():
    c = fr.classify_support(_support(cutoff_elev_ft=_v(55.0, "+55.0"), design_tip_elev_ft=_v(25.0, "+25")))
    assert c["length_in"]["value"] is None


def test_tip_above_cutoff_is_not_a_length():
    c = fr.classify_support(_support(cutoff_elev_ft=_v(25.0, "+25"), specified_tip_elev_ft=_v(55.0, "+55")))
    assert c["length_in"]["value"] is None


def test_elevation_quote_fails_is_dropped():
    c = fr.classify_support(_support(cutoff_elev_ft=_v(55.0, "see table"), specified_tip_elev_ft=_v(25.0, "+25")))
    assert c["length_in"]["value"] is None


def test_schema_has_alt_counts_and_no_conflict_field():
    item = fr.SCHEMA["properties"]["supports"]["items"]["properties"]
    assert "alt_counts" in item and "conflict" not in item


# ── find_pile_pages / table_crop ─────────────────────────────────────────

def _words(*texts, x=500.0, y=400.0):
    out = []
    for i, t in enumerate(texts):
        out.append({"text": t, "bbox": [x + 60 * i, y, x + 60 * i + 50, y + 20]})
    return out


def test_find_pile_pages_ranks_by_hits():
    pages = {1: _words("GENERAL", "NOTES"),
             2: _words("24\"", "CIDH"),
             3: _words("PILE", "DATA", "TABLE", "SPECIFIED", "TIP", "ELEV.", "CUT-OFF")}
    assert fr.find_pile_pages(pages) == [3, 2]


def test_find_pile_pages_needs_consecutive_tokens():
    assert fr.find_pile_pages({1: _words("PILE", "CAP", "DATA")}) == []


def test_find_pile_pages_cut_off_two_tokens():
    assert fr.find_pile_pages({4: _words("CUT", "OFF", "ELEV")}) == [4]


def test_table_crop_margins():
    from PIL import Image
    img = Image.new("RGB", (1000, 800), "white")
    crop = fr.table_crop(img, _words("PILE", "DATA", x=500, y=400))
    assert crop is not None and crop.size == (800, 320)


def test_table_crop_clamps_to_page():
    from PIL import Image
    img = Image.new("RGB", (1000, 800), "white")
    crop = fr.table_crop(img, _words("PILE", "DATA", x=100, y=50))
    assert crop.size == (1000, 50 + 200)


def test_table_crop_no_heading():
    from PIL import Image
    assert fr.table_crop(Image.new("RGB", (1000, 800)), _words("PILE", "CAP")) is None


# ── model call ───────────────────────────────────────────────────────────

class _Block:
    def __init__(self, type, **kw):
        self.type = type
        self.__dict__.update(kw)


class _Usage:
    input_tokens = 1000
    output_tokens = 200


class _Resp:
    def __init__(self, content):
        self.content = content
        self.usage = _Usage()
        self.stop_reason = "tool_use"


class _FakeClient:
    def __init__(self, reply=None, raises=None):
        self.reply, self.raises, self.calls = reply, raises, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.raises:
            raise self.raises
        return self.reply


_READ = {"supports": [_support(location="PIER 2", pile_count={"value": 3, "verbatim": "3 PILES", "how": "printed_note"},
                               cutoff_elev_ft=_v(50.0, "+50.0"), specified_tip_elev_ft=_v(20.0, "+20.0"))],
         "missing": ["design tip not printed"]}


def _page(tmp_path):
    from PIL import Image
    p = tmp_path / "page_1.png"
    Image.new("RGB", (1000, 800), "white").save(p)
    return {1: p}, {1: _words("PILE", "DATA", "CIDH")}


def test_read_foundation_classifies_tool_reply(tmp_path):
    imgs, words = _page(tmp_path)
    client = _FakeClient(_Resp([_Block("tool_use", name="pile_data", input=_READ)]))
    usage = []
    out = fr.read_foundation(client, "claude-x", imgs, words, tmp_path / "debug", on_usage=usage.append)
    assert len(out) == 1 and out[0]["count"]["value"] == 3 and out[0]["length_in"]["class"] == "DERIVED"
    assert "read: design tip not printed" in out[0]["missing"]
    assert usage and usage[0]["input_tokens"] == 1000
    req = client.calls[0]
    assert req["tool_choice"] == {"type": "auto"}
    assert [b["type"] for b in req["messages"][0]["content"]].count("image") == 2
    calls = list((tmp_path / "debug" / "calls").iterdir())
    assert len(calls) == 1 and {"request.json", "response_parsed.json", "usage.json"} <= {f.name for f in calls[0].iterdir()}


def test_read_foundation_text_reply_reads_nothing(tmp_path):
    imgs, words = _page(tmp_path)
    client = _FakeClient(_Resp([_Block("text", text="The table shows 3 piles.")]))
    assert fr.read_foundation(client, "claude-x", imgs, words, None) == []


def test_read_foundation_client_error_reads_nothing(tmp_path):
    imgs, words = _page(tmp_path)
    client = _FakeClient(raises=RuntimeError("network"))
    assert fr.read_foundation(client, "claude-x", imgs, words, None) == []


def test_read_foundation_bad_shape_reads_nothing(tmp_path):
    imgs, words = _page(tmp_path)
    client = _FakeClient(_Resp([_Block("tool_use", name="pile_data", input={"supports": "none"})]))
    assert fr.read_foundation(client, "claude-x", imgs, words, None) == []


def test_read_foundation_no_pile_page_makes_no_call(tmp_path):
    imgs, _ = _page(tmp_path)
    client = _FakeClient(_Resp([]))
    assert fr.read_foundation(client, "claude-x", imgs, {1: _words("GENERAL", "NOTES")}, None) == []
    assert client.calls == []


def test_no_table_heading_sends_whole_page_only(tmp_path):
    imgs, _ = _page(tmp_path)
    client = _FakeClient(_Resp([_Block("tool_use", name="pile_data", input=_READ)]))
    fr.read_foundation(client, "claude-x", imgs, {1: _words("CIDH", "24\"")}, None)
    assert [b["type"] for b in client.calls[0]["messages"][0]["content"]].count("image") == 1


# ── attach_foundation ────────────────────────────────────────────────────

def _cage(ref, label=None, dia='2\'-0"'):
    return {"structure_label": label or f"Pile cage {ref}", "structure_ref": ref,
            "cage_params": {"archetype": "drilled_shaft_cage", "hole_diameter": {"verbatim": dia}}}


def _sup(loc, count=4, how="printed_in_table", length=None, cutoff=None, tip=None, pile='24" CIDH'):
    return fr.classify_support(_support(
        location=loc, pile_type=pile,
        pile_count={"value": count, "verbatim": f"{count} PILES", "how": how},
        pile_length_ft=_v(length, f"X{length}'") if length else None,
        cutoff_elev_ft=_v(cutoff, f"+{cutoff}") if cutoff else None,
        specified_tip_elev_ft=_v(tip, f"+{tip}") if tip else None))


def test_single_support_single_cage_attaches():
    s = fr.attach_foundation([_cage("C1")], [_sup("PIER 1", cutoff=50.0, tip=20.0)])
    f = s[0]["foundation"]
    assert f["count"]["value"] == 4 and f["count"]["class"] == "INFERRED"   # size-only match
    assert f["length_in"]["value"] == 360.0 and f["length_in"]["class"] == "DERIVED"
    assert f["supports"] == ["PIER 1"] and f["match"] == "pile_size"


def test_named_support_keeps_printed_count():
    s = fr.attach_foundation([_cage("C1", label="Pile cage at PIER 2")], [_sup("PIER 1"), _sup("PIER 2", count=3)])
    f = s[0]["foundation"]
    assert f["count"] == {"value": 3, "class": "OBSERVED", "evidence": f["count"]["evidence"]}
    assert f["match"] == "location" and f["supports"] == ["PIER 2"]


def test_two_abutments_typical_detail_counts_add():
    sups = [_sup("ABUT 1", how="pile_symbols_counted_on_plan"), _sup("ABUT 2", how="pile_symbols_counted_on_plan")]
    f = fr.attach_foundation([_cage("C1", label="Typical pile cage")], sups)[0]["foundation"]
    assert f["count"]["value"] == 8 and f["count"]["class"] == "INFERRED"
    assert f["supports"] == ["ABUT 1", "ABUT 2"]


def test_two_supports_different_tips_length_conflict():
    sups = [_sup("ABUT 1", cutoff=50.0, tip=20.0), _sup("ABUT 2", cutoff=50.0, tip=25.0)]
    f = fr.attach_foundation([_cage("C1")], sups)[0]["foundation"]
    assert f["length_in"]["class"] == "CONFLICT" and f["length_in"]["value"] is None
    assert f["count"]["value"] == 8


def test_one_support_missing_count_gives_no_total():
    sups = [_sup("ABUT 1"), fr.classify_support(_support(location="ABUT 2", pile_type='24" CIDH'))]
    f = fr.attach_foundation([_cage("C1")], sups)[0]["foundation"]
    assert f["count"]["value"] is None


def test_conflict_count_wins_over_others():
    bad = fr.classify_support(_support(location="ABUT 2", pile_type='24" CIDH',
                                       pile_count={"value": 4, "verbatim": "4 PILES", "how": "printed_note"},
                                       alt_counts=[{"value": 5, "verbatim": "5 rows", "how": "coordinate_rows_counted"}]))
    f = fr.attach_foundation([_cage("C1")], [_sup("ABUT 1"), bad])[0]["foundation"]
    assert f["count"]["class"] == "CONFLICT" and f["count"]["value"] is None


def test_diameter_mismatch_attaches_nothing():
    s = fr.attach_foundation([_cage("C1", dia='3\'-0"')], [_sup("PIER 1")])
    assert "foundation" not in s[0]


def test_cage_without_diameter_attaches_nothing():
    c = _cage("C1"); c["cage_params"]["hole_diameter"] = None
    assert "foundation" not in fr.attach_foundation([c], [_sup("PIER 1")])[0]


def test_one_support_two_cage_details_attaches_neither():
    s = fr.attach_foundation([_cage("C1"), _cage("C2")], [_sup("PIER 1")])
    assert all("foundation" not in c for c in s)


def test_named_support_on_two_cages_attaches_neither():
    s = fr.attach_foundation([_cage("C1", label="Cage PIER 1 top"), _cage("C2", label="Cage PIER 1 bottom")],
                             [_sup("PIER 1"), _sup("PIER 2")])
    assert all("foundation" not in c for c in s)


def test_support_attaches_once_per_job():
    used = set()
    first = fr.attach_foundation([_cage("C1")], [_sup("PIER 1")], used=used)
    second = fr.attach_foundation([_cage("C9")], [_sup("PIER 1")], used=used)
    assert "foundation" in first[0] and "foundation" not in second[0]


def test_only_eligible_cages_take_the_supports():
    table = _cage("T1", label="Pile data table")
    real = _cage("C1", label="Typical pile cage")
    s = fr.attach_foundation([table, real], [_sup("ABUT 1"), _sup("ABUT 2")],
                             eligible=lambda c: c["structure_ref"] == "C1")
    assert "foundation" not in s[0] and s[1]["foundation"]["count"]["value"] == 8


def test_two_buildable_cages_the_one_labelled_a_pile_takes_the_supports():
    section = _cage("S1", label="Abutment typical section")
    pile = _cage("C1", label='24" Dia CIDH concrete pile (abutment)')
    s = fr.attach_foundation([section, pile], [_sup("ABUT 1"), _sup("ABUT 2")])
    assert "foundation" not in s[0] and s[1]["foundation"]["count"]["value"] == 8
    assert "labelled as a pile" in s[1]["foundation"]["why"]


def test_two_cages_both_labelled_piles_attach_neither():
    s = fr.attach_foundation([_cage("C1", label="Pile cage A"), _cage("C2", label="Pile cage B")], [_sup("ABUT 1")])
    assert all("foundation" not in c for c in s)


def test_non_cage_structs_untouched():
    s = fr.attach_foundation([{"structure_label": "Footing", "dimensions": {}}], [_sup("PIER 1")])
    assert "foundation" not in s[0]



# ── final review fixes ───────────────────────────────────────────────────

def test_printed_and_derived_lengths_combine_without_error():
    printed = _sup("ABUT 1", length=30)
    derived = _sup("ABUT 2", cutoff=50.0, tip=20.0)
    f = fr.attach_foundation([_cage("C1")], [printed, derived])[0]["foundation"]
    assert f["length_in"]["value"] == 360.0 and f["length_in"]["class"] == "DERIVED"
    assert f["length_in"]["breakdown"]["cutoff_ft"] == 50.0
    dims = {"_provenance": {}, "_evidence": {}}
    s = _cage("C1"); s["foundation"] = f
    fr.apply_to_cage_dims(s, dims, {})
    assert dims["cage_depth_ft"] == 30.0 and dims["_provenance"]["cage_depth_ft"] == "UNRESOLVED"


def test_a_truncated_reply_reads_nothing(tmp_path):
    imgs, words = _page(tmp_path)
    r = _Resp([_Block("tool_use", name="pile_data", input=_READ)]); r.stop_reason = "max_tokens"
    assert fr.read_foundation(_FakeClient(r), "claude-x", imgs, words, None) == []


def test_a_support_count_equal_to_the_printed_total_is_held():
    read = {"supports": [_support(location="ABUT 1", pile_count={"value": 23, "verbatim": "23 PILES", "how": "printed_note"}),
                         _support(location="ABUT 2", pile_count={"value": 6, "verbatim": "6 PILES", "how": "printed_in_table"})],
            "total_piles_printed": _v(23, "23 PILES"), "missing": []}
    out = fr.classify_read(read)
    assert out[0]["count"]["class"] == "INFERRED" and "total" in out[0]["count"]["evidence"]
    assert out[1]["count"]["class"] == "OBSERVED"
