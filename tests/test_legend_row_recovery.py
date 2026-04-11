from __future__ import annotations

from src.bar_takeoff import (
    _build_legend_focus_boxes,
    _collect_candidate_word_lines,
    _extract_keyed_bar_specs,
    _merge_recovered_legend_rows,
    _normalize_recovered_legend_row,
    _recover_legend_rows_from_upstream,
    convert_barlist_to_records,
)
from src.rebar_calculator import generate_bar_list_entry, generate_full_barlist


def test_headwall_legend_recovery_adds_explicit_counted_rows() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "Headwall D89a Cal Trans Standard 2025",
                "structure_label": "Headwall D89a - 8ft long 36in Pipe",
                "element_type": "headwall",
                "dimensions": {
                    "length": "5-4",
                    "width": "1-4",
                    "thickness": "5-11",
                    "footing_extension": "1-0",
                },
                "rebar_callouts": [
                    {
                        "bar_size": "#5",
                        "quantity": None,
                        "spacing": "12in",
                        "spacing_direction": "vertical",
                        "location": "wall vertical",
                        "bar_type": "grid",
                        "bar_marks": [],
                        "evidence_text": '"c" BARS #5 @ 12, mk 500, 12 #4 Verts (7ft 6in) wall horz',
                        "dim_b": "5-11",
                        "cut_length_raw": "5-11",
                        "cut_length_final": "5-11",
                    },
                    {
                        "bar_size": "#4",
                        "quantity": 22,
                        "spacing": "12in",
                        "spacing_direction": "vertical",
                        "location": "wall horizontal",
                        "bar_type": "fixed_qty",
                        "bar_marks": [],
                        "evidence_text": "22#4 (7ft 6in) wall horz",
                        "dim_b": "7-6",
                    },
                    {
                        "bar_size": "#6",
                        "quantity": None,
                        "spacing": "8in",
                        "spacing_direction": "transverse",
                        "location": "footing transverse",
                        "bar_type": "grid",
                        "bar_marks": [],
                        "evidence_text": '"d" BARS #6 @ 8, 12 #6 @8oc (5ft)',
                        "dim_b": "5-0",
                    },
                    {
                        "bar_size": "#4",
                        "quantity": 14,
                        "spacing": "12in",
                        "spacing_direction": "longitudinal",
                        "location": "footing longitudinal",
                        "bar_type": "fixed_qty",
                        "bar_marks": [],
                        "evidence_text": "#4 @ 12, 14 #4 (7ft 6in)",
                        "dim_b": "7-6",
                    },
                    {
                        "bar_size": "#5",
                        "quantity": 3,
                        "spacing": None,
                        "spacing_direction": "vertical",
                        "location": "top of wall",
                        "bar_type": "fixed_qty",
                        "bar_marks": [],
                        "evidence_text": "#5, Tot 3 ALONG TOP OF WALL",
                        "dim_b": "8-0",
                    },
                ],
            }
        ]
    }
    upstream_structures = [
        {
            "element_label": "Headwall footing",
            "location_ref": "Typical Section, F=1ft, B=4ft, C=1ft 4in",
            "evidence_text": '14 #4 (7ft 6in), 12 #6 @8oc (5ft) "d" BARS, Const Jt',
        },
        {
            "element_label": "Headwall vertical wall",
            "location_ref": "Typical Section, H=6ft 11in",
            "evidence_text": '22#4 (7ft 6in) wall horz, 12 #4 Verts (7ft 6in), mk 500 "c" BARS',
        },
    ]
    page_map = {
        "cross_refs": [
            "Top table provides bar schedules ('c' BARS #5@12, 'd' BARS #6@8) referenced in section",
        ],
        "special_notations": [
            "mk 500 notation on 'c' BARS vertical reinforcement",
        ],
    }

    family_specs = _extract_keyed_bar_specs(page_map)
    recovered = _recover_legend_rows_from_upstream(extracted, upstream_structures, family_specs)
    normalized = []
    for idx, row in recovered:
        result = _normalize_recovered_legend_row(extracted, idx, row, "test")
        if result:
            normalized.append(result)
    augmented = _merge_recovered_legend_rows(extracted, normalized, page_number=1)

    callouts = augmented["structures"][0]["rebar_callouts"]
    assert any(
        c.get("bar_type") == "fixed_qty"
        and c.get("quantity") == 12
        and c.get("bar_size") == "#5"
        and c.get("location") == "wall vertical"
        and c.get("bar_marks") == ["500"]
        for c in callouts
    )
    assert any(
        c.get("quantity") == 12
        and c.get("bar_size") == "#4"
        and c.get("location") == "wall vertical"
        for c in callouts
    )
    assert any(
        c.get("quantity") == 12
        and c.get("bar_size") == "#6"
        and c.get("location") == "footing transverse"
        for c in callouts
    )
    assert any(
        c.get("quantity") == 14
        and c.get("bar_size") == "#4"
        and c.get("location") == "footing longitudinal"
        for c in callouts
    )


def test_fixed_qty_uses_explicit_legend_length() -> None:
    entry = generate_bar_list_entry(
        structure_ref="D89A",
        structure_label="Headwall D89a",
        dimensions={"length": "5-4", "width": "1-4", "thickness": "5-11"},
        rebar_callout={
            "bar_type": "fixed_qty",
            "bar_size": "#5",
            "quantity": 12,
            "spacing": "12in",
            "spacing_direction": "vertical",
            "location": "wall vertical",
            "dim_b": "6-8",
            "cut_length_raw": "6-8",
            "cut_length_final": "6-8",
        },
        bar_marks=["500"],
    )

    assert entry is not None
    assert entry["bars"][0]["length"] == "6-8"


def test_marked_vertical_family_does_not_drop_top_of_wall_row() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "D89A",
                "structure_label": "Headwall D89a",
                "dimensions": {"length": "5-4", "width": "1-4", "thickness": "5-11"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 12,
                        "spacing": "12in",
                        "spacing_direction": "vertical",
                        "location": "wall vertical",
                        "bar_marks": ["500"],
                        "dim_b": "6-8",
                        "cut_length_raw": "6-8",
                        "cut_length_final": "6-8",
                        "evidence_text": '12 #5 c-bars vert mk 500',
                    },
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 3,
                        "spacing": None,
                        "spacing_direction": "vertical",
                        "location": "top of wall",
                        "bar_marks": [],
                        "dim_b": "7-6",
                        "cut_length_raw": "7-6",
                        "cut_length_final": "7-6",
                        "evidence_text": '#5 Tot 3 ALONG TOP OF WALL',
                    },
                    {
                        "bar_type": "grid",
                        "bar_size": "#5",
                        "quantity": None,
                        "spacing": "12in",
                        "spacing_direction": "vertical",
                        "location": "wall vertical",
                        "bar_marks": [],
                        "evidence_text": '"c" BARS #5 @12',
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert any(
        bar.get("bar_mark") == "500"
        and bar.get("quantity") == 12
        and bar.get("location") == "wall vertical"
        for bar in bars
    )
    assert any(
        bar.get("quantity") == 3
        and bar.get("location") == "top of wall"
        for bar in bars
    )
    assert not any(
        bar.get("bar_mark") == "auto"
        and bar.get("bar_size") == "#5"
        and bar.get("location") == "wall vertical"
        for bar in bars
    )


def test_same_family_conflict_is_preserved_and_flagged() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "D89A",
                "structure_label": "Headwall D89a",
                "dimensions": {"length": "8-0", "width": "0-10", "thickness": "5-11"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#4",
                        "quantity": 4,
                        "spacing": None,
                        "spacing_direction": "vertical",
                        "location": "standees",
                        "bar_marks": [],
                        "evidence_text": "4 #4 standees",
                    }
                ],
            }
        ]
    }
    normalized_rows = [
        (
            0,
            {
                "bar_type": "fixed_qty",
                "bar_size": "#4",
                "quantity": 8,
                "spacing": None,
                "spacing_direction": "vertical",
                "location": "standees",
                "bar_marks": [],
                "evidence_text": "8 #4 standees",
                "resolved_from_source": "legend_row_recovery",
            },
        )
    ]

    augmented = _merge_recovered_legend_rows(extracted, normalized_rows, page_number=1)
    callouts = augmented["structures"][0]["rebar_callouts"]

    assert len(callouts) == 1
    assert callouts[0]["quantity"] == 8
    assert callouts[0]["resolved_from_source"] == "legend_row_recovery"
    assert callouts[0]["needs_review"] is True
    assert "source_conflict" in str(callouts[0]["needs_review_reason"] or "")
    assert len(callouts[0].get("source_evidence") or []) >= 2
    assert any(conflict.get("field") == "quantity" for conflict in (callouts[0].get("conflicts") or []))


def test_bar_records_preserve_conflict_metadata() -> None:
    records = convert_barlist_to_records(
        [
            {
                "structure_ref": "D89A",
                "structure_label": "Headwall D89a",
                "structure_dimensions": "8-0 x 5-11",
                "bars": [
                    {
                        "bar_mark": "500",
                        "bar_size": "#5",
                        "quantity": 12,
                        "spacing": "12in",
                        "location": "wall vertical",
                        "description": "c-bars vert",
                        "length": "7-6",
                        "cut_length": "7-6",
                        "bar_shape": "straight",
                        "bend_type": "0",
                        "bend_chart_type": "0",
                        "evidence_text": "12 #5 c-bars vert mk 500",
                        "resolved_from_source": "legend_row_recovery",
                        "source_evidence": [
                            {"source_kind": "primary_extraction", "text": "4 #5 c-bars", "chosen": False},
                            {"source_kind": "legend_row_recovery", "text": "12 #5 c-bars vert mk 500", "chosen": True},
                        ],
                        "conflicts": [
                            {
                                "field": "quantity",
                                "existing_value": "4",
                                "candidate_value": "12",
                                "chosen_value": "12",
                                "chosen_source": "legend_row_recovery",
                                "reason": "explicit counted legend row",
                            }
                        ],
                    }
                ],
            }
        ],
        job_id="job-1",
        page_number=1,
    )

    assert len(records) == 1
    record = records[0]
    assert record.evidence_text == "12 #5 c-bars vert mk 500"
    assert record.resolved_from_source == "legend_row_recovery"
    assert record.source_evidence_count == 2
    assert record.conflict_count == 1
    assert record.conflict_summary is not None
    assert record.source_evidence_json is not None
    assert record.field_conflicts_json is not None
    assert record.needs_review is True
    assert "source_conflict" in str(record.needs_review_reason or "")


def test_bracketed_u_bar_rows_recover_total_quantity_and_legs() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "SWBD2A School Canyon",
                "structure_label": "SWBD Foundation",
                "dimensions": {"length": "7-8", "width": "7-4", "thickness": "1-10"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 7,
                        "spacing": "12in",
                        "spacing_direction": "transverse",
                        "location": "mat",
                        "bend_chart_type": "0",
                        "dim_b": "7-2",
                        "cut_length_raw": "7-2",
                        "cut_length_final": "7-2",
                        "notes": "14 #5 bars total, 1-4 spacing zones 7-2 length, @12oc double mat EW",
                        "evidence_text": "14 #5  1-4 [7-2] 1-4  @12oc double mat EW",
                    },
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 8,
                        "spacing": "12in",
                        "spacing_direction": "longitudinal",
                        "location": "mat",
                        "bend_chart_type": "0",
                        "dim_b": "6-10",
                        "cut_length_raw": "6-10",
                        "cut_length_final": "6-10",
                        "notes": "16 #5 bars total, 1-4 spacing zones 6-10 length, @12oc double mat EW",
                        "evidence_text": "16 #5  1-4 [6-10] 1-4  @12oc double mat EW",
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert any(
        bar.get("quantity") == 14
        and bar.get("location") == "double mat"
        and bar.get("dim_a") == "1-4"
        and bar.get("dim_b") == "7-2"
        and bar.get("dim_g") == "1-4"
        for bar in bars
    )
    assert any(
        bar.get("quantity") == 16
        and bar.get("location") == "double mat"
        and bar.get("dim_a") == "1-4"
        and bar.get("dim_b") == "6-10"
        and bar.get("dim_g") == "1-4"
        for bar in bars
    )


def test_straight_fixed_qty_mat_rows_do_not_auto_hook() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": None,
                "structure_label": "Rectangular mat foundation",
                "dimensions": {"length": "7-6", "width": "3-6"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 3,
                        "spacing": "12in",
                        "spacing_direction": "longitudinal",
                        "location": "mat",
                        "dim_b": "7-0",
                        "cut_length_raw": "7-0",
                        "evidence_text": "3 #5  7-0  @12oc mat EW",
                        "notes": "7-0 length direction, explicit count 3 bars",
                    },
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#5",
                        "quantity": 7,
                        "spacing": "12in",
                        "spacing_direction": "transverse",
                        "location": "mat",
                        "dim_b": "3-0",
                        "cut_length_raw": "3-0",
                        "evidence_text": "7 #5  3-0  @12oc mat EW",
                        "notes": "3-0 width direction, explicit count 7 bars",
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert any(
        bar.get("quantity") == 3
        and bar.get("bar_shape") == "straight"
        and bar.get("dim_a") is None
        and bar.get("dim_b") == "7-0"
        and bar.get("dim_g") is None
        for bar in bars
    )
    assert any(
        bar.get("quantity") == 7
        and bar.get("bar_shape") == "straight"
        and bar.get("dim_a") is None
        and bar.get("dim_b") == "3-0"
        and bar.get("dim_g") is None
        for bar in bars
    )


def test_portola_fixed_qty_rows_keep_printed_lengths_and_real_spacing() -> None:
    extracted = {
        "structures": [
            {
                "structure_ref": "Detail 1 (CONCRETE HEADER SECTION)",
                "structure_label": "Concrete header section - Portola ES Playground",
                "dimensions": {"length": "45-3", "width": "43-6"},
                "rebar_callouts": [
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#3",
                        "quantity": 12,
                        "spacing": "20-0",
                        "spacing_direction": "longitudinal",
                        "location": "vertical longitudinal",
                        "dim_b": "20-0",
                        "cut_length_raw": "20-0",
                        "cut_length_final": "20-0",
                        "notes": "2 per vert, long. - 12 bars total at 20-0 continuous",
                        "evidence_text": "12 #3  20-0  2 per vert, long.",
                    },
                    {
                        "bar_type": "fixed_qty",
                        "bar_size": "#3",
                        "quantity": 45,
                        "spacing": "0-6",
                        "spacing_direction": "transverse",
                        "location": "vertical transverse",
                        "dim_b": "0-6",
                        "cut_length_raw": "0-6",
                        "cut_length_final": "0-6",
                        "notes": "@24oc verts - 45 bars total, each 6 inches long spaced 24in on center",
                        "evidence_text": "45 #3  0-6  @24oc verts",
                    },
                ],
            }
        ]
    }

    barlist = generate_full_barlist(extracted)
    bars = [bar for entry in barlist for bar in entry.get("bars", [])]

    assert any(
        bar.get("quantity") == 12
        and bar.get("dim_b") == "20-0"
        and bar.get("length") == "20-0"
        and bar.get("spacing") in {None, ""}
        for bar in bars
    )
    assert any(
        bar.get("quantity") == 45
        and bar.get("dim_b") == "0-6"
        and bar.get("length") == "0-6"
        and bar.get("spacing") == "24in"
        for bar in bars
    )


def test_collect_candidate_word_lines_prefers_barlike_rows() -> None:
    words = [
        {"text": "12", "bbox": [10, 100, 20, 110]},
        {"text": "#4", "bbox": [24, 100, 40, 110]},
        {"text": "Verts", "bbox": [45, 100, 80, 110]},
        {"text": "(7ft", "bbox": [85, 100, 115, 110]},
        {"text": "6in)", "bbox": [120, 100, 150, 110]},
        {"text": "mk", "bbox": [10, 130, 25, 140]},
        {"text": "500", "bbox": [30, 130, 55, 140]},
        {"text": "\"c\"", "bbox": [60, 130, 80, 140]},
        {"text": "BARS", "bbox": [85, 130, 120, 140]},
        {"text": "random", "bbox": [10, 220, 50, 230]},
        {"text": "note", "bbox": [55, 220, 85, 230]},
    ]

    lines = _collect_candidate_word_lines(words, limit=6)

    assert any("12 #4 Verts (7ft 6in)" in line for line in lines)
    assert any("mk 500" in line.lower() and "bars" in line.lower() for line in lines)
    assert not any("random note" in line for line in lines)


def test_build_legend_focus_boxes_for_headwall_and_collar_pages() -> None:
    headwall_map = {
        "page_type": "section_view",
        "cross_refs": ["Headwall section with bar specifications table"],
        "special_notations": ["mk 500 notation on 'c' BARS"],
        "notes": "Single headwall detail with legend rows on the left",
        "structures": [
            {
                "name": "Headwall D89a - Typical Section",
                "dims_location": "section view",
                "rebar_location": "left legend and top-right table",
            }
        ],
    }
    collar_map = {
        "page_type": "detail_drawing",
        "cross_refs": ["Section Cut provides rebar sizing for Concrete Collar Detail 1"],
        "special_notations": ["Concrete Collar detail"],
        "notes": "Collar section at left and detail at right",
        "structures": [
            {"name": "Concrete Collar - Section Cut", "bbox": [55, 240, 400, 370]},
            {"name": "Concrete Collar Detail 1", "bbox": [540, 85, 380, 280]},
        ],
    }

    headwall_boxes = _build_legend_focus_boxes(headwall_map, (2400, 3300))
    collar_boxes = _build_legend_focus_boxes(collar_map, (2400, 3300))

    assert any(label == "left_legend" for label, _ in headwall_boxes)
    assert any(label == "upper_right_table" for label, _ in headwall_boxes)
    assert any(label.startswith("structure_") for label, _ in collar_boxes)
    assert any(label == "left_section" for label, _ in collar_boxes)
