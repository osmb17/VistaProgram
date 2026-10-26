"""Benchmark input separation: the pages the pipeline may see.

A benchmark case can name the pages that are the PREDICTION input (e.g. the
engineer's sections) and the pages that hold the REFERENCE (e.g. the
estimator's shop barlist printed on the same PDF). The pipeline is only ever
given a PDF built from the prediction pages, so nothing on a reference page
(table values, marks, lengths) can reach the model or the text layer.
This is a benchmark-harness rule, not a production rule: production never
drops shop-drawing pages.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List


def write_prediction_pdf(src_pdf: Path, pages: Iterable[int], out_pdf: Path) -> List[int]:
    """Copy only `pages` (1-based) of `src_pdf` into `out_pdf`. Returns the
    source page numbers in output order (output page i = source pages[i-1])."""
    import fitz  # PyMuPDF

    pages = [int(p) for p in pages]
    src = fitz.open(str(src_pdf))
    try:
        bad = [p for p in pages if p < 1 or p > src.page_count]
        if bad or not pages:
            raise ValueError(f"prediction pages {pages} not in 1..{src.page_count}")
        out = fitz.open()
        for p in pages:
            out.insert_pdf(src, from_page=p - 1, to_page=p - 1)
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        out.save(str(out_pdf))
        out.close()
    finally:
        src.close()
    return pages


def assert_separated(case: dict) -> None:
    """A case must not list a page as both prediction input and reference."""
    both = set(case.get("prediction_pages") or []) & set(case.get("reference_pages") or [])
    if both:
        raise ValueError(f"pages {sorted(both)} are both prediction input and reference")
