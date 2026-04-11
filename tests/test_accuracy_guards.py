from __future__ import annotations

from collections import Counter

from src.rebar_calculator import (
    calculate_bar_quantity,
    generate_bar_list_entry,
    generate_full_barlist,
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
