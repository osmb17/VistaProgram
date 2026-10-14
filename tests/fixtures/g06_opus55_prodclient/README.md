Recorded claude-opus-5-5 response from the first PRODUCTION-client smoke test on
blind_tests/G06/drawing.pdf (Mac, 2026-10-14, `python -m src.cli run`, effort high +
14000 thinking headroom, default retrieval corpus). Copied verbatim from
out/prod_client_smoke/G06/vista_out/debug/calls/*_bar_takeoff_page_1/response_parsed.json.

Unlike the r2 benchmark read, Opus put the 11'-0" overall dimension in
cage_depth.candidates (DESIGN, source "overall ... (includes 1'-0" to base plate)")
instead of in the source_ref text, which the resolver treated as a CONFLICT and the
cage was ENGINE_REFUSED. It also did not read the 2" top clear (only a cover note saying
a 2" CLEAR near the top is unclear) or the 1 1/2 finishing turns.
