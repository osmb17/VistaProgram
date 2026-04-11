from __future__ import annotations

from collections import Counter

from src.rebar_calculator import (
    calculate_bar_quantity,
    generate_bar_list_entry,
    generate_full_barlist,
    _is_non_rebar_hardware_callout,
    _extract_zone_length_inches,
    _extract_below_first_inches,
)


def test_large_real_quantities_are_not_clamped() -> None:
    assert calculate_bar_quantity(2070 * 12, 12) == 2071


def test_exact_multiple_spacing_includes_both_end_bars() -> None:
    assert calculate_bar_quantity((43 * 12) + 4, 10) == 53


def test_missing_bar_size_is_preserved_as_blank() -> None:
    entry = generate_bar_list_entry(
        structure_ref="S1",
        structure_label="Pad",
        dimensions={"length": "10-0", "width": "5-0"},
        rebar_callout={
            "bar_type": "fixed_qty",
            "bar_size": None,
            "quantity": 4,
            "spacing": "12in",
            "spacing_direction": "longitudinal",
            "location": "mat",
        },
    )

    assert entry is not None
    assert entry["bars"][0]["bar_size"] == ""


def test_row_id_only_marks_do_not_trigger_marked_barlist_drop() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "S1",
                "structure_label": "Pad",
                "dimensions": {"length": "10-0", "width": "5-0"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 172,
                        "bar_marks": ["0003"],
                        "location": "mat",
                        "spacing": "12in",
                        "spacing_direction": "longitudinal",
                        "evidence_text": "0003 | 5 | 5 | 32-11 | 172 | BURY BARS",
                    },
                    {
                        "bar_type": "grid",
                        "bar_size": "#4",
                        "quantity": None,
                        "location": "top mat",
                        "spacing": "12in",
                        "spacing_direction": "each way",
                        "evidence_text": "#4 @ 12in EW",
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert any(bar.get("location") == "top mat" for bar in bars)


def test_linear_run_encasement_keeps_large_fixed_quantity() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "ENC-1",
                "structure_label": "Pipe Encasement",
                "dimensions": {
                    "length": "2070-0",
                    "width": "4-6",
                    "thickness": "6-6",
                },
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 2484,
                        "spacing": "10in",
                        "spacing_direction": "transverse",
                        "location": "encasement transverse",
                        "notes": "Pipe encasement along 2070 LF total run",
                        "evidence_text": "ENCASING REINF RUNNING FOR 2070FT total run",
                    }
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert any(
        bar.get("location") == "encasement transverse"
        and bar.get("quantity") == 2484
        for bar in bars
    )
    assert any(
        bar.get("location") == "encasement transverse"
        and bar.get("length") == "20-0"
        for bar in bars
    )


def test_detail_reference_number_is_not_promoted_to_quantity() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "5/S101",
                "structure_label": "Outdoor Walk-In Freezer - Concrete Base and Slab for Equipment",
                "dimensions": {
                    "length": "24-8.25",
                    "width": "43-4",
                    "thickness": "6in",
                },
                "rebar_callouts": [
                    {
                        "bar_type": "grid",
                        "bar_size": "#4",
                        "quantity": None,
                        "spacing": "10in",
                        "spacing_direction": "each way",
                        "location": "top mat",
                        "notes": "top mat with standard hooks, #4 @ 10in each way top & bottom TYP UNO per Detail 5",
                        "evidence_text": '#4 @ 10" EACH WAY TOP & BOT TYP UNO',
                    },
                    {
                        "bar_type": "grid",
                        "bar_size": "#4",
                        "quantity": None,
                        "spacing": "10in",
                        "spacing_direction": "each way",
                        "location": "bottom mat",
                        "notes": "bottom mat straight bars, #4 @ 10in each way top & bottom TYP UNO per Detail 5",
                        "evidence_text": '#4 @ 10" EACH WAY TOP & BOT TYP UNO',
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    qty_size_counter = Counter()
    for entry in barlist:
        for bar in entry.get("bars", []):
            qty_size_counter[(int(bar["quantity"]), str(bar["bar_size"]))] += 1

    assert qty_size_counter[(53, "#4")] == 2
    assert qty_size_counter[(30, "#4")] == 2
    assert qty_size_counter[(5, "#4")] == 0


def test_embedded_qty_size_token_recovers_misparsed_bar_size() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "RBP-1",
                "structure_label": "Drilled Pier Footing",
                "dimensions": {
                    "length": "7-4",
                    "width": "7-4",
                    "thickness": "11-0",
                },
                "rebar_callouts": [
                    {
                        "bar_type": "grid",
                        "bar_size": "#8",
                        "quantity": None,
                        "spacing": None,
                        "spacing_direction": "vertical",
                        "location": "vertical longitudinal",
                        "notes": "vertical rebar #8#4 typical, full pier depth 11ft",
                        "evidence_text": "VERTICAL REBAR #8#4 (TYP.)",
                    }
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert any(
        bar.get("quantity") == 8 and bar.get("bar_size") == "#4"
        for bar in bars
    )


def test_fixed_qty_rows_with_distinct_marks_are_not_silently_deduped() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "S1",
                "structure_label": "Test",
                "dimensions": {"length": "10-0", "width": "5-0", "thickness": "1-0"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 2,
                        "spacing_direction": "vertical",
                        "location": "wall vertical",
                        "bar_marks": ["500"],
                        "dim_b": "7-0",
                        "cut_length_raw": "7-0",
                        "cut_length_final": "7-0",
                        "evidence_text": "2 #5 verts mk500",
                    },
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 2,
                        "spacing_direction": "vertical",
                        "location": "wall vertical",
                        "bar_marks": ["501"],
                        "dim_b": "8-0",
                        "cut_length_raw": "8-0",
                        "cut_length_final": "8-0",
                        "evidence_text": "2 #5 verts mk501",
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert len(bars) == 2
    assert {str(bar.get("bar_mark")) for bar in bars} == {"500", "501"}
    assert {str(bar.get("length")) for bar in bars} == {"7-0", "8-0"}


def test_mark_propagation_does_not_cross_spacing_direction() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "S1",
                "structure_label": "Test",
                "dimensions": {"length": "10-0", "width": "5-0", "thickness": "1-0"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 4,
                        "spacing": "12in",
                        "spacing_direction": "longitudinal",
                        "location": "double mat",
                        "bar_marks": ["400"],
                        "dim_b": "10-0",
                        "cut_length_raw": "10-0",
                        "cut_length_final": "10-0",
                        "evidence_text": "4 #5 long mk400",
                    },
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 4,
                        "spacing": "12in",
                        "spacing_direction": "transverse",
                        "location": "double mat",
                        "bar_marks": [],
                        "dim_b": "5-0",
                        "cut_length_raw": "5-0",
                        "cut_length_final": "5-0",
                        "evidence_text": "4 #5 trans",
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert len(bars) == 2
    longitudinal = next(bar for bar in bars if str(bar.get("length")) == "10-0")
    transverse = next(bar for bar in bars if str(bar.get("length")) == "5-0")
    assert longitudinal.get("bar_mark") == "400"
    assert transverse.get("bar_mark") != "400"


def test_distinct_multi_spacing_grid_zones_are_preserved_without_marks() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "S1",
                "structure_label": "Test",
                "dimensions": {"length": "20-0", "width": "10-0", "thickness": "1-0"},
                "rebar_callouts": [
                    {
                        "bar_type": "grid",
                        "bar_size": "#5",
                        "quantity": None,
                        "spacing": "12in",
                        "spacing_direction": "longitudinal",
                        "location": "top mat",
                        "evidence_text": "#5 @12 top mat typical",
                    },
                    {
                        "bar_type": "grid",
                        "bar_size": "#5",
                        "quantity": None,
                        "spacing": "6in",
                        "spacing_direction": "longitudinal",
                        "location": "top mat",
                        "evidence_text": "#5 @6 top mat extra at edge",
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert len(bars) == 2
    assert {str(bar.get("spacing")) for bar in bars} == {"12in", "6in"}


def test_spiral_with_grout_and_seismic_hook_in_notes_is_not_hardware() -> None:
    # Regression guard: spiral callouts mention "seismic hooks" and "grout" in their
    # notes as construction details.  These should NOT trigger the hardware check —
    # only calls where the *location* field names hardware should be dropped.
    spiral = {
        "bar_size": "#4",
        "quantity": 1,
        "location": "spiral",
        "notes": (
            "Continuous spiral #4 @ 3\" spacing, Ø2'-0\" spiral, "
            "135° seismic hooks at end of spiral, 2\" grout top and bottom"
        ),
        "evidence_text": "Ø2'-0\" SPIRAL #4, 135° SEISMIC HOOKS AT END OF SPIRAL",
    }
    assert not _is_non_rebar_hardware_callout(spiral)


def test_anchor_rod_callout_is_hardware() -> None:
    # Anchor rods must still be dropped regardless of whether seismic/grout
    # tokens appear in the notes.
    anchor = {
        "bar_size": "Ø1 1/4\" x 36\"",
        "quantity": 8,
        "location": "anchor rods",
        "notes": "HVY HEX NUTS, FLAT WASHERS, LOCK WASHER",
        "evidence_text": "EIGHT Ø1 1/4\" x 36\" ANCHOR RODS",
    }
    assert _is_non_rebar_hardware_callout(anchor)


def test_seismic_hook_location_is_hardware() -> None:
    # A callout whose *location* is "seismic hooks at end of spiral" is a false
    # bar row that the LLM produced from the hook annotation; drop it.
    seismic_hook_row = {
        "bar_size": "#5",
        "quantity": 13,
        "location": "seismic hooks at end of spiral",
        "notes": "13 #5 seismic hook bars at the spiral ends",
    }
    assert _is_non_rebar_hardware_callout(seismic_hook_row)


def test_below_first_notes_do_not_cap_zone_length() -> None:
    # "below first 6in" describes a REMAINDER zone, not a top-zone cap.
    # _extract_zone_length_inches must return 0 so the count_dim is not
    # incorrectly clamped to 6 inches.
    notes = (
        "Hoops at 12in spacing for remaining depth below first 6in; "
        "3ft hole diameter minus 6in cover = 30in OD; 3ft minimum lap"
    )
    assert _extract_zone_length_inches(notes) == 0


def test_within_first_notes_do_cap_zone_length() -> None:
    # "within first 6in" describes a TOP seismic zone and SHOULD cap count_dim.
    notes = "Hoops at 3in spacing within first 6in seismic zone"
    assert _extract_zone_length_inches(notes) == 6


def test_extract_below_first_returns_zone_depth() -> None:
    # _extract_below_first_inches must return 6 so the caller subtracts it
    # from the full cage depth to get the remainder zone length.
    notes = (
        "Hoops at 12in spacing for remaining depth below first 6in; "
        "3ft hole diameter minus 6in cover = 30in OD"
    )
    assert _extract_below_first_inches(notes) == 6


def test_cage_multi_zone_hoops_merge_to_correct_total() -> None:
    # Guard: two-zone cage hoop callouts (tight seismic zone + main zone)
    # must merge to the correct total quantity using the shared-boundary formula.
    # Top zone:  #5 @3in within first 6in  → qty = 3
    # Main zone: #5 @12in below first 6in  → qty = 6 (remaining 66in of 72in depth)
    # Merged: 3 + 6 - 1 (shared boundary at 6in) = 8
    extracted = {
        "structures": [
            {
                "structure_ref": "CAGE-1",
                "structure_label": "Drilled Pile Cage",
                "dimensions": {
                    "length": "3-0",
                    "width": "3-0",
                    "thickness": "6-0",
                },
                "rebar_callouts": [
                    {
                        "bar_type": "grid",
                        "bar_size": "#5",
                        "quantity": None,
                        "spacing": "3in",
                        "spacing_direction": "vertical",
                        "location": "cage hoop",
                        "notes": "Hoops at 3in spacing within first 6in seismic zone",
                    },
                    {
                        "bar_type": "grid",
                        "bar_size": "#5",
                        "quantity": None,
                        "spacing": "12in",
                        "spacing_direction": "vertical",
                        "location": "cage hoop",
                        "notes": (
                            "Hoops at 12in spacing for remaining depth below first 6in; "
                            "3ft hole diameter minus 6in cover = 30in OD; 3ft minimum lap"
                        ),
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]
    hoop_bars = [b for b in bars if "hoop" in str(b.get("location") or "").lower()]

    # Merged result: single row with qty=8
    assert len(hoop_bars) == 1, f"Expected 1 merged hoop row, got {len(hoop_bars)}: {hoop_bars}"
    assert hoop_bars[0]["quantity"] == 8, f"Expected qty=8, got {hoop_bars[0]['quantity']}"
