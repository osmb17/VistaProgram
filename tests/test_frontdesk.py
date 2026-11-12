"""Front Desk foundation: schema, parsing, validation, workflow, audit, mock
Pinnacle adapter and HTTP authorization. Synthetic data only; no network,
no model calls."""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from src.frontdesk import pinnacle_mock
from src.frontdesk.parsers import FormOrderAdapter, TextOrderExtractor, parse_length_in
from src.frontdesk.schema import OrderDraft, OrderSource, SourceKind
from src.frontdesk.validation import validate_order
from src.frontdesk.workflow import (ROLE_APPROVER, ROLE_EDITOR, Actor, Conflict,
                                    FrontDeskError, FrontDeskStore, Forbidden)

FIX = Path(__file__).parent / "fixtures" / "frontdesk"
TODAY = date(2030, 1, 1)
EDITOR = Actor("u_editor", frozenset({ROLE_EDITOR}))
APPROVER = Actor("u_approver", frozenset({ROLE_EDITOR, ROLE_APPROVER}))
SERVICE = Actor("service", frozenset({ROLE_EDITOR, ROLE_APPROVER}), is_human=False)


def text(name):
    return (FIX / name).read_text()


def form(name="form_complete.json"):
    return json.loads((FIX / name).read_text())


def codes(issues):
    return {i["code"] if isinstance(i, dict) else i.code for i in issues}


@pytest.fixture
def store(tmp_path):
    return FrontDeskStore(tmp_path / "fd.db")


# ── parsing ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,inches", [("20'-0\"", 240), ("6'-6 1/2\"", 78.5), ("30\"", 30),
                                        ("12 ft", 144), ("20", None), ("", None), ("1/0\"", None)])
def test_length_parsing_never_guesses_units(raw, inches):
    assert parse_length_in(raw) == inches


def test_email_extraction_with_provenance():
    d = TextOrderExtractor().extract(OrderSource(SourceKind.EMAIL, raw_text=text("email_complete.txt")))
    assert d.customer.name == "Example Builders Inc"
    assert d.contact.email == "dana@example-builders.test"
    assert d.fulfillment.method.value == "delivery" and d.fulfillment.requested_date == "2030-11-12"
    assert d.fulfillment.time_window == "7am-9am"
    assert [(i.quantity, i.bar_size, i.length_in) for i in d.items] == [(40, "#5", 240.0), (24, "#4", 78.0)]
    assert d.items[1].shape_code == "17" and d.items[1].bend_dims_in == {"A": 12.0, "B": 48.0}
    assert d.provenance["items[0].quantity"].evidence.startswith("1) 40")
    assert validate_order(d, TODAY) == []


def test_incomplete_message_keeps_unknowns_explicit():
    d = TextOrderExtractor().extract(OrderSource(SourceKind.MESSAGE, raw_text=text("message_incomplete.txt")))
    assert len(d.items) == 2
    vague = d.items[1]
    assert vague.quantity is None and vague.grade is None and vague.straight is None
    c = codes(validate_order(d, TODAY))
    assert {"bend_shape_missing", "qty_missing", "contact_missing",
            "project_missing", "fulfillment_method_missing", "date_missing", "grade_missing", "item_hedged",
            "bend_unspecified"} <= c


def test_phone_transcript_duplicates_conflicts_and_unparsed_lines():
    d = TextOrderExtractor().extract(OrderSource(SourceKind.PHONE_TRANSCRIPT, raw_text=text("phone_transcript.txt")))
    assert d.fulfillment.method.value == "pickup" and d.fulfillment.requested_date == "2030-11-20"
    c = codes(validate_order(d, TODAY))
    assert {"item_duplicate", "mark_conflict", "qty_missing"} <= c
    assert d.items[-1].raw_text.startswith("Caller says")   # kept, not dropped


def test_form_adapter_and_malformed_form():
    d = FormOrderAdapter().extract(OrderSource(SourceKind.CNSTRUCT_FORM), form())
    assert validate_order(d, TODAY) == []
    with pytest.raises(ValueError):
        FormOrderAdapter().extract(OrderSource(SourceKind.CNSTRUCT_FORM), {"customer_name": "X", "evil": 1})
    bad = form()
    bad["items"][0].update(quantity="lots", bar_size="#13", length="twenty")
    d = FormOrderAdapter().extract(OrderSource(SourceKind.CNSTRUCT_FORM), bad)
    assert {"qty_missing", "size_invalid", "length_missing"} <= codes(validate_order(d, TODAY))


def test_missing_bend_dimensions_flagged():
    f = form()
    f["items"][1]["bend_dims"] = {}
    d = FormOrderAdapter().extract(OrderSource(SourceKind.CNSTRUCT_FORM), f)
    assert "bend_dims_missing" in codes(validate_order(d, TODAY))
    f["items"][1].pop("shape_code")
    d = FormOrderAdapter().extract(OrderSource(SourceKind.CNSTRUCT_FORM), f)
    assert "bend_unspecified" in codes(validate_order(d, TODAY))


def test_delivery_without_address_and_ambiguous_date():
    f = form()
    f.update(method="delivery", requested_date="next Thursday")
    d = FormOrderAdapter().extract(OrderSource(SourceKind.CNSTRUCT_FORM), f)
    c = codes(validate_order(d, TODAY))
    assert {"delivery_address_missing", "date_ambiguous"} <= c


def test_from_dict_rejects_unknown_fields():
    with pytest.raises(ValueError):
        OrderDraft.from_dict({"source": {"kind": "email"}, "customer": {"name": "x", "ssn": "1"}})
    with pytest.raises(ValueError):
        OrderDraft.from_dict({"source": {"kind": "fax"}})


# ── workflow ─────────────────────────────────────────────────────────────────

def test_happy_path_with_audit_and_no_submission(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    assert rec["status"] == "needs_review" and rec["issues"] == []
    oid = rec["order_id"]
    rec = store.approve(APPROVER, oid, rec["version"], today=TODAY)
    assert rec["status"] == "approved" and rec["approved_by"] == "u_approver"
    report = store.dry_run(oid)
    assert report["ok"] and report["dry_run"] and report["submitted"] is False
    assert report["entry"]["lines"][1]["DIM_B"] == "6'-0\""
    rec = store.mark_ready(APPROVER, oid, rec["version"])
    assert rec["status"] == "ready_for_entry"
    actions = [e["action"] for e in store.audit(oid)]
    assert actions == ["received", "extracted", "validated", "approved", "ready_for_entry"]


def test_editor_cannot_approve_and_service_cannot_approve(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    with pytest.raises(Forbidden):
        store.approve(EDITOR, rec["order_id"], rec["version"], today=TODAY)
    with pytest.raises(Forbidden):
        store.approve(SERVICE, rec["order_id"], rec["version"], today=TODAY)
    with pytest.raises(Forbidden):
        store.intake(Actor("nobody"), "message", text="x")
    assert store.get(rec["order_id"])["status"] == "needs_review"


def test_errors_block_approval_and_reviews_need_acknowledgement(store):
    rec = store.intake(EDITOR, "message", text=text("message_incomplete.txt"), today=TODAY)
    with pytest.raises(Conflict, match="blocking"):
        store.approve(APPROVER, rec["order_id"], rec["version"], today=TODAY)
    f = form()
    f.pop("po_number")
    rec = store.intake(EDITOR, "cnstruct_form", form=f, today=TODAY)
    with pytest.raises(Conflict, match="po_missing"):
        store.approve(APPROVER, rec["order_id"], rec["version"], today=TODAY)
    with pytest.raises(Conflict, match="request_type_unknown"):   # no PO: RFQ or order is not clear
        store.approve(APPROVER, rec["order_id"], rec["version"], acknowledged=["po_missing"], today=TODAY)
    rec = store.approve(APPROVER, rec["order_id"], rec["version"],
                        acknowledged=["po_missing", "request_type_unknown"], today=TODAY)
    assert rec["status"] == "approved"


def test_edit_records_field_diff_and_revokes_approval(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    oid = rec["order_id"]
    rec = store.approve(APPROVER, oid, rec["version"], today=TODAY)
    items = rec["draft"]["items"]
    items[0]["quantity"] = 55
    rec = store.edit(EDITOR, oid, rec["version"], {"items": items}, reason="customer called", today=TODAY)
    assert rec["status"] == "needs_review" and rec["approved_by"] is None
    assert rec["draft"]["provenance"]["items[0].quantity"]["method"] == "human"
    ev = store.audit(oid)[-1]
    assert ev["action"] == "edited" and ev["details"]["approval_revoked"] is True
    assert ev["details"]["changes"] == [{"field": "items[0].quantity", "before": 50, "after": 55}]


def test_stale_version_and_malformed_edit(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    with pytest.raises(Conflict):
        store.edit(EDITOR, rec["order_id"], rec["version"] - 1, {"special_instructions": "x"})
    with pytest.raises(FrontDeskError):
        store.edit(EDITOR, rec["order_id"], rec["version"], {"customer": {"bogus": 1}})
    with pytest.raises(FrontDeskError):
        store.edit(EDITOR, rec["order_id"], rec["version"], {"status": "approved"})
    assert store.get(rec["order_id"])["version"] == rec["version"]


def test_rejected_draft_is_terminal(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    oid = rec["order_id"]
    with pytest.raises(FrontDeskError):
        store.reject(APPROVER, oid, rec["version"], "  ")
    rec = store.reject(APPROVER, oid, rec["version"], "customer cancelled")
    assert rec["status"] == "rejected"
    for fn in (lambda: store.approve(APPROVER, oid, rec["version"], today=TODAY),
               lambda: store.edit(EDITOR, oid, rec["version"], {"special_instructions": "x"}),
               lambda: store.mark_ready(APPROVER, oid, rec["version"])):
        with pytest.raises(Conflict):
            fn()
    assert store.dry_run(oid)["ok"] is False


def test_duplicate_order_flagged(store):
    store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    assert "order_possible_duplicate" in codes(rec["issues"])


def test_audit_log_is_append_only(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    con = sqlite3.connect(store.db_path)
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM fd_audit WHERE order_id=?", (rec["order_id"],))
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE fd_audit SET actor='x'")


def test_mock_refuses_unapproved_and_reports_gaps(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    assert store.dry_run(rec["order_id"])["ok"] is False   # not approved
    f = form()
    f.pop("account_number")
    f["special_instructions"] = "call before delivery"
    rec = store.intake(EDITOR, "cnstruct_form", form=f, today=TODAY)
    rec = store.approve(APPROVER, rec["order_id"], rec["version"],
                        acknowledged=["order_possible_duplicate"], today=TODAY)
    rep = store.dry_run(rec["order_id"])
    assert rep["ok"] is False and "CUST_ACCT" in rep["missing_mappings"]
    assert "special_instructions" in rep["unsupported_fields"]
    with pytest.raises(Conflict, match="CUST_ACCT"):
        store.mark_ready(APPROVER, rec["order_id"], rec["version"])


def test_mock_module_has_no_io_capabilities():
    import ast
    tree = ast.parse(Path(pinnacle_mock.__file__).read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert mods <= {"__future__", "dataclasses", "typing", "schema", "validation"}
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert not calls & {"open", "exec", "eval", "__import__"}


def test_no_customer_data_in_logs(store, caplog):
    caplog.set_level("DEBUG", logger="cnstruct.frontdesk")
    store.intake(EDITOR, "email", text=text("email_complete.txt"), today=TODAY)
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert joined and "Example Builders" not in joined and "dana@" not in joined


# ── HTTP + server-side authorization ─────────────────────────────────────────

def test_http_authorization(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    base = "/api/v1/admin/frontdesk/orders"
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="1",
                        CNSTRUCT_ADMIN_IDS="admin_d,user_b",
                        CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d",
                        CNSTRUCT_FRONTDESK_EDITOR_IDS="user_b") as c:
        body = {"source_kind": "cnstruct_form", "form": form()}
        assert c.post(base, json=body).status_code == 401
        assert c.post(base, json=body, headers=bearer("user_a")).status_code == 403   # not staff
        r = c.post(base, json=body, headers=bearer("user_b"))
        assert r.status_code == 200, r.text
        oid, ver = r.json()["order_id"], r.json()["version"]
        r = c.post(f"{base}/{oid}/approve", json={"expected_version": ver}, headers=bearer("user_b"))
        assert r.status_code == 403   # editor is not an approver
        r = c.post(f"{base}/{oid}/approve", json={"expected_version": ver}, headers=bearer("admin_d"))
        assert r.status_code == 200 and r.json()["status"] == "approved"
        r = c.get(f"{base}/{oid}/audit", headers=bearer("user_a"))
        assert r.status_code == 403
        r = c.get(f"{base}/{oid}/pinnacle-dry-run", headers=bearer("admin_d"))
        assert r.json()["submitted"] is False
        assert c.post(base, json={"source_kind": "fax", "text": "x"},
                      headers=bearer("admin_d")).status_code == 400


def test_routes_absent_unless_enabled(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    with secured_client(monkeypatch, tmp_path) as c:
        assert c.get("/api/v1/admin/frontdesk/orders", headers=bearer("admin_d")).status_code == 404


# ── pre-merge safety review regressions ──────────────────────────────────────

def test_concurrent_edit_cannot_slip_under_an_approval(tmp_path, monkeypatch):
    """Two API workers share one DB file. A worker's edit landing between an
    approver's version check and the approval write used to be approved
    unseen (lost update). Now the approval holds the write lock: the racing
    edit is refused and the approved content is what the approver saw."""
    import src.frontdesk.workflow as wf
    monkeypatch.setattr(wf, "LOCK_TIMEOUT_S", 0.2)
    a, b = FrontDeskStore(tmp_path / "fd.db"), FrontDeskStore(tmp_path / "fd.db")
    rec = a.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    oid, ver = rec["order_id"], rec["version"]
    orig, outcome = a._validate, {}

    def racing(c, *x, **k):
        items = rec["draft"]["items"]
        items[0]["quantity"] = 999
        try:
            b.edit(EDITOR, oid, ver, {"items": items}, today=TODAY)
            outcome["edit"] = "committed"
        except Conflict:
            outcome["edit"] = "refused"
        return orig(c, *x, **k)

    monkeypatch.setattr(a, "_validate", racing)
    res = a.approve(APPROVER, oid, ver, today=TODAY)
    assert outcome["edit"] == "refused"
    assert res["status"] == "approved" and res["draft"]["items"][0]["quantity"] == 50
    assert "edited" not in [e["action"] for e in a.audit(oid)]


def test_stale_version_refused_by_guarded_update(store):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    store.edit(EDITOR, rec["order_id"], rec["version"], {"special_instructions": "x"}, today=TODAY)
    for fn in (lambda: store.approve(APPROVER, rec["order_id"], rec["version"], today=TODAY),
               lambda: store.reject(APPROVER, rec["order_id"], rec["version"], "r")):
        with pytest.raises(Conflict):
            fn()


def test_db_file_is_owner_only(tmp_path):
    import os
    import stat
    p = tmp_path / "fd.db"
    p.write_bytes(b"")
    os.chmod(p, 0o644)
    FrontDeskStore(p)
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


@pytest.mark.parametrize("change", [
    {"items": [{"line_no": 1, "bend_dims_in": [1]}]},
    {"items": [{"line_no": "a", "quantity": 1}]},
    {"items": [{"line_no": 1, "quantity": "5"}]},
    {"items": [{"line_no": 1, "quantity": True}]},
    {"items": [{"line_no": 1, "shape_code": "1", "bend_dims_in": {"A": "x"}}]},
    {"items": "x"},
    {"special_instructions": 5},
    {"customer": {"name": ["x"]}},
])
def test_wrong_typed_edit_is_refused_not_stored(store, change):
    rec = store.intake(EDITOR, "cnstruct_form", form=form(), today=TODAY)
    with pytest.raises(FrontDeskError):
        store.edit(EDITOR, rec["order_id"], rec["version"], change, today=TODAY)
    assert store.get(rec["order_id"])["version"] == rec["version"]


def test_malformed_form_is_400_not_500(monkeypatch, tmp_path):
    from tests.pro_auth_support import bearer, secured_client
    with secured_client(monkeypatch, tmp_path, CNSTRUCT_FRONTDESK_ENABLED="1",
                        CNSTRUCT_FRONTDESK_APPROVER_IDS="admin_d") as c:
        for patch in ({"bend_dims": [1]}, {"mark": {"x": 1}}):
            f = form()
            f["items"][1].update(patch)
            r = c.post("/api/v1/admin/frontdesk/orders", headers=bearer("admin_d"),
                       json={"source_kind": "cnstruct_form", "form": f})
            assert r.status_code == 400, r.text


def test_no_frontdesk_routes_registered_by_default(monkeypatch, tmp_path):
    from tests.pro_auth_support import secured_client
    with secured_client(monkeypatch, tmp_path) as c:
        paths = [getattr(r, "path", "") for r in c.app.routes]
        assert not [p for p in paths if "frontdesk" in p]
        assert not (tmp_path / "frontdesk.db").exists()
