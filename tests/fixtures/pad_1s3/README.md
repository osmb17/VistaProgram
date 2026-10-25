# pad_1s3 fixtures (1.s3.concrete.pad.plans.pdf, AT&T walk-up-cabinet pad, detail 1/S3)

Live PRO answers from claude-opus-5-5, 2026-10-24, exact cache off.

- `vision_structure.json`: main Vision structure, baseline run at 9df47bf.
  The source PDF carries estimator markup ("@12oc mk 400 and/or mk 401", "@12oc mk 402 and mk 403"),
  and the model read the 402/403 markup as footing callouts.
- `params_live_baseline.json`: equipment_pad params at 9df47bf (no `edge_depth_chain` field yet).
  `edge_depth_total` is empty: correct, because no single total-depth dimension is drawn.
- `params_live_chain.json`: equipment_pad params after `edge_depth_chain` was added.
  The model reads the drawn string 4" MIN (top of pad to grade) + 1'-0" (grade to bottom of edge).

Reference: data/gold/barlistexpected/1.s3.concrete.pad.barlist.pdf. It is a provisional
transcription (benchmark/expected/pad_1s3.expected.json), and its counts are pending Dane.
