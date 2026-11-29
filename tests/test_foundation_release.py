"""Release panel fields for the pile read (src/clearance_approval.py on the #70 workflow):
the cage depth from the pile table (confirm, or the job re-runs) and the cage count
(structure field, no row changes). Synthetic cage, real solver / calculator / gate / exporter."""
from __future__ import annotations

import uuid

import pytest

from tests.pro_auth_support import bearer, secured_client
from tests.test_clearance_approval import ADMIN, OWNER, seed, state
from tests.test_foundation_cage import _pile

URL = "/api/v1/jobs/{}/clearance-approvals"
VERTS, STRUCT = "rule_cage_verticals", "structure"


@pytest.fixture
def api(monkeypatch, tmp_path):
    with secured_client(monkeypatch, tmp_path) as c:
        yield c


def items(c, job):
    return state(c, job)["items"]


def item(c, job, family):
    return next(i for i in items(c, job) if i["family"] == family)


def field(it, name):
    return next(x for x in it["clearances"] if x["field"] == name)


def decide(c, job, family, name, value, who=ADMIN, **over):
    it = item(c, job, family)
    b = {"structure_key": it["structure_key"], "family": family, "field": name, "value_in": value,
         "confirm_value_in": value, "confirm_structure_ref": it["structure_ref"],
         "reason": "Checked against the pile table", "calc_fingerprint": it["calc_fingerprint"],
         "expected_head_id": field(it, name).get("head_id"), "request_id": str(uuid.uuid4())}
    b.update(over)
    return c.post(URL.format(job), json=b, headers=bearer(who))


def withdraw(c, job, family, name):
    it = item(c, job, family)
    return c.post(URL.format(job) + "/revoke", headers=bearer(ADMIN), json={
        "structure_key": it["structure_key"], "family": family, "field": name, "reason": "Re-check the table",
        "expected_head_id": field(it, name)["head_id"], "request_id": str(uuid.uuid4())})


def rows(c, job):
    return c.get(f"/api/v1/jobs/{job}/rows", headers=bearer(ADMIN)).json()["rows"]


def verts(c, job):
    return next(r for r in rows(c, job) if r["BarShape"] == "straight")


def held(r):
    return not str(r["CutLengthFinal"]).strip() and r["_fabrication"]["status"] == "restricted"


def _derived():
    return _pile(cutoff=50.0, tip=20.0)          # 30'-0" from the table, count 8 counted on the plan


# ── cage depth ───────────────────────────────────────────────────────────

def test_the_derived_depth_is_offered_with_its_breakdown(api):
    seed(api, "J1", _derived())
    d = field(item(api, "J1", VERTS), "cage_depth_ft")
    assert d["needs_approval"] and d["kind"] == "confirm" and d["unit"] == "in"
    assert d["value_in"] == 360.0 and [o["value"] for o in d["options"]] == [360.0]
    assert d["breakdown"]["cutoff_ft"] == 50.0 and d["breakdown"]["tip_ft"] == 20.0
    assert "cut-off" in d["why"] and held(verts(api, "J1"))


def test_confirming_the_depth_releases_the_verticals(api):
    seed(api, "J1", _derived())
    assert decide(api, "J1", VERTS, "cage_depth_ft", 360.0).status_code == 200
    it = item(api, "J1", VERTS)
    assert it["outcome"]["released"] and it["outcome"]["cut_length"] == "29-6"       # 30'-0" - 3" - 3"
    r = verts(api, "J1")
    assert r["CutLengthFinal"] == "29-6" and r["_fabrication"]["status"] == "unrestricted"
    assert "unverified_dimension" not in r["NeedsReviewReason"]
    assert "value_approved: cage depth 30'-0\"" in r["NeedsReviewReason"]


def test_a_different_depth_is_refused_until_corrections_rerun(api):
    """A different depth changes the ring count too, so it could never release here; it is
    refused instead of recorded as an approval that dead-ends."""
    seed(api, "J1", _derived())
    assert decide(api, "J1", VERTS, "cage_depth_ft", 384.0).status_code == 422
    assert state(api, "J1")["history"] == [] and held(verts(api, "J1"))


def test_withdrawing_the_depth_restores_the_hold(api):
    seed(api, "J1", _derived())
    assert decide(api, "J1", VERTS, "cage_depth_ft", 360.0).status_code == 200
    assert withdraw(api, "J1", VERTS, "cage_depth_ft").status_code == 200
    assert held(verts(api, "J1")) and field(item(api, "J1", VERTS), "cage_depth_ft")["state"] == "revoked"


def test_another_open_hold_still_holds_after_the_depth(api):
    s = _derived()
    s["cage_params"].pop("top_clear")                  # the top clearance now runs on the shop default
    seed(api, "J1", s)
    assert decide(api, "J1", VERTS, "cage_depth_ft", 360.0).status_code == 200
    it = item(api, "J1", VERTS)
    assert not it["outcome"]["released"] and "top clearance has no approval in force" in it["outcome"]["blockers"]
    assert held(verts(api, "J1"))


@pytest.mark.parametrize("value", [6.0, 1500.0, "360", 384.0])
def test_a_depth_out_of_range_is_refused(api, value):
    seed(api, "J1", _derived())
    assert decide(api, "J1", VERTS, "cage_depth_ft", value).status_code == 422
    assert state(api, "J1")["history"] == []


def test_a_depth_from_the_drawing_is_not_offered(api):
    seed(api, "J1", _pile(cage_depth="30'-0\"", tip=20.0))
    assert all(i["family"] != VERTS for i in items(api, "J1"))


# ── cage count ───────────────────────────────────────────────────────────

def test_a_counted_count_waits_for_confirmation_and_changes_no_row(api):
    seed(api, "J1", _derived())
    before = [(r["BarShape"], r["Quantity"], r["CutLengthFinal"]) for r in rows(api, "J1")]
    c = field(item(api, "J1", STRUCT), "cage_count")
    assert c["needs_approval"] and c["value"] == 8 and c["unit"] == "cages" and c["class"] == "INFERRED"
    assert decide(api, "J1", STRUCT, "cage_count", 8).status_code == 200
    it = item(api, "J1", STRUCT)
    assert it["outcome"]["released"] and it["outcome"]["cage_count"] == 8 and it["row_idx"] is None
    assert [(r["BarShape"], r["Quantity"], r["CutLengthFinal"]) for r in rows(api, "J1")] == before


def test_a_corrected_count_is_recorded(api):
    seed(api, "J1", _derived())
    assert decide(api, "J1", STRUCT, "cage_count", 12).status_code == 200
    assert item(api, "J1", STRUCT)["outcome"]["cage_count"] == 12


@pytest.mark.parametrize("value", [8.5, 0, 501, "8"])
def test_a_bad_count_is_refused(api, value):
    seed(api, "J1", _derived())
    assert decide(api, "J1", STRUCT, "cage_count", value).status_code == 422


def test_withdrawing_the_count_leaves_it_unconfirmed(api):
    seed(api, "J1", _derived())
    assert decide(api, "J1", STRUCT, "cage_count", 8).status_code == 200
    assert withdraw(api, "J1", STRUCT, "cage_count").status_code == 200
    it = item(api, "J1", STRUCT)
    assert not it["outcome"]["released"] and it["outcome"]["cage_count"] is None


def test_only_an_authorized_reviewer_can_confirm_a_count(api):
    seed(api, "J1", _derived())
    assert decide(api, "J1", STRUCT, "cage_count", 8, who=OWNER).status_code == 403


def test_a_printed_count_is_not_offered(api):
    s = _pile(cutoff=50.0, tip=20.0)
    s["foundation"]["count"]["class"] = "OBSERVED"
    seed(api, "J1", s)
    assert all(i["family"] != STRUCT for i in items(api, "J1"))


def test_no_pile_read_no_new_items(api):
    s = _derived()
    s.pop("foundation")
    s["cage_params"]["cage_depth"] = {"verbatim": "30'-0\"", "authority": "DESIGN"}
    seed(api, "J1", s)
    assert all(i["family"] not in (VERTS, STRUCT) for i in items(api, "J1"))



def test_an_extension_only_depth_is_not_offered_to_confirm(api):
    seed(api, "J1", _pile(cage_depth="4'-0\" REBAR EXTENSION", tip=20.0))
    offered = [c["field"] for i in items(api, "J1") if i["family"] == VERTS for c in i["clearances"] if c["needs_approval"]]
    assert "cage_depth_ft" not in offered and held(verts(api, "J1"))
