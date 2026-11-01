Fixtures for the PRO drawing-overlay prototype (src/drawing_overlay.py). Read-only copies; nothing here feeds extraction or engines.

- page_G06.png / page_G07.png — PRO's own page rasters (2481x3508, frame in ocr_*.json), byte-identical across
  out/live_comparison/G06/opus55_r2*, out/prod_client_smoke/G06 (sha 69eba9b4…) and out/live_comparison/G07/opus55, replay_final (sha c1b3b0ba…).
- ocr_G06.json / ocr_G07.json — tesseract 5.3.4 `--psm 11 tsv` words on those rasters (conf > 0), with the raster sha256 and frame.
  Recorded so tests need no tesseract.
- barlist_G06.csv — copy of out/live_comparison/G06/opus55_r2_replay_final/vista_out/barlist.csv (replay of g06_opus55_r2).
- barlist_G07.csv — copy of out/live_comparison/G07/replay_final/vista_out/barlist.csv (replay of g07_opus55).
- spec.json — per reinforcement family: the callout words to look for, the barlist row (BarSize + BarShape) it belongs to,
  and the model's row_bbox as returned (for comparison only). No coordinates are authored here.
