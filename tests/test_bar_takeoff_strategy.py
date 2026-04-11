from __future__ import annotations

from src.bar_takeoff_strategy import build_prompt_plan, classify_page, identify_structure_archetypes
from src.retrieval_memory import query_structure_memory


def test_classify_page_identifies_schedule_page() -> None:
    page_map = {
        "page_type": "barlist",
        "structures": [{"name": "Bar Schedule"}],
        "notes": "precomputed rebar schedule",
    }

    assert classify_page(page_map) == "schedule_page"
    assert identify_structure_archetypes(page_map)[0] == "schedule_page"


def test_prompt_plan_routes_headwall_prompt() -> None:
    page_map = {
        "page_type": "detail_drawing",
        "structures": [
            {
                "name": "Pipe Culvert Headwall",
                "governing_detail": "DETAIL 3/S5",
            }
        ],
        "notes": "Headwall detail with wingwall bars",
        "cross_refs": ["Plan dims govern headwall detail bars"],
        "special_notations": ["c bars #5 @12"],
    }

    plan = build_prompt_plan(page_map=page_map, ocr_lines=["12 #5 c-bars vert mk 500"])

    assert plan.page_class == "headwall_page"
    assert "headwall" in plan.archetypes
    assert "Headwall/wingwall/endwall rules" in plan.prompt


def test_query_structure_memory_prefers_matching_archetype_and_tokens() -> None:
    corpus = [
        {
            "archetype": "headwall",
            "tokens": ["headwall", "pipe", "wingwall", "mk500"],
            "bar_family_signatures": ["#5|wall_vertical|12in"],
            "ratio_lw": 1.2,
            "ratio_lt": 1.8,
            "required_dimensions": ["length", "width", "thickness"],
            "source_kind": "gold_csv",
            "source_id": "a.gold.csv",
        },
        {
            "archetype": "pad",
            "tokens": ["slab", "equipment", "top", "bottom"],
            "bar_family_signatures": ["#4|top_mat|12in"],
            "ratio_lw": 2.0,
            "ratio_lt": 3.0,
            "required_dimensions": ["length", "width"],
            "source_kind": "gold_csv",
            "source_id": "b.gold.csv",
        },
    ]
    query = {
        "tokens": ["headwall", "pipe", "mk500"],
        "archetypes": ["headwall", "general"],
        "bar_family_signatures": ["#5|wall_vertical|12in"],
        "ratio_lw": 1.25,
        "ratio_lt": 1.75,
        "required_dimensions": ["length", "width", "thickness"],
    }

    matches = query_structure_memory(corpus=corpus, query=query, limit=2)

    assert matches
    assert matches[0].entry["source_id"] == "a.gold.csv"
