Recorded claude-opus-5-5 response (effort high) for blind_tests/G07/drawing.pdf
(sha256 ec5f44c3…), live run `out/live_comparison/G07/opus55` on 2026-10-13, Vista be7b013.
`params_rectangular_cage.json` is copied verbatim from that run's
`debug/calls/*_params_rectangular_cage/response_parsed.json`; the original is unchanged.

The model left top_clear / bottom_clear / side_cover / tie_ear blank and put
"FOR REBAR BENDS, HOOKS, LAPS, AND COVER, SEE (1/S3.1)" in `cover_notes` (not `notes`),
which the deferral scan did not read: the four fields came out COMPANY_STANDARD instead
of UNRESOLVED-pending-1/S3.1. The red typed "5ft 3in" is labelled MARKUP.
