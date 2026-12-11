"""Inlet read over every inlet page (docs/superpowers/specs/2026-12-03-inlet-multipage-read-design.md).
Synthetic pages and a fake client; no model calls."""
from __future__ import annotations

from PIL import Image

from src import inlet_read as ir
from src import pipeline
from src.bar_takeoff import convert_barlist_to_records
from tests.test_inlet_read import _Block, _Resp, _d, _inlet, _words

_FIVE_0 = {**_d("5'-0\""), "how": "printed"}


class _Pages:
    """Answers each call with the next reply; a reply of None is an API error."""
    def __init__(self, *replies):
        self.replies, self.calls, self.messages = list(replies), [], self

    def create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if r is None:
            raise RuntimeError("boom")
        return r


def _ok(*inlets):
    return _Resp([_Block("tool_use", name="inlet_data", input={"inlets": list(inlets), "missing": []})])


def _job(tmp_path, page_nos):
    imgs, words = {}, {}
    for n in page_nos:
        p = tmp_path / f"p{n}.png"
        Image.new("RGB", (400, 300), "white").save(p)
        imgs[n], words[n] = p, _words("DRAINAGE", "INLET", "SCHEDULE", "TYPE", "G1", "INLET")
    words[1] = _words("GENERAL", "NOTES")
    return imgs, words


def _read(tmp_path, pages, *replies):
    client = _Pages(*replies)
    out = ir.read_inlets(client, "m", *_job(tmp_path, pages), None)
    return out, client


def _by_ref(out):
    return {s["structure_ref"]: s for s in out["structures"]}


def test_inlets_on_two_pages_are_both_solved_each_with_its_page(tmp_path):
    out, client = _read(tmp_path, [1, 2, 3], _ok(_inlet(mark="DI-1")), _ok(_inlet(mark="DI-7", height=_FIVE_0)))
    assert len(client.calls) == 2
    s = _by_ref(out)
    assert (s["DI-1"]["page_number"], s["DI-7"]["page_number"]) == (2, 3)
    assert out["pages"] == [2, 3] and out["page"] == 2
    assert not any("not read" in n for n in out["notes"])


def test_the_same_mark_with_the_same_values_on_two_pages_counts_once(tmp_path):
    out, _ = _read(tmp_path, [2, 3], _ok(_inlet(mark="DI-1")), _ok(_inlet(mark="DI-1")))
    assert len(out["structures"]) == 1
    assert out["structures"][0]["caltrans_params"]["structure_count"] == 1


def test_the_same_mark_with_different_heights_on_two_pages_is_not_solved(tmp_path):
    out, _ = _read(tmp_path, [2, 3], _ok(_inlet(mark="DI-1")), _ok(_inlet(mark="DI-1", height=_FIVE_0)))
    assert out["structures"] == []
    note = next(n for n in out["notes"] if n.startswith("DI-1"))
    assert "twice" in note and "pages 2, 3" in note


def test_identical_inlets_on_two_pages_group_with_a_count_that_names_the_pages(tmp_path):
    out, _ = _read(tmp_path, [2, 3], _ok(_inlet(mark="DI-1")), _ok(_inlet(mark="DI-2")))
    (s,) = out["structures"]
    p = s["caltrans_params"]
    assert p["structure_count"] == 2 and p["count_trust"] == "INFERRED"
    assert "page(s) 2, 3" in p["count_evidence"] and s["page_number"] == 2


def test_every_inlet_page_is_read_with_no_fixed_page_limit(tmp_path):
    replies = [_ok(_inlet(mark=f"DI-{n}")) for n in range(2, 10)]
    out, client = _read(tmp_path, list(range(2, 10)), *replies)
    assert len(client.calls) == 8 and out["pages"] == list(range(2, 10))
    assert not any("not read" in n for n in out["notes"])


def test_pages_left_when_the_budget_runs_out_are_named_not_read(tmp_path):
    client = _Pages(*[_ok(_inlet(mark=f"DI-{n}")) for n in range(2, 7)])
    left = iter([True, True, False])
    out = ir.read_inlets(client, "m", *_job(tmp_path, [2, 3, 4, 5, 6]), None, can_read=lambda: next(left))
    assert len(client.calls) == 2 and out["pages"] == [2, 3]
    note = next(n for n in out["notes"] if "not read" in n)
    assert "page(s) 4, 5, 6" in note and "budget" in note


def test_a_page_that_fails_reads_nothing_and_the_others_still_count(tmp_path):
    out, _ = _read(tmp_path, [2, 3], None, _ok(_inlet(mark="DI-7")))
    assert [s["structure_ref"] for s in out["structures"]] == ["DI-7"]
    assert out["pages"] == [3]
    assert any("page 2" in n and "could not be read" in n for n in out["notes"])


def test_every_page_failing_reads_nothing(tmp_path):
    out, _ = _read(tmp_path, [2, 3], None, _Resp([_Block("text", text="no tool")]))
    assert out["structures"] == [] and out["pages"] == []


def test_rows_and_review_items_carry_their_own_page(tmp_path):
    gt1 = _inlet(mark="DI-9", inlet_type={"value": "GT1", "verbatim": "TYPE GT1"})
    out, _ = _read(tmp_path, [2, 3], _ok(_inlet(mark="DI-1")), _ok(_inlet(mark="DI-7", height=_FIVE_0), gt1))
    bars, items = pipeline._inlet_bars(out, "J1")
    pages = {b.structure_ref: b.page_number for b in bars}
    assert pages == {"DI-1": 2, "DI-7": 3}
    gt = next(i for i in items if "GT1" in i["reason"])
    assert gt["page_number"] == 3


def _row(label, page):
    return list(convert_barlist_to_records([{"structure_ref": "S1", "structure_label": label, "bars": [
        {"quantity": 8, "bar_size": "#4", "length": "3-0", "bar_type": "fixed_qty", "location": "walls",
         "evidence_text": "#4 @ 12\" EW"}]}], "J", page))


def test_the_double_count_hold_covers_every_read_page(tmp_path):
    out, _ = _read(tmp_path, [2, 3], _ok(_inlet(mark="DI-1")), _ok(_inlet(mark="DI-7", height=_FIVE_0)))
    held = lambda b: "possible_inlet_duplicate" in (b.needs_review_reason or "")  # noqa: E731
    assert held(pipeline._hold_inlet_repeats(_row("Drain inlet", 3), out)[0])
    assert not held(pipeline._hold_inlet_repeats(_row("Drain inlet", 4), out)[0])


def test_a_broken_page_image_is_named_and_the_other_pages_still_count(tmp_path):
    imgs, words = _job(tmp_path, [2, 3])
    imgs[2].write_bytes(b"not an image")
    out = ir.read_inlets(_Pages(_ok(_inlet(mark="DI-7"))), "m", imgs, words, None)
    assert [s["structure_ref"] for s in out["structures"]] == ["DI-7"]
    assert any("page 2" in n and "could not be read" in n for n in out["notes"])


def test_failed_and_unread_page_notes_become_review_items_on_their_own_page(tmp_path):
    client = _Pages(None, _ok(_inlet(mark="DI-3")))
    left = iter([True, True, False])
    out = ir.read_inlets(client, "m", *_job(tmp_path, [2, 3, 4]), None, can_read=lambda: next(left))
    _, items = pipeline._inlet_bars(out, "J1")
    page_of = {i["reason"].split(":", 1)[0]: i["page_number"] for i in items}
    assert page_of["page 2"] == 2 and page_of["inlet wording also on page(s) 4"] == 4


def test_the_prepass_stops_reading_pages_when_the_job_budget_is_spent(tmp_path, monkeypatch):
    from types import SimpleNamespace
    ex = SimpleNamespace(_token_budget=1000, _tokens_used=0)
    assert pipeline._inlet_budget_left(ex)()
    ex._tokens_used = 1000
    assert not pipeline._inlet_budget_left(ex)()
    assert pipeline._inlet_budget_left(SimpleNamespace())()          # no budget set: no stop
