"""Releasing a held circular-cage spiral or rack brace: what the reviewer is shown, what the released
note says, what the decision keeps, and that nothing is tied to the G06 dimensions.

  * the drawing's choice of finishing turns carries the drawing's own words;
  * a row the extraction could not tie to one place still shows its drawing text, as approximate;
  * a released note never quotes a number the cut no longer has (the stored mill-stock body, the
    12" ring-cage brace leg): the engine's notes are restated from the re-run with the approved values;
  * each approval keeps a snapshot of the evidence the reviewer decided on;
  * a copy of the G06 read with other dimensions releases with its own numbers.

Same recorded G06-family read as tests/test_held_value_release.py, written to disk by the real solver,
calculator, gate and exporter. No model calls.
"""
from __future__ import annotations

import copy
import json
import math
import re
import sqlite3

import pytest

from src.cnstruct_store import JobStore
from tests.pro_auth_support import secured_client
from tests.test_clearance_approval import seed, state
from tests.test_held_value_release import (BRACES, SPIRAL, decide, field, g06, held, item, row, spiral_cut,
                                           withdraw)
from src.cage_engine import pro_engine_note
from vistadetail.engine.schema import fmt_inches

STOCK = re.compile(r"(\d+'-[\d /]+\") exceeds the 60'-0\" mill stock length")


@pytest.fixture
def api(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        yield c


# The G06 read with other dimensions: 12 #5 verticals, a 2'-6" OD spiral at 4" printed with 1 finishing
# turn, a 14'-0" cage in a 3'-0" hole (2" top / 3" bottom clear kept). Order matters: the hole diameter
# moves before the spiral OD takes its old value.
_TEXT = [("18#4", "12#5"), ("18 #4", "12 #5"), ("18 bars", "12 bars"),
         ("1 1/2 TURNS", "1 TURN"), ("1 1/2 extra turns", "1 extra turn"), ("1 1/2 turns", "1 turn"),
         ("2'-6\"", "3'-0\""), ("Ø2'-0\"", "Ø2'-6\""), ("2'-0\" OD", "2'-6\" OD"),
         ("@ 3\"", "@ 4\""), ("3\" SPACING", "4\" SPACING"), ("3\" pitch", "4\" pitch"),
         ("11'-0\"", "15'-0\""), ("10'-0\"", "14'-0\""), ("9'-7\"", "13'-7\"")]
_WHOLE = {"3in": "4in", "9-7": "13-7", "2-0": "2-6", "11-0": "15-0", "2-6": "3-0"}


def _swap(o):
    if isinstance(o, str):
        if o in _WHOLE:
            return _WHOLE[o]
        for a, b in _TEXT:
            o = o.replace(a, b)
        return o
    if isinstance(o, list):
        return [_swap(v) for v in o]
    if isinstance(o, dict):
        return {k: _swap(v) for k, v in o.items()}
    return o


def other_cage():
    v = _swap(copy.deepcopy(g06()))
    for vb in v["cage_params"]["vertical_bars"]:
        vb["bar_size"] = "#5"
    for c in v["rebar_callouts"]:
        if "vertical" in (c.get("location") or ""):
            c["bar_size"], c["quantity"] = "#5", 12
        if c.get("hoop_od_in") == 24:
            c["hoop_od_in"] = 30
    return v


# ── what the reviewer is shown ───────────────────────────────────────────────

def test_the_drawing_choice_carries_the_drawings_own_words(api):
    seed(api, "J1", g06())
    t = field(item(api, "J1", SPIRAL), "spiral_end_turns")
    drawing = next(o for o in t["options"] if o["source"] == "drawing")
    assert drawing["value"] == 1.5
    assert "1 1/2 TURNS TOP AND BOTTOM OF SPIRAL" in (drawing["evidence"] or "")


def test_a_row_tied_to_no_single_place_shows_its_drawing_text_as_approximate(api):
    seed(api, "J1", g06())
    ev = item(api, "J1", SPIRAL)["evidence"]
    assert ev["text"] is None                                  # two places, none chosen
    assert any("1 1/2 TURNS TOP AND BOTTOM OF SPIRAL" in t for t in ev["approximate"])
    assert len(ev["approximate"]) == len(set(ev["approximate"])) <= 3


def test_the_held_brace_note_names_the_leg_it_was_estimated_with(api):
    seed(api, "J1", g06())
    note = row(api, "J1", "u_bar")["NeedsReviewReason"]
    assert 'legs=24" as run' in note and 'legs=12"' not in note


# ── the released note ────────────────────────────────────────────────────────

def test_the_released_spiral_note_restates_the_engine_notes_from_the_re_run(api):
    seed(api, "J1", g06())
    assert decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0).status_code == 200
    note = row(api, "J1", "spiral")["NeedsReviewReason"]
    assert "pending confirmation" not in note                 # the convention is settled; this job's value approved
    assert STOCK.findall(note) == [fmt_inches(43 * math.pi * 24.0)]     # once, the body the re-run built


def test_a_spiral_released_on_the_drawings_value_quotes_its_own_body(api):
    seed(api, "J2", other_cage())
    stored = row(api, "J2", "spiral")["NeedsReviewReason"]
    assert STOCK.findall(stored) == [fmt_inches(45 * math.pi * 30.0)]  # estimate built on 2 turns each end
    assert decide(api, "J2", SPIRAL, "spiral_end_turns", 1.0).status_code == 200
    r = row(api, "J2", "spiral")
    cut, turns = spiral_cut(1.0, height_in=163.0, pitch_in=4.0, od_in=30.0)
    assert (r["CutLength"], r["CutLengthFinal"], turns) == (cut, cut, 43)
    assert STOCK.findall(r["NeedsReviewReason"]) == [fmt_inches(43 * math.pi * 30.0)]
    assert "the drawing" in r["NeedsReviewReason"] and "value_approved: finishing turns each end 1" in r["NeedsReviewReason"]


def test_released_braces_name_the_leg_they_were_cut_with(api):
    seed(api, "J2", other_cage())
    assert decide(api, "J2", BRACES, "brace_leg_in", 20.0).status_code == 200
    assert held(row(api, "J2", "u_bar"))                      # the count is still open
    assert decide(api, "J2", BRACES, "brace_count", 2.0).status_code == 200
    r = row(api, "J2", "u_bar")
    assert (r["CutLength"], r["DimA"], r["DimB"], r["DimG"]) == ("5-9", "1-8", "2-5", "1-8")
    assert 'legs=20" as run' in r["NeedsReviewReason"] and 'legs=12"' not in r["NeedsReviewReason"]
    assert 'legs=24"' not in r["NeedsReviewReason"]


# ── nothing tied to the G06 dimensions ───────────────────────────────────────

def test_another_cage_releases_with_its_own_numbers(api):
    seed(api, "J2", other_cage())
    verts = row(api, "J2", "straight")
    assert (verts["BarSize"], int(float(verts["Quantity"])), verts["CutLengthFinal"]) == ("#5", 12, "13-7")
    it = item(api, "J2", SPIRAL)
    assert it["estimated_length"] == spiral_cut(2.0, height_in=163.0, pitch_in=4.0, od_in=30.0)[0]
    assert [o["value"] for o in field(it, "spiral_end_turns")["options"]] == [1.0, 2.0]
    assert item(api, "J2", BRACES)["estimated_length"] == "6-5"           # 2'-0" + (OD - 1") + 2'-0"
    for job, want in (("J2", "354-2.25"),):
        decide(api, job, SPIRAL, "spiral_end_turns", 2.0)
        assert row(api, job, "spiral")["CutLength"] == want


# ── the decision record ──────────────────────────────────────────────────────

def test_a_decision_keeps_the_evidence_the_reviewer_decided_on(api):
    seed(api, "J1", g06())
    decide(api, "J1", BRACES, "brace_leg_in", 24.0)
    decide(api, "J1", SPIRAL, "spiral_end_turns", 2.0)
    hist = state(api, "J1")["history"]
    leg = json.loads(next(h for h in hist if h["field"] == "brace_leg_in")["original_evidence"])
    assert (leg["value"], leg["value_origin"], leg["estimated_length"]) == (24.0, "spiral_estimate", "5-11")
    assert "spiral-pier sheets" in leg["why"]
    turns = json.loads(next(h for h in hist if h["field"] == "spiral_end_turns")["original_evidence"])
    assert turns["printed"]["value"] == 1.5 and "1 1/2 TURNS" in turns["printed"]["evidence"]
    assert turns["rule_id"] == "VISTA-SPIRAL-TURNS-001" and turns["estimated_length"] == "270-11"
    assert any("1 1/2 TURNS" in t for t in turns["row_evidence"]["approximate"])
    assert withdraw(api, "J1", SPIRAL, "spiral_end_turns").status_code == 200
    assert state(api, "J1")["history"][-1]["original_evidence"] is None          # a withdrawal adds no evidence
    assert held(row(api, "J1", "spiral"))


def test_an_older_database_gains_the_evidence_column_and_stays_append_only(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE clearance_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, structure_key TEXT NOT NULL,
            family TEXT NOT NULL, field TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('approve', 'revoke')), value_in REAL, reason TEXT NOT NULL,
            reviewer_id TEXT NOT NULL, reviewer_kind TEXT NOT NULL, reviewer_email TEXT, decided_at TEXT NOT NULL,
            calc_fingerprint TEXT NOT NULL, drawing_revision TEXT NOT NULL, request_id TEXT NOT NULL,
            UNIQUE (job_id, request_id));
        INSERT INTO clearance_approvals (job_id, structure_key, family, field, action, value_in, reason,
            reviewer_id, reviewer_kind, decided_at, calc_fingerprint, drawing_revision, request_id)
        VALUES ('J', 'k', 'f', 'brace_leg_in', 'approve', 24, 'older decision', 'u', 'user',
                '2026-11-20T00:00:00Z', 'fp', 'rev', 'req-older-1');
    """)
    conn.commit()
    conn.close()
    JobStore(db)
    conn = sqlite3.connect(db)
    assert "original_evidence" in {r[1] for r in conn.execute("PRAGMA table_info(clearance_approvals)")}
    assert conn.execute("SELECT original_evidence FROM clearance_approvals").fetchone() == (None,)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE clearance_approvals SET original_evidence = '{}'")
    conn.close()


# ── the engine's own wording, as PRO shows it ────────────────────────────────

RAW_BRACE = 'rack brace top=OD-1"/legs=12" generalized from 3ft-hole golds — pending review'
RAW_SPIRAL = ("spiral length = J x pi x OD pending the drawn chart (finishing turns: 2 each end as run; "
              "1 1/2 vs 2 convention pending confirmation) | 270'-2 1/8\" exceeds the 60'-0\" mill stock length")


def test_the_brace_note_names_the_leg_and_keeps_the_ring_cage_wording():
    assert pro_engine_note(RAW_BRACE, "rule_cage_rack_braces", 12.0, {}) == RAW_BRACE
    assert pro_engine_note(RAW_BRACE, "rule_cage_rack_braces", 24.0, {}) == (
        'rack brace top=OD-1" generalized from 3ft-hole golds — pending review; legs=24" as run')
    assert pro_engine_note(RAW_BRACE, "rule_cage_hoops_standard", 24.0, {}) == RAW_BRACE   # not a brace row


def test_the_settled_turns_convention_is_not_called_pending():
    settled = {"spiral_end_turns": {"rule_id": "VISTA-SPIRAL-TURNS-001"}}
    shown = pro_engine_note(RAW_SPIRAL, "rule_cage_hoops_standard", None, settled)
    assert "pending confirmation" not in shown and shown.endswith("mill stock length")
    assert pro_engine_note(RAW_SPIRAL, "rule_cage_hoops_standard", None, {}) == RAW_SPIRAL    # no rule recorded


# ── the whole review, then a changed read ────────────────────────────────────

def test_a_changed_read_after_the_whole_review_puts_every_released_cut_back_on_hold(api):
    """Fabrication safety end to end: both held rows released by an authorized reviewer show in the
    served barlist; a re-read with another spiral pitch ends every approval on that cage, and the
    served barlist blanks those cuts again. The verticals never depended on an approval."""
    import csv
    import io

    from tests.pro_auth_support import bearer
    from tests.test_clearance_approval import ADMIN

    def served(job):
        raw = api.get(f"/api/v1/jobs/{job}/download/barlist.csv", headers=bearer(ADMIN))
        assert raw.status_code == 200
        return {r["BarShape"]: r["CutLengthFinal"] for r in csv.DictReader(io.StringIO(raw.text))}

    seed(api, "J3", other_cage())
    assert served("J3") == {"spiral": "", "u_bar": "", "straight": "13-7"}
    for family, name, value in ((SPIRAL, "spiral_end_turns", 1.0), (BRACES, "brace_leg_in", 20.0),
                                (BRACES, "brace_count", 2.0)):
        assert decide(api, "J3", family, name, value).status_code == 200
    assert served("J3") == {"spiral": spiral_cut(1.0, height_in=163.0, pitch_in=4.0, od_in=30.0)[0],
                            "u_bar": "5-9", "straight": "13-7"}

    reread = json.loads(json.dumps(other_cage()).replace('@ 4\\"', '@ 5\\"').replace('4\\" SPACING', '5\\" SPACING')
                        .replace('"4in"', '"5in"'))
    seed(api, "J3", reread)
    assert served("J3") == {"spiral": "", "u_bar": "", "straight": "13-7"}
    states = {(i["family"], c["field"]): c["state"] for i in state(api, "J3")["items"] for c in i["clearances"]}
    assert set(states.values()) == {"superseded"}
    assert all(i["outcome"]["released"] is False for i in state(api, "J3")["items"])
