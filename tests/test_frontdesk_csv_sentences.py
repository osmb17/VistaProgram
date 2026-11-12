"""Barlist tables (CSV/TSV) and pickup/delivery written in sentences (synthetic data)."""
from datetime import date
from email.message import EmailMessage

import pytest

from src.frontdesk.parsers import TextOrderExtractor
from src.frontdesk.schema import OrderSource, SourceKind
from src.frontdesk.validation import validate_order
from src.frontdesk.workflow import ROLE_EDITOR, Actor, FrontDeskStore

TODAY = date(2026, 11, 1)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))


def extract(text):
    return TextOrderExtractor().extract(OrderSource(kind=SourceKind.EMAIL, raw_text=text))


def codes(d):
    return {i.code for i in validate_order(d, TODAY)}


# ── tables ───────────────────────────────────────────────────────────────────

def test_csv_barlist_attachment_rows_become_items_with_provenance(tmp_path):
    m = EmailMessage()
    m["From"], m["Subject"] = "Jo <jo@example.invalid>", "SYNTHETIC RFQ"
    m.set_content("Customer: DRILL TEST CO\nPlease quote the attached barlist.\n")
    csv = ("Mark,Qty,Size,Grade,Length,Shape,A,B\n"
           "F1,10,#4,60,20'-0\",STR,,\n"
           "F2,4,5,60,8'-0\",17,12\",4'-0\"\n")
    m.add_attachment(csv.encode(), maintype="text", subtype="csv", filename="barlist.csv")
    o = FrontDeskStore(tmp_path / "fd.db").intake_email(EDITOR, bytes(m), today=TODAY)
    items = o["draft"]["items"]
    assert [(i["mark"], i["quantity"], i["bar_size"], i["grade"], i["length_in"], i["straight"],
             i["shape_code"], i["bend_dims_in"]) for i in items] == [
        ("F1", 10, "#4", "60", 240.0, True, None, {}),
        ("F2", 4, "#5", "60", 96.0, False, "17", {"A": 12.0, "B": 48.0}),
    ]
    ev = o["draft"]["provenance"]["items[1].quantity"]["evidence"]
    assert ev.startswith("attachment barlist.csv:")
    codes_ = {i["code"] for i in o["issues"]}
    assert not {"qty_missing", "size_missing", "length_missing", "grade_missing"} & codes_


def test_header_names_the_unit_or_nothing_is_guessed():
    d = extract("Customer: X\n\nQty\tSize\tLength (in)\tA (in)\tB\n10\t#4\t240\t\t\n4\t#5\t96\t12\t48\n")
    assert [i.length_in for i in d.items] == [240.0, 96.0]
    assert d.items[1].bend_dims_in == {"A": 12.0}                 # A has a unit in the header
    assert d.items[1].notes and "B=48" in d.items[1].notes        # B does not: kept, flagged
    assert "bend_dims_unread" in codes(d)
    d = extract("Customer: X\n\nQty;Size;Length\n10;#4;240\n")
    assert d.items[0].length_in is None and d.items[0].length_text == "240"
    assert "length_missing" in codes(d)
    d = extract("Customer: X\n\nqty|size|length (ft)\n10|4|20\n")
    assert d.items[0].length_in == 240.0


def test_the_old_junk_line_is_gone():
    """Before: 'F1,10,#4' under a CSV header became an empty #4 item."""
    d = extract("Customer: X\n10 pcs #4 Gr60 20'-0\" straight\n\n--- Attachment: barlist.csv ---\n"
                "Mark,Qty,Size\nF1,10,#4\n")
    assert len(d.items) == 2
    assert d.items[1].quantity == 10 and d.items[1].mark == "F1"
    assert "qty_missing" not in codes(d)


def test_not_a_table_without_qty_and_size_columns():
    d = extract("Customer: X\n\nName,Phone\nJo,805-555-0100\n10 pcs #4 Gr60 20'-0\" straight\n")
    assert len(d.items) == 1 and d.items[0].quantity == 10


def test_table_ends_at_blank_line_or_other_text():
    d = extract("Customer: X\n\nQty,Size,Length\n10,#4,20'-0\"\n\nThanks, Jo\n")
    assert len(d.items) == 1


# ── sentences ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line, method, iso, text, window", [
    ("Can you quote the following, pickup 2026-11-30:", "pickup", "2026-11-30", "2026-11-30", None),
    ("We'll pick up Friday 11/20/2026 around 7am", "pickup", "2026-11-20", "Friday 11/20/2026", "7am"),
    ("Please deliver Mon 11/16, 7-9am", "delivery", None, "Mon 11/16", "7-9am"),
    ("Need it delivered to the yard by 2026-12-01", "delivery", "2026-12-01", "2026-12-01", None),
    ("Will call, thanks", "pickup", None, None, None),
])
def test_fulfillment_from_a_sentence(line, method, iso, text, window):
    d = extract(f"Customer: X\n{line}\n10 pcs #4 Gr60 20'-0\" straight\n")
    f = d.fulfillment
    assert (f.method.value if f.method else None, f.requested_date, f.requested_date_text, f.time_window) == \
        (method, iso, text, window)
    assert d.provenance["fulfillment.method"].evidence == line
    assert d.provenance["fulfillment.method"].confidence == 0.6


def test_date_without_year_is_kept_as_written_and_flagged():
    d = extract("Customer: X\nPickup Monday 11/16 please, 7am.\n10 pcs #4 Gr60 20'-0\" straight\n")
    assert d.fulfillment.requested_date is None and d.fulfillment.requested_date_text == "Monday 11/16"
    assert "date_ambiguous" in codes(d)


@pytest.mark.parametrize("text", [
    "Does the price include delivery?",                        # a question, not a request
    "Can we pick up, or please deliver to the site?",          # both kinds -> reviewer decides
    "Thanks",
])
def test_unclear_or_mixed_wording_is_left_for_the_reviewer(text):
    d = extract(f"Customer: X\n{text}\n10 pcs #4 Gr60 20'-0\" straight\n")
    assert d.fulfillment.method is None
    assert "fulfillment_method_missing" in codes(d)


def test_a_label_always_wins_over_a_sentence():
    d = extract("Customer: X\nPickup: 2026-11-30\nPlease deliver to the yard.\n")
    assert d.fulfillment.method.value == "pickup"
    assert d.provenance["fulfillment.method"].evidence == "Pickup: 2026-11-30"


def test_attachment_text_is_not_read_for_fulfillment():
    d = extract("Customer: X\n\n--- Attachment: terms.txt ---\nWe deliver to all of LA county.\n")
    assert d.fulfillment.method is None


@pytest.mark.parametrize("label_line", [
    "Job: SYNTHETIC PICKUP SENTENCE CHECK",
    "Job: Pickup truck wash bay",
    "Address: Delivery dock 4, 123 Example Rd",
    "Subject: Pick up order",
])
def test_label_lines_are_never_read_as_instructions(label_line):
    """Live finding 2026-11-12: the word PICKUP in a Job label set the method."""
    d = extract(f"Customer: X\n{label_line}\n10 pcs #4 Gr60 20'-0\" straight\n")
    assert d.fulfillment.method is None
    d = extract(f"Customer: X\n{label_line}\nWe'll pick up Friday 11/20/2026 around 7am.\n"
                "10 pcs #4 Gr60 20'-0\" straight\n")
    f = d.fulfillment
    assert (f.method.value, f.requested_date, f.time_window) == ("pickup", "2026-11-20", "7am")
    assert d.provenance["fulfillment.method"].evidence == "We'll pick up Friday 11/20/2026 around 7am."
