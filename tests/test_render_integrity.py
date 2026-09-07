"""
A job must not advertise sheets it cannot open.

"78 sheets ready" is a promise to an estimator. These tests make it a claim
about files that exist and decode, not about a page count — so a page whose
raster never landed is reported at preparation time rather than discovered by
clicking it.
"""

from __future__ import annotations

import json

import pytest

from src.render_integrity import (
    RenderIntegrity,
    check_page_raster,
    raster_path,
    verify_rendered_pages,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 4000


def write_pages(root, pages, *, skip=(), empty=(), corrupt=()):
    d = root / "pages"
    d.mkdir(parents=True, exist_ok=True)
    for p in pages:
        if p in skip:
            continue
        path = raster_path(d, p)
        if p in empty:
            path.write_bytes(b"")
        elif p in corrupt:
            path.write_bytes(b"not a png at all" + b"\x00" * 4000)
        else:
            path.write_bytes(PNG)
    return root


class TestSinglePageChecks:
    def test_a_healthy_raster_is_ok(self, tmp_path):
        write_pages(tmp_path, [1])
        assert check_page_raster(raster_path(tmp_path / "pages", 1)) == "ok"

    def test_states_are_distinguished(self, tmp_path):
        write_pages(tmp_path, [1, 2, 3], empty=(2,), corrupt=(3,))
        d = tmp_path / "pages"
        assert check_page_raster(raster_path(d, 1)) == "ok"
        assert check_page_raster(raster_path(d, 2)) == "empty"
        assert check_page_raster(raster_path(d, 3)) == "corrupt"
        assert check_page_raster(raster_path(d, 9)) == "missing"

    def test_a_stub_file_is_not_accepted_as_a_sheet(self, tmp_path):
        # Half-written files often have a plausible name and a tiny size.
        d = tmp_path / "pages"
        d.mkdir(parents=True)
        raster_path(d, 1).write_bytes(b"\x89PNG\r\n\x1a\n")     # header only
        assert check_page_raster(raster_path(d, 1)) == "empty"


class TestWholeJob:
    def test_a_one_page_job_is_complete(self, tmp_path):
        write_pages(tmp_path, [1])
        r = verify_rendered_pages(tmp_path, 1)
        assert r.complete and r.ok_pages == [1] and r.failed_pages == []
        assert r.summary() == "1 sheet ready"

    def test_a_multi_page_job_is_complete(self, tmp_path):
        write_pages(tmp_path, range(1, 21))
        r = verify_rendered_pages(tmp_path, 20)
        assert r.complete
        assert r.summary() == "20 sheets ready"

    def test_a_missing_middle_raster_is_caught(self, tmp_path):
        """The page-9 shape: everything advertised, one sheet unopenable."""
        write_pages(tmp_path, range(1, 79), skip=(9,))
        r = verify_rendered_pages(tmp_path, 78)
        assert not r.complete
        assert r.missing == [9]
        assert r.failed_pages == [9]
        assert len(r.ok_pages) == 77

    def test_a_corrupt_middle_raster_is_caught(self, tmp_path):
        write_pages(tmp_path, range(1, 79), corrupt=(9,))
        r = verify_rendered_pages(tmp_path, 78)
        assert r.corrupt == [9] and not r.complete

    def test_an_empty_middle_raster_is_caught(self, tmp_path):
        write_pages(tmp_path, range(1, 79), empty=(9,))
        r = verify_rendered_pages(tmp_path, 78)
        assert r.empty == [9] and not r.complete

    def test_healthy_neighbours_stay_usable(self, tmp_path):
        write_pages(tmp_path, range(1, 79), skip=(9,))
        r = verify_rendered_pages(tmp_path, 78)
        # The other 77 sheets are not discarded because one failed.
        assert 8 in r.ok_pages and 10 in r.ok_pages
        assert 9 not in r.ok_pages


class TestTruthfulStatus:
    def test_a_partial_render_never_claims_every_sheet(self, tmp_path):
        write_pages(tmp_path, range(1, 79), skip=(9,))
        summary = verify_rendered_pages(tmp_path, 78).summary()
        # "77 of 78 sheets ready" legitimately contains "78 sheets ready", so
        # what matters is that it never LEADS with the unqualified claim.
        assert not summary.startswith("78 sheets ready")
        assert summary == "77 of 78 sheets ready — page 9 failed to prepare"
        assert "failed to prepare" in summary

    def test_several_failures_are_all_named(self, tmp_path):
        write_pages(tmp_path, range(1, 21), skip=(3,), corrupt=(7,), empty=(11,))
        r = verify_rendered_pages(tmp_path, 20)
        assert r.failed_pages == [3, 7, 11]
        assert "pages 3, 7, 11 failed to prepare" in r.summary()

    def test_the_record_round_trips_as_json(self, tmp_path):
        write_pages(tmp_path, range(1, 5), skip=(2,))
        d = verify_rendered_pages(tmp_path, 4).to_dict()
        assert json.loads(json.dumps(d))["failed_pages"] == [2]
        assert d["complete"] is False
        assert d["ready_pages"] == 3


class TestIndexing:
    def test_page_numbers_are_one_based_and_zero_padded(self, tmp_path):
        write_pages(tmp_path, [1, 9, 10, 78])
        d = tmp_path / "pages"
        assert raster_path(d, 1).name == "page_001.png"
        assert raster_path(d, 9).name == "page_009.png"
        assert raster_path(d, 78).name == "page_078.png"

    def test_an_off_by_one_render_is_reported_not_hidden(self, tmp_path):
        # Rasters written 0-based would leave page 78 missing and produce a
        # stray page_000.png rather than silently passing.
        d = tmp_path / "pages"
        d.mkdir(parents=True)
        for p in range(0, 78):
            (d / f"page_{p:03d}.png").write_bytes(PNG)
        r = verify_rendered_pages(tmp_path, 78)
        assert r.missing == [78]
        assert "page_000.png" in r.unexpected_files
        assert not r.complete

    def test_extra_rasters_are_reported(self, tmp_path):
        write_pages(tmp_path, range(1, 5))
        (tmp_path / "pages" / "page_099.png").write_bytes(PNG)
        r = verify_rendered_pages(tmp_path, 4)
        assert r.complete                       # every advertised page is fine
        assert r.unexpected_files == ["page_099.png"]

    def test_an_explicit_page_list_is_honoured(self, tmp_path):
        write_pages(tmp_path, [2, 4])
        r = verify_rendered_pages(tmp_path, 2, page_numbers=[2, 4])
        assert r.complete and r.ok_pages == [2, 4]


class TestLargeSets:
    @pytest.mark.parametrize("n", [78, 200])
    def test_a_full_set_verifies(self, tmp_path, n):
        write_pages(tmp_path, range(1, n + 1))
        r = verify_rendered_pages(tmp_path, n)
        assert r.complete and len(r.ok_pages) == n

    @pytest.mark.parametrize("n", [78, 200])
    def test_one_bad_sheet_in_a_full_set_is_found(self, tmp_path, n):
        bad = n // 2
        write_pages(tmp_path, range(1, n + 1), corrupt=(bad,))
        r = verify_rendered_pages(tmp_path, n)
        assert r.failed_pages == [bad]
        assert len(r.ok_pages) == n - 1


class TestDegenerate:
    def test_no_pages_directory_reports_every_page_missing(self, tmp_path):
        r = verify_rendered_pages(tmp_path, 3)
        assert r.missing == [1, 2, 3] and not r.complete

    def test_zero_expected_pages_is_not_complete(self, tmp_path):
        assert verify_rendered_pages(tmp_path, 0).complete is False

    def test_an_empty_result_summarises_safely(self):
        assert isinstance(RenderIntegrity().summary(), str)
