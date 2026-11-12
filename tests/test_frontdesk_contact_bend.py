"""Contact-line splitting and straight/bent bend-geometry checks (synthetic data)."""
from datetime import date

import pytest

from src.frontdesk.parsers import TextOrderExtractor, parse_item_line, split_contact
from src.frontdesk.schema import OrderSource, SourceKind
from src.frontdesk.validation import validate_order
from src.frontdesk.workflow import ROLE_EDITOR, Actor, FrontDeskStore

TODAY = date(2030, 1, 1)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))

PILOT_TEXT = """SYNTHETIC TEST ORDER - NOT A REAL CUSTOMER
Customer: DRILL TEST CO
Contact: Test Person, drill@example.invalid
PO: SYN-0001
Job: SYNTHETIC PILOT CHECK
Deliver: 2026-11-20
10 pcs #4 Gr60 20'-0" straight
6 pcs #5 Gr60 10'-0" straight
"""


def extract(text, kind=SourceKind.EMAIL):
    return TextOrderExtractor().extract(OrderSource(kind=kind, raw_text=text))


def codes(issues):
    return {i.code for i in issues}


# ── contact ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, expected", [
    ("Test Person, drill@example.invalid", ("Test Person", "drill@example.invalid", None)),
    ("Jane Doe <jane@acme.com>", ("Jane Doe", "jane@acme.com", None)),
    ("Bob 805-555-1212", ("Bob", None, "805-555-1212")),
    ("Ann Lee, ann@x.co, (805) 555-1212 x12", ("Ann Lee", "ann@x.co", "(805) 555-1212 x12")),
    ("Mike / mike@a.com / cell 805.555.1212", ("Mike", "mike@a.com", "805.555.1212")),
    ("just a name", ("just a name", None, None)),
    ("ops@acme.com", (None, "ops@acme.com", None)),
    ("Crew 7 at gate 12", ("Crew 7 at gate 12", None, None)),        # short numbers are not phones
])
def test_split_contact(value, expected):
    assert split_contact(value) == expected


def test_pilot_contact_line_is_split_with_provenance():
    d = extract(PILOT_TEXT)
    assert (d.contact.name, d.contact.email) == ("Test Person", "drill@example.invalid")
    line = "Contact: Test Person, drill@example.invalid"
    assert d.provenance["contact.name"].evidence == line
    assert d.provenance["contact.email"].evidence == line
    assert line in (d.source.raw_text or "")                     # original kept as written
    assert "contact_missing" not in codes(validate_order(d, TODAY))


def test_explicit_email_line_is_never_overwritten():
    d = extract("Email: orders@acme.com\nContact: Jo, jo@acme.com\n")
    assert d.contact.email == "orders@acme.com" and d.contact.name == "Jo"
    d = extract("Contact: Jo, jo@acme.com\nEmail: orders@acme.com\n")
    assert d.contact.email == "orders@acme.com"                  # explicit label still wins


def test_named_contact_outranks_sender_address():
    d = extract("From: Desk <desk@acme.com>\nContact: Jo, jo@acme.com\n")
    assert d.contact.email == "jo@acme.com" and d.contact.name == "Jo"
    d = extract("From: Desk <desk@acme.com>\nContact: Jo\n")
    assert d.contact.email == "desk@acme.com"


# ── bend geometry ────────────────────────────────────────────────────────────

def test_pilot_straight_bars_have_no_bend_geometry():
    d = extract(PILOT_TEXT)
    assert [(i.straight, i.bend_dims_in, i.shape_code) for i in d.items] == [(True, {}, None)] * 2
    assert not {"bend_conflict", "bend_dim_invalid"} & codes(validate_order(d, TODAY))


def test_straight_with_bend_dims_is_kept_and_flagged_not_dropped():
    item, prov = parse_item_line("10 #4 Gr60 20'-0\" straight A=12\" B=4'-0\"", 1)
    assert item.straight is True and item.bend_dims_in == {"A": 12.0, "B": 48.0}
    assert prov["items[0].bend_dims_in.A"].evidence == 'A=12"'
    d = extract("Customer: X\n10 #4 Gr60 20'-0\" straight A=12\" B=48\"\n")
    bc = [i for i in validate_order(d, TODAY) if i.code == "bend_conflict"]
    assert bc and bc[0].severity == "error" and "A, B" in bc[0].message


def test_straight_with_shape_and_dims_is_a_conflict_not_dims_missing():
    d = extract("Customer: X\n10 #4 Gr60 20'-0\" straight shape 17\n")
    c = codes(validate_order(d, TODAY))
    assert "bend_conflict" in c and "bend_dims_missing" not in c


def test_bent_bar_dims_parsed_validated_and_preserved(tmp_path):
    store = FrontDeskStore(tmp_path / "fd.db")
    o = store.intake(EDITOR, "email", text="Customer: X\nContact: Jo, jo@x.com\n"
                     "4 pcs #5 Gr60 8'-0\" bent shape 17 A=12\" B=4'-0\"\n", today=TODAY)
    it = o["draft"]["items"][0]
    assert (it["straight"], it["shape_code"], it["bend_dims_in"]) == (False, "17", {"A": 12.0, "B": 48.0})
    assert not {"bend_dims_missing", "bend_dim_invalid", "bend_conflict"} & {i["code"] for i in o["issues"]}
    # a reviewer edit round-trips exactly
    items = o["draft"]["items"]
    items[0]["bend_dims_in"] = {"A": 12.5, "B": 48.0, "C": 6.0}
    o2 = store.edit(EDITOR, o["order_id"], o["version"], {"items": items}, reason="per drawing", today=TODAY)
    assert o2["draft"]["items"][0]["bend_dims_in"] == {"A": 12.5, "B": 48.0, "C": 6.0}
    # bad values are flagged, not coerced or dropped
    items = o2["draft"]["items"]
    items[0]["bend_dims_in"] = {"A": 0, "b": 4.0, "AB": 3.0}
    o3 = store.edit(EDITOR, o["order_id"], o2["version"], {"items": items}, reason="test", today=TODAY)
    assert o3["draft"]["items"][0]["bend_dims_in"] == {"A": 0, "b": 4.0, "AB": 3.0}
    bad = sorted(i["field"] for i in o3["issues"] if i["code"] == "bend_dim_invalid")
    assert bad == ["items[0].bend_dims_in.A", "items[0].bend_dims_in.AB", "items[0].bend_dims_in.b"]


def test_switching_bent_to_straight_keeps_dims_and_flags(tmp_path):
    store = FrontDeskStore(tmp_path / "fd.db")
    o = store.intake(EDITOR, "email", text="Customer: X\n4 #5 Gr60 8'-0\" bent shape 17 A=12\" B=48\"\n",
                     today=TODAY)
    items = o["draft"]["items"]
    items[0]["straight"] = True
    o2 = store.edit(EDITOR, o["order_id"], o["version"], {"items": items}, reason="t", today=TODAY)
    assert o2["draft"]["items"][0]["bend_dims_in"] == {"A": 12.0, "B": 48.0}
    assert "bend_conflict" in {i["code"] for i in o2["issues"]}


def test_unitless_bend_dims_are_flagged_not_guessed():
    item, _ = parse_item_line("4 #5 Gr60 8'-0\" shape 17 A=12 B=48", 1)
    assert item.bend_dims_in == {}                                # not guessed as inches or feet
    assert item.notes and "A=12 B=48" in item.notes               # kept verbatim
    d = extract("Customer: X\n4 #5 Gr60 8'-0\" shape 17 A=12 B=48\n")
    c = codes(validate_order(d, TODAY))
    assert {"bend_dims_unread", "bend_dims_missing"} <= c


def test_mixed_units_keep_read_dims_and_flag_the_rest():
    item, _ = parse_item_line("4 #5 Gr60 8'-0\" shape 17 A=12\" B=48", 1)
    assert item.bend_dims_in == {"A": 12.0}
    assert item.notes and item.notes.endswith("B=48")


def test_unread_flag_clears_once_reviewer_enters_the_dims(tmp_path):
    store = FrontDeskStore(tmp_path / "fd.db")
    o = store.intake(EDITOR, "email", text="Customer: X\n3 #4 Gr60 6'-0\" shape 2 A=12 B=48\n", today=TODAY)
    assert "bend_dims_unread" in {i["code"] for i in o["issues"]}
    items = o["draft"]["items"]
    items[0]["bend_dims_in"] = {"A": 12.0}
    o = store.edit(EDITOR, o["order_id"], o["version"], {"items": items}, reason="t", today=TODAY)
    msg = [i["message"] for i in o["issues"] if i["code"] == "bend_dims_unread"]
    assert msg and "dimensions B " in msg[0]                    # A entered, B still open
    items = o["draft"]["items"]
    items[0]["bend_dims_in"] = {"A": 12.0, "B": 48.0}
    o = store.edit(EDITOR, o["order_id"], o["version"], {"items": items}, reason="t", today=TODAY)
    assert "bend_dims_unread" not in {i["code"] for i in o["issues"]}
    assert "A=12 B=48" in o["draft"]["items"][0]["notes"]        # original wording still kept
