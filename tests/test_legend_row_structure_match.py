"""Legend-row recovery files a recovered row under the structure the model named.

Live case (pole base sheet, 2026-12-08): the model labelled "(3) #3 REBAR TIES WITHIN TOP 5\"" as
Light Standard Foundation, ref "B". The matcher compared the ref as a substring, so the "b" in
"ground box" matched, and the "1" of "NOTE 1" matched "Item 1": the ground box scored 7, the
pier 6. The row landed on the ground box, the solved cage could not absorb it (another detail),
and the top ties were counted twice (11 #3 instead of 8)."""
from src.bar_takeoff import _match_structure_index

PIER = {"structure_ref": "Detail B", "structure_label": "Light Standard Foundation (Detail B) - drilled pier"}
PLAN = {"structure_ref": "Detail B - LIGHT STANDARD FDN. DET. (Plan View)",
        "structure_label": "Light Standard Foundation Plan View"}
BOX1 = {"structure_ref": "N16 Oldcastle Ground Box Detail (Item 1)",
        "structure_label": "Electrical Power Ground Box (N16 Oldcastle)"}
BOX2 = {"structure_ref": "N16 Oldcastle Ground Box Detail",
        "structure_label": "Data/Camera Ground Box (N16 Oldcastle)"}
HINT = ("Light Standard Foundation (Light Standard FDN. DET.)", "B",
        '(3) #3 REBAR TIES WITHIN TOP 5" OF CONCRETE, SEE NOTE 1.')


def _pick(structs):
    i = _match_structure_index({"structures": structs}, *HINT)
    return structs[i]


def test_single_letter_ref_is_a_whole_word_not_a_substring():
    assert _pick([BOX1, BOX2, PIER, PLAN]) is PIER


def test_order_does_not_matter():
    assert _pick([PIER, PLAN, BOX1, BOX2])["structure_ref"].startswith("Detail B")


def test_one_character_fallback_words_do_not_score():
    # "NOTE 1" must not tie the row to "Item 1"
    structs = [{"structure_ref": "Detail C", "structure_label": "Wall"}, BOX1]
    i = _match_structure_index({"structures": structs}, None, None, "SEE NOTE 1")
    assert i == 0      # no real match: falls back to the first structure, as before


def test_full_ref_still_matches():
    structs = [BOX1, PIER]
    assert _match_structure_index({"structures": structs}, None, "Detail B", None) == 1
