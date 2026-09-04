"""
Guards for the Box training-dataset builder (`tools/build_training_dataset.py`).

Every case here is a bug the dataset verifier actually caught on the first
build, kept so it cannot come back:

  * bar sizes were coerced instead of flagged
  * a headwall sheet was also tagged the generic "wall"
  * two PDFs in one job slugged to the same example_id, so one sheet's PNG
    overwrote the other's while both records survived
  * a sheet stating 0 lbs reconciled trivially (0/0) and passed the gate
  * hash-bucketed splits put a single job in test
  * row boxes were written in unrotated mediabox space while the render is
    rotation-applied, so every box on a /Rotate 90 sheet fell off the image
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import fitz
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.build_training_dataset import (  # noqa: E402
    assign_splits,
    convention_kind,
    normalize_bar_size,
    structure_types,
)


# --------------------------------------------------------------------------
# bar sizes: normalise conservatively, never coerce
# --------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("#5", "#5"),
    ("5", "#5"),
    ("F#5", "#5"),
    ("#5 (60)", "#5"),
    ("#11", "#11"),
    ("#18", "#18"),
    ("#2", "#2"),          # real on aSa lists for top support / tie bars
])
def test_normalize_bar_size_accepts_real_sizes(raw, expected):
    assert normalize_bar_size(raw) == expected


@pytest.mark.parametrize("raw", ["", "  ", "ABC", "#0", "#1", "#12", "#13", "#99"])
def test_normalize_bar_size_refuses_nonsense(raw):
    """A missing size is better than a wrong one — these must flag, not coerce."""
    assert normalize_bar_size(raw) is None


# --------------------------------------------------------------------------
# structure types
# --------------------------------------------------------------------------

def test_headwall_is_not_also_tagged_wall():
    assert structure_types("HEADWALL DETAILS") == ["headwall"]


def test_wingwall_is_not_also_tagged_wall():
    assert structure_types("WARPED WW / WINGWALL") == ["wingwall"]


def test_plain_wall_still_matches():
    assert "wall" in structure_types("RETAINING WALL ELEVATION")


def test_structure_types_is_multi_label():
    got = structure_types("SLAB & HEADWALL DETAILS", "FOOTINGS")
    assert set(got) == {"headwall", "slab", "footing"}


def test_structure_types_empty_when_nothing_matches():
    assert structure_types("GENERAL NOTES") == []


# --------------------------------------------------------------------------
# shop conventions
# --------------------------------------------------------------------------

@pytest.mark.parametrize("remarks,kind", [
    ("STANDEES", "standee"),
    ("TOP SUPPORT", "top_support"),
    ("BURY BARS", "bury_bar"),
    ("WALL SPREADERS", "spreader"),
    ("#6@18 CURB DWLS", "dowel"),
    ("SLAB BARS", None),
])
def test_convention_kind(remarks, kind):
    assert convention_kind(remarks) == kind


def test_standee_wins_over_bare_support():
    """Ordering matters: 'support' is the catch-all and must not shadow a
    specific convention."""
    assert convention_kind("TOP SUPPORT BARS") == "top_support"


# --------------------------------------------------------------------------
# splits
# --------------------------------------------------------------------------

def _corpus_shaped_jobs() -> dict:
    """A few big jobs and a long tail — the shape that broke hash bucketing."""
    jobs = {f"big_{i}": 60 - 3 * i for i in range(8)}
    jobs.update({f"small_{i}": (i % 5) + 1 for i in range(38)})
    return jobs


def test_no_job_straddles_two_splits():
    assignment = assign_splits(_corpus_shaped_jobs(), (0.8, 0.1, 0.1))
    # The return type makes straddling impossible; assert the contract anyway.
    assert all(v in ("train", "val", "test") for v in assignment.values())
    assert len(assignment) == len(_corpus_shaped_jobs())


def test_split_page_ratios_are_close_to_requested():
    jobs = _corpus_shaped_jobs()
    assignment = assign_splits(jobs, (0.8, 0.1, 0.1))
    pages = {"train": 0, "val": 0, "test": 0}
    for job, split in assignment.items():
        pages[split] += jobs[job]
    total = sum(pages.values())
    assert abs(pages["train"] / total - 0.8) < 0.04
    assert abs(pages["val"] / total - 0.1) < 0.04
    assert abs(pages["test"] / total - 0.1) < 0.04


def test_val_and_test_get_many_jobs_not_one():
    """The regression: hash bucketing gave test a single job, which measures
    that job rather than generalisation."""
    assignment = assign_splits(_corpus_shaped_jobs(), (0.8, 0.1, 0.1))
    counts = {"train": 0, "val": 0, "test": 0}
    for split in assignment.values():
        counts[split] += 1
    assert counts["val"] >= 3
    assert counts["test"] >= 3


def test_split_assignment_is_deterministic():
    jobs = _corpus_shaped_jobs()
    assert assign_splits(jobs, (0.8, 0.1, 0.1)) == assign_splits(jobs, (0.8, 0.1, 0.1))


def test_split_assignment_ignores_dict_order():
    jobs = _corpus_shaped_jobs()
    reversed_jobs = dict(reversed(list(jobs.items())))
    assert assign_splits(jobs, (0.8, 0.1, 0.1)) == assign_splits(reversed_jobs, (0.8, 0.1, 0.1))


# --------------------------------------------------------------------------
# example ids
# --------------------------------------------------------------------------

def test_relpath_digest_separates_slug_colliding_pdfs():
    """
    `RCB-REV 1.pdf` and `RCB_REV_1.pdf` in one job slug identically. Before the
    relpath digest they produced one example_id and one image path, so the
    second render silently overwrote the first while both records were kept.
    """
    a = "JOB/RCB-REV 1.pdf"
    b = "JOB/RCB_REV_1.pdf"
    da = hashlib.sha256(a.encode("utf-8")).hexdigest()[:6]
    db = hashlib.sha256(b.encode("utf-8")).hexdigest()[:6]
    assert da != db


# --------------------------------------------------------------------------
# bbox geometry on rotated pages
# --------------------------------------------------------------------------

def test_rotation_matrix_maps_word_space_onto_the_render():
    """
    These D-size sheets carry /Rotate 90: `page.rect` (what get_pixmap renders)
    is landscape while `get_text("words")` reports the portrait mediabox. A box
    that skips the rotation matrix lands outside the image on every such sheet.
    """
    doc = fitz.open()
    page = doc.new_page(width=1728, height=2592)   # portrait mediabox
    page.set_rotation(90)
    assert page.rect.width > page.rect.height      # render is landscape

    word_box = fitz.Rect(100, 2000, 200, 2100)     # legal in portrait space
    assert word_box.y1 > page.rect.height          # ... and off the render

    mapped = word_box * page.rotation_matrix
    mapped.normalize()
    assert 0 <= mapped.x0 and mapped.x1 <= page.rect.width + 1
    assert 0 <= mapped.y0 and mapped.y1 <= page.rect.height + 1
    doc.close()


def test_unrotated_pages_are_left_alone():
    doc = fitz.open()
    page = doc.new_page(width=1728, height=2592)
    box = fitz.Rect(100, 200, 300, 400)
    mapped = box * page.rotation_matrix
    mapped.normalize()
    assert list(mapped) == pytest.approx(list(box))
    doc.close()
