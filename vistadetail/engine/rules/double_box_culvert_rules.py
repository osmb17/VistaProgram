"""
Rules: Double Box Culvert (D81) v1.0
Caltrans Standard Plan D81 — CIP reinforced concrete double box culvert.

Two parallel barrels share a common center wall.
Bar marks use "D" prefix (DA1, DA2, DB1, DB2, DE1, DF1, DH1, DI1)
to distinguish from D80 single box (A1, A2, B1, E1, F1, H1, I1).

Table source: Caltrans Standard Plan D81 (2025 edition), confirmed correct
by user review 2026-05.

NOTE — items flagged for Dane review:
  • (7, 6, 10) Bm=37" (3'-1") — looks low vs adjacent rows; confirm from plan.
  • (14, 14, 10) Bm=67" (5'-7") — lower than other span-14 rows; confirm.
  • DI1 location: plan section shows i-bars near roof slab at S/4. Placement
    in invert slab is uncertain — currently roof-only. Confirm with Dane.
  • DF1 SHORT f-bar: Note 5 on D81 says spacing shown is between long and
    short f-bars. SHORT bar geometry (reduced length at corners) not yet
    implemented — only LONG bars are generated. Confirm geometry with Dane/D82.
"""

from __future__ import annotations

import math

from vistadetail.engine.hooks import bend_reduce, crsi_hook_ag
from vistadetail.engine.reasoning_logger import ReasoningLogger
from vistadetail.engine.schema import BarRow, Params

# ---------------------------------------------------------------------------
# D81 Table — (span_ft, height_ft, cover_ft) → dimensions
#
# Columns:
#   T1      roof slab thickness (in)
#   T2      wall thickness (in)
#   T3      invert slab thickness (in)
#   a_size  a-bar (C-bar) size
#   a_sp    a-bar spacing (in)
#   b_size  b-bar (L-bar) size
#   b_sp    b-bar spacing (in)
#   e_size  e-bar (straight vertical) size
#   e_sp    e-bar spacing (in)
#   f_size  f-bar (transverse) size
#   f_sp    f-bar spacing (in)
#   h_size  h-bar (horiz longitudinal) size
#   h_sp    h-bar spacing (in)
#   B_in    b-bar outer-wall leg (inches, converted from ft-in on D81 plan)
#   Bm_in   b-bar center-wall leg (inches, converted from ft-in on D81 plan)
# ---------------------------------------------------------------------------
_D81_TABLE: dict = {
    # ---- SPAN 4' ----
    (4, 2, 10):  {"T1":  8.0, "T2":  6.0, "T3":  7.0,
                  "a_size": "#4", "a_sp":  5.0, "b_size": "#4", "b_sp":  5.5,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#5", "f_sp":  4.5,
                  "h_size": "#4", "h_sp":  6.0, "B_in": 32.0, "Bm_in": 29.0},
    (4, 2, 20):  {"T1":  8.5, "T2":  6.5, "T3":  9.5,
                  "a_size": "#4", "a_sp":  5.5, "b_size": "#4", "b_sp":  6.5,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#5", "f_sp":  4.5,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 30.0, "Bm_in": 34.0},
    (4, 3, 10):  {"T1":  8.0, "T2":  6.5, "T3":  7.0,
                  "a_size": "#4", "a_sp":  5.0, "b_size": "#4", "b_sp":  6.0,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#5", "f_sp":  4.5,
                  "h_size": "#4", "h_sp":  7.5, "B_in": 32.0, "Bm_in": 33.0},
    (4, 3, 20):  {"T1":  8.5, "T2":  7.0, "T3":  9.5,
                  "a_size": "#4", "a_sp":  5.5, "b_size": "#4", "b_sp":  6.0,
                  "e_size": "#4", "e_sp": 12.5, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 31.0, "Bm_in": 34.0},
    (4, 4, 10):  {"T1":  8.0, "T2":  7.0, "T3":  7.0,
                  "a_size": "#4", "a_sp":  5.0, "b_size": "#5", "b_sp":  6.5,
                  "e_size": "#4", "e_sp":  9.5, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  8.0, "B_in": 34.0, "Bm_in": 34.0},
    (4, 4, 20):  {"T1":  8.5, "T2":  8.0, "T3":  9.5,
                  "a_size": "#4", "a_sp":  5.5, "b_size": "#4", "b_sp":  6.0,
                  "e_size": "#4", "e_sp":  9.5, "f_size": "#6", "f_sp":  4.5,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 32.0, "Bm_in": 34.0},

    # ---- SPAN 5' ----
    (5, 2, 10):  {"T1":  7.5, "T2":  6.0, "T3":  7.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#4", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#6", "f_sp":  4.5,
                  "h_size": "#4", "h_sp":  6.0, "B_in": 34.0, "Bm_in": 35.0},
    (5, 2, 20):  {"T1": 10.0, "T2":  6.5, "T3": 11.0,
                  "a_size": "#4", "a_sp":  5.5, "b_size": "#4", "b_sp":  5.5,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 33.0, "Bm_in": 36.0},
    (5, 3, 10):  {"T1":  7.5, "T2":  6.5, "T3":  7.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#4", "b_sp":  5.5,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#6", "f_sp":  4.5,
                  "h_size": "#4", "h_sp":  6.0, "B_in": 34.0, "Bm_in": 35.0},
    (5, 3, 20):  {"T1": 10.0, "T2":  7.5, "T3": 11.0,
                  "a_size": "#4", "a_sp":  5.5, "b_size": "#4", "b_sp":  6.0,
                  "e_size": "#4", "e_sp": 11.0, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 34.0, "Bm_in": 37.0},
    (5, 4, 10):  {"T1":  8.0, "T2":  7.5, "T3":  8.0,
                  "a_size": "#5", "a_sp":  6.0, "b_size": "#4", "b_sp":  5.5,
                  "e_size": "#4", "e_sp": 11.0, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  6.0, "B_in": 35.0, "Bm_in": 36.0},
    (5, 4, 20):  {"T1": 10.0, "T2":  8.0, "T3": 11.0,
                  "a_size": "#4", "a_sp":  5.5, "b_size": "#4", "b_sp":  5.5,
                  "e_size": "#4", "e_sp": 10.0, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 34.0, "Bm_in": 37.0},
    (5, 5, 10):  {"T1":  8.0, "T2":  8.0, "T3":  8.0,
                  "a_size": "#5", "a_sp":  6.0, "b_size": "#5", "b_sp":  5.5,
                  "e_size": "#4", "e_sp":  8.5, "f_size": "#6", "f_sp":  6.0,
                  "h_size": "#4", "h_sp":  6.5, "B_in": 39.0, "Bm_in": 38.0},
    (5, 5, 20):  {"T1": 10.0, "T2":  9.5, "T3": 11.0,
                  "a_size": "#4", "a_sp":  5.5, "b_size": "#4", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  8.0, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 37.0, "Bm_in": 38.0},

    # ---- SPAN 6' ----
    (6, 3, 10):  {"T1":  7.5, "T2":  6.5, "T3":  8.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.5,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  5.0, "B_in": 37.0, "Bm_in": 44.0},
    (6, 3, 20):  {"T1": 12.0, "T2":  7.5, "T3": 12.5,
                  "a_size": "#4", "a_sp":  5.0, "b_size": "#4", "b_sp":  6.0,
                  "e_size": "#4", "e_sp": 11.0, "f_size": "#6", "f_sp":  4.5,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 38.0, "Bm_in": 39.0},
    (6, 4, 10):  {"T1":  7.5, "T2":  7.0, "T3":  8.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#4", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 12.5, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  5.5, "B_in": 37.0, "Bm_in": 44.0},
    (6, 4, 20):  {"T1": 11.5, "T2":  8.5, "T3": 12.5,
                  "a_size": "#4", "a_sp":  5.0, "b_size": "#4", "b_sp":  5.5,
                  "e_size": "#4", "e_sp":  9.5, "f_size": "#6", "f_sp":  4.5,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 37.0, "Bm_in": 40.0},
    (6, 5, 10):  {"T1":  8.0, "T2":  7.5, "T3":  8.5,
                  "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  9.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  6.0, "B_in": 39.0, "Bm_in": 45.0},
    (6, 5, 20):  {"T1": 11.5, "T2": 10.0, "T3": 13.0,
                  "a_size": "#4", "a_sp":  5.0, "b_size": "#4", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  7.5, "f_size": "#6", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 38.0, "Bm_in": 41.0},
    (6, 6, 10):  {"T1":  8.0, "T2":  8.5, "T3":  8.5,
                  "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  4.5,
                  "e_size": "#4", "e_sp":  7.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  6.0, "B_in": 42.0, "Bm_in": 46.0},
    (6, 6, 20):  {"T1": 11.5, "T2": 11.0, "T3": 12.5,
                  "a_size": "#4", "a_sp":  5.0, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  6.5, "f_size": "#6", "f_sp":  4.5,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 44.0, "Bm_in": 41.0},

    # ---- SPAN 7' ----
    (7, 3, 10):  {"T1":  9.0, "T2":  6.5, "T3":  9.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 13.5, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#5", "h_sp":  5.5, "B_in": 40.0, "Bm_in": 46.0},
    (7, 3, 20):  {"T1": 13.5, "T2":  7.5, "T3": 14.0,
                  "a_size": "#4", "a_sp":  6.0, "b_size": "#4", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 11.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 41.0, "Bm_in": 48.0},
    (7, 4, 10):  {"T1":  8.5, "T2":  7.5, "T3":  9.5,
                  "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  6.0,
                  "e_size": "#4", "e_sp": 11.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  5.5, "B_in": 41.0, "Bm_in": 47.0},
    (7, 4, 20):  {"T1": 13.5, "T2":  8.0, "T3": 14.0,
                  "a_size": "#4", "a_sp":  6.0, "b_size": "#4", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 10.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 41.0, "Bm_in": 48.0},
    (7, 5, 10):  {"T1":  8.5, "T2":  7.5, "T3":  9.5,
                  "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 10.5, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  5.5, "B_in": 41.0, "Bm_in": 46.0},
    (7, 5, 20):  {"T1": 13.0, "T2":  9.5, "T3": 14.0,
                  "a_size": "#5", "a_sp":  6.0, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  8.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 43.0, "Bm_in": 46.0},
    (7, 6, 10):  {"T1":  8.5, "T2":  8.5, "T3":  9.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  8.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  6.0,
                  "B_in": 44.0, "Bm_in": 37.0},   # REVIEW: Bm=3'-1" — confirm with Dane
    (7, 6, 20):  {"T1": 13.0, "T2": 11.0, "T3": 14.0,
                  "a_size": "#5", "a_sp":  6.0, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  6.5, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 44.0, "Bm_in": 46.0},
    (7, 7, 10):  {"T1":  8.5, "T2":  9.5, "T3":  9.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#6", "b_sp":  5.5,
                  "e_size": "#4", "e_sp":  6.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  6.5, "B_in": 46.0, "Bm_in": 50.0},
    (7, 7, 20):  {"T1": 13.0, "T2": 13.0, "T3": 14.5,
                  "a_size": "#5", "a_sp":  6.0, "b_size": "#5", "b_sp":  6.0,
                  "e_size": "#4", "e_sp":  5.5, "f_size": "#6", "f_sp":  4.5,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 49.0, "Bm_in": 46.0},

    # ---- SPAN 8' ----
    (8, 4, 10):  {"T1": 10.0, "T2":  6.5, "T3": 10.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 13.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  6.5, "B_in": 44.0, "Bm_in": 49.0},
    (8, 4, 20):  {"T1": 15.0, "T2":  8.0, "T3": 15.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  7.0,
                  "e_size": "#4", "e_sp": 10.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 44.0, "Bm_in": 51.0},
    (8, 5, 10):  {"T1":  9.5, "T2":  7.5, "T3": 10.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp": 11.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  6.5, "B_in": 44.0, "Bm_in": 50.0},
    (8, 5, 20):  {"T1": 15.0, "T2":  9.5, "T3": 15.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  6.0,
                  "e_size": "#4", "e_sp":  8.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 47.0, "Bm_in": 52.0},
    (8, 6, 10):  {"T1":  9.5, "T2":  8.5, "T3": 10.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.5,
                  "e_size": "#4", "e_sp":  9.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  7.0, "B_in": 45.0, "Bm_in": 50.0},
    (8, 6, 20):  {"T1": 14.5, "T2": 11.5, "T3": 16.0,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.5,
                  "e_size": "#4", "e_sp":  6.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 47.0, "Bm_in": 53.0},
    (8, 7, 10):  {"T1":  9.5, "T2":  9.5, "T3": 10.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  7.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp":  7.0, "B_in": 48.0, "Bm_in": 53.0},
    (8, 7, 20):  {"T1": 14.5, "T2": 13.0, "T3": 16.0,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#5", "b_sp":  5.5,
                  "e_size": "#4", "e_sp":  5.5, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 49.0, "Bm_in": 54.0},
    (8, 8, 10):  {"T1":  9.5, "T2": 11.0, "T3": 10.5,
                  "a_size": "#5", "a_sp":  5.5, "b_size": "#6", "b_sp":  5.0,
                  "e_size": "#4", "e_sp":  5.5, "f_size": "#7", "f_sp":  4.5,
                  "h_size": "#4", "h_sp":  7.5, "B_in": 53.0, "Bm_in": 53.0},
    (8, 8, 20):  {"T1": 14.5, "T2": 15.0, "T3": 16.0,
                  "a_size": "#5", "a_sp":  6.5, "b_size": "#5", "b_sp":  5.5,
                  "e_size": "#4", "e_sp":  7.0, "f_size": "#7", "f_sp":  5.0,
                  "h_size": "#4", "h_sp": 13.5, "B_in": 53.0, "Bm_in": 55.0},

    # ---- SPAN 10' ----
    (10,  5, 10): {"T1": 12.0, "T2":  8.5, "T3": 10.5,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  5.5,
                   "e_size": "#4", "e_sp":  9.5, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  7.5, "B_in": 51.0, "Bm_in": 70.0},
    (10,  5, 20): {"T1": 19.0, "T2": 10.0, "T3": 19.0,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  6.0,
                   "e_size": "#4", "e_sp":  7.5, "f_size": "#7", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 53.0, "Bm_in": 57.0},
    (10,  6, 10): {"T1": 12.0, "T2":  8.5, "T3": 10.5,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#4", "e_sp":  9.5, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  7.5, "B_in": 51.0, "Bm_in": 70.0},
    (10,  6, 20): {"T1": 18.5, "T2": 11.5, "T3": 19.0,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  5.5,
                   "e_size": "#4", "e_sp":  6.5, "f_size": "#7", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 55.0, "Bm_in": 57.0},
    (10,  7, 10): {"T1": 11.5, "T2": 10.0, "T3": 10.5,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#6", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  7.5, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.0, "B_in": 51.0, "Bm_in": 70.0},
    (10,  7, 20): {"T1": 18.5, "T2": 12.5, "T3": 19.0,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  6.5,
                   "e_size": "#4", "e_sp":  5.5, "f_size": "#7", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 55.0, "Bm_in": 58.0},
    (10,  8, 10): {"T1": 11.5, "T2": 11.0, "T3": 10.5,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#6", "b_sp":  4.5,
                   "e_size": "#4", "e_sp":  6.5, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.0, "B_in": 52.0, "Bm_in": 73.0},
    (10,  8, 20): {"T1": 18.5, "T2": 14.0, "T3": 19.0,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  5.5,
                   "e_size": "#4", "e_sp":  5.0, "f_size": "#7", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 55.0, "Bm_in": 59.0},
    (10,  9, 10): {"T1": 11.5, "T2": 11.5, "T3": 11.0,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#7", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  5.0, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.0, "B_in": 54.0, "Bm_in": 75.0},
    (10,  9, 20): {"T1": 18.5, "T2": 15.5, "T3": 19.5,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  5.5,
                   "e_size": "#5", "e_sp":  7.0, "f_size": "#7", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 57.0, "Bm_in": 60.0},
    (10, 10, 10): {"T1": 11.5, "T2": 13.0, "T3": 11.0,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#7", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  6.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.5, "B_in": 56.0, "Bm_in": 67.0},
    (10, 10, 20): {"T1": 18.0, "T2": 16.5, "T3": 19.5,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  6.0, "f_size": "#7", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 60.0, "Bm_in": 62.0},

    # ---- SPAN 12' ----
    (12,  6, 10): {"T1": 13.5, "T2":  8.5, "T3": 12.5,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#5", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  9.5, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  7.0, "B_in": 58.0, "Bm_in": 75.0},
    (12,  6, 20): {"T1": 22.0, "T2": 11.5, "T3": 22.0,
                   "a_size": "#6", "a_sp":  5.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#4", "e_sp":  6.0, "f_size": "#8", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 62.0, "Bm_in": 69.0},
    (12,  7, 10): {"T1": 13.5, "T2": 10.0, "T3": 12.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#4", "e_sp":  7.5, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  7.5, "B_in": 58.0, "Bm_in": 76.0},
    (12,  7, 20): {"T1": 22.0, "T2": 13.0, "T3": 22.0,
                   "a_size": "#6", "a_sp":  5.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#4", "e_sp":  5.5, "f_size": "#8", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 62.0, "Bm_in": 70.0},
    (12,  8, 10): {"T1": 13.5, "T2": 11.0, "T3": 12.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#6", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  6.5, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  7.5, "B_in": 58.0, "Bm_in": 76.0},
    (12,  8, 20): {"T1": 22.0, "T2": 14.5, "T3": 22.5,
                   "a_size": "#6", "a_sp":  5.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  7.5, "f_size": "#8", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 63.0, "Bm_in": 71.0},
    (12,  9, 10): {"T1": 13.0, "T2": 12.0, "T3": 12.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#7", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  6.0, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.0, "B_in": 58.0, "Bm_in": 76.0},
    (12,  9, 20): {"T1": 22.0, "T2": 16.0, "T3": 22.5,
                   "a_size": "#6", "a_sp":  5.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  6.5, "f_size": "#8", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 63.0, "Bm_in": 72.0},
    (12, 10, 10): {"T1": 13.0, "T2": 13.0, "T3": 12.5,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#7", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  5.0, "f_size": "#9", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.0, "B_in": 58.0, "Bm_in": 78.0},
    (12, 10, 20): {"T1": 21.5, "T2": 16.5, "T3": 22.5,
                   "a_size": "#6", "a_sp":  5.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  6.0, "f_size": "#8", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 62.0, "Bm_in": 72.0},
    (12, 11, 10): {"T1": 14.5, "T2": 14.5, "T3": 13.5,
                   "a_size": "#5", "a_sp":  5.0, "b_size": "#7", "b_sp":  5.0,
                   "e_size": "#5", "e_sp":  6.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.0, "B_in": 64.0, "Bm_in": 73.0},
    (12, 11, 20): {"T1": 21.5, "T2": 17.5, "T3": 23.0,
                   "a_size": "#6", "a_sp":  5.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  5.0, "f_size": "#8", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 69.0, "Bm_in": 74.0},
    (12, 12, 10): {"T1": 14.5, "T2": 16.0, "T3": 13.5,
                   "a_size": "#5", "a_sp":  5.5, "b_size": "#7", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  5.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  8.0, "B_in": 64.0, "Bm_in": 73.0},
    (12, 12, 20): {"T1": 21.5, "T2": 19.5, "T3": 22.5,
                   "a_size": "#6", "a_sp":  5.5, "b_size": "#6", "b_sp":  5.0,
                   "e_size": "#5", "e_sp":  4.5, "f_size": "#8", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 71.0, "Bm_in": 76.0},

    # ---- SPAN 14' ----
    (14,  8, 10): {"T1": 16.5, "T2": 11.0, "T3": 15.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#5", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  6.5, "f_size": "#9", "f_sp":  5.0,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 66.0, "Bm_in": 81.0},
    (14,  8, 20): {"T1": 25.5, "T2": 14.5, "T3": 25.5,
                   "a_size": "#6", "a_sp":  5.0, "b_size": "#6", "b_sp":  5.5,
                   "e_size": "#5", "e_sp":  7.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 70.0, "Bm_in": 76.0},
    (14,  9, 10): {"T1": 16.5, "T2": 12.0, "T3": 15.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#5", "b_sp":  4.5,
                   "e_size": "#4", "e_sp":  6.0, "f_size": "#9", "f_sp":  5.0,
                   "h_size": "#4", "h_sp":  9.5, "B_in": 67.0, "Bm_in": 81.0},
    (14,  9, 20): {"T1": 25.0, "T2": 16.5, "T3": 25.5,
                   "a_size": "#6", "a_sp":  5.0, "b_size": "#6", "b_sp":  5.5,
                   "e_size": "#5", "e_sp":  6.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 69.0, "Bm_in": 77.0},
    (14, 10, 10): {"T1": 16.0, "T2": 13.5, "T3": 15.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#6", "b_sp":  5.0,
                   "e_size": "#4", "e_sp":  5.0, "f_size": "#9", "f_sp":  5.0,
                   "h_size": "#4", "h_sp":  9.0, "B_in": 67.0, "Bm_in": 82.0},
    (14, 10, 20): {"T1": 25.0, "T2": 16.5, "T3": 25.5,
                   "a_size": "#6", "a_sp":  5.0, "b_size": "#6", "b_sp":  5.5,
                   "e_size": "#5", "e_sp":  6.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 72.0, "Bm_in": 77.0},
    (14, 11, 10): {"T1": 16.0, "T2": 14.5, "T3": 15.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#6", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  7.0, "f_size": "#9", "f_sp":  5.0,
                   "h_size": "#4", "h_sp":  9.5, "B_in": 69.0, "Bm_in": 84.0},
    (14, 11, 20): {"T1": 24.5, "T2": 17.5, "T3": 25.5,
                   "a_size": "#6", "a_sp":  5.0, "b_size": "#6", "b_sp":  5.5,
                   "e_size": "#5", "e_sp":  5.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 71.0, "Bm_in": 78.0},
    (14, 12, 10): {"T1": 16.0, "T2": 16.0, "T3": 15.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#7", "b_sp":  5.0,
                   "e_size": "#5", "e_sp":  6.0, "f_size": "#9", "f_sp":  5.0,
                   "h_size": "#4", "h_sp":  9.5, "B_in": 70.0, "Bm_in": 86.0},
    (14, 12, 20): {"T1": 24.5, "T2": 19.5, "T3": 26.0,
                   "a_size": "#6", "a_sp":  5.0, "b_size": "#6", "b_sp":  5.5,
                   "e_size": "#5", "e_sp":  5.0, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 74.0, "Bm_in": 79.0},
    (14, 13, 10): {"T1": 16.0, "T2": 16.5, "T3": 15.0,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#7", "b_sp":  4.5,
                   "e_size": "#5", "e_sp":  4.5, "f_size": "#9", "f_sp":  5.0,
                   "h_size": "#4", "h_sp":  9.5, "B_in": 73.0, "Bm_in": 87.0},
    (14, 13, 20): {"T1": 24.5, "T2": 21.0, "T3": 26.0,
                   "a_size": "#6", "a_sp":  5.0, "b_size": "#6", "b_sp":  5.0,
                   "e_size": "#5", "e_sp":  4.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 77.0, "Bm_in": 82.0},
    (14, 14, 10): {"T1": 15.5, "T2": 19.0, "T3": 15.5,
                   "a_size": "#5", "a_sp":  4.5, "b_size": "#7", "b_sp":  4.5,
                   "e_size": "#6", "e_sp":  6.0, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp":  9.5,
                   "B_in": 74.0, "Bm_in": 67.0},  # REVIEW: Bm=5'-7" — confirm with Dane
    (14, 14, 20): {"T1": 24.5, "T2": 23.5, "T3": 26.0,
                   "a_size": "#6", "a_sp":  5.0, "b_size": "#6", "b_sp":  4.5,
                   "e_size": "#6", "e_sp":  5.5, "f_size": "#8", "f_sp":  4.5,
                   "h_size": "#4", "h_sp": 10.0, "B_in": 79.0, "Bm_in": 83.0},
}

# i-bar count table (cover ≤ 10'): bars per barrel in roof slab
# Source: D81 plan table (confirmed 2026-05).
# REVIEW: Confirm with Dane whether i-bars also appear in the invert slab.
_D81_I_COUNT: dict[int, int] = {
    4: 5, 5: 6, 6: 8, 7: 10, 8: 13, 10: 14, 12: 16, 14: 19,
}

# a-bar hook dimensions (same convention as D80).
# J = 6" per Dane (was 4"/5"); double-box a-bars get a hook at BOTH ends (A + G).
_J_INV  = 6.0   # invert a-bar hook tail J (in) — Dane
_J_ROOF = 6.0   # roof   a-bar hook tail J (in) — Dane


# ---------------------------------------------------------------------------
# Lookup helper
# ---------------------------------------------------------------------------

def _d81_lookup(span_ft: int, height_ft: float, cover_ft: int) -> tuple[dict, bool]:
    """Return (table_row, is_interpolated).

    Tries exact match first; falls back to nearest height for the same span
    and cover, then to any cover, then any entry.
    """
    key = (span_ft, height_ft, cover_ft)
    if key in _D81_TABLE:
        return _D81_TABLE[key], False

    # nearest height, same span + cover
    candidates = [(k, v) for k, v in _D81_TABLE.items()
                  if k[0] == span_ft and k[2] == cover_ft]
    if not candidates:
        # fall back to same span, any cover
        candidates = [(k, v) for k, v in _D81_TABLE.items() if k[0] == span_ft]
    if not candidates:
        candidates = list(_D81_TABLE.items())

    best_key, best_val = min(candidates, key=lambda kv: abs(kv[0][1] - height_ft))
    return best_val, True


# ---------------------------------------------------------------------------
# Rule: validate & attach table row to params
# ---------------------------------------------------------------------------

def rule_dbc_validate(p: Params, log: ReasoningLogger) -> list[BarRow]:
    span_ft  = int(p.span_ft)
    height_ft = float(p.height_ft)
    cover_ft  = int(p.max_earth_cover_ft)

    row, interpolated = _d81_lookup(span_ft, height_ft, cover_ft)

    if interpolated:
        log.warn(
            f"ASSUMPTION — exact (S={span_ft}', H={height_ft}', cover={cover_ft}') "
            f"not in D81 table; nearest entry used. Confirm with Dane."
        )
    else:
        log.ok(f"D81 table exact match: S={span_ft}' H={height_ft}' cover={cover_ft}'")

    # Attach row to params for downstream rules
    setattr(p, "_dbc_row", row)
    setattr(p, "_dbc_interpolated", interpolated)
    return []


# ---------------------------------------------------------------------------
# Rule: geometry — derive all dimensions from table row + inputs
# ---------------------------------------------------------------------------

def rule_dbc_geometry(p: Params, log: ReasoningLogger) -> list[BarRow]:
    row = p._dbc_row  # type: ignore[attr-defined]

    S_in = float(p.span_ft) * 12.0
    H_in = float(p.height_ft) * 12.0
    L_in = float(p.barrel_length_ft) * 12.0

    T1 = row["T1"]   # roof thickness
    T2 = row["T2"]   # wall thickness
    T3 = row["T3"]   # invert thickness

    H_total = T1 + H_in + T3  # full wall height from bottom of invert to top of roof

    log.step(f"S={S_in:.1f}\" H={H_in:.1f}\" L={L_in:.1f}\"")
    log.step(f"T1(roof)={T1}\" T2(wall)={T2}\" T3(inv)={T3}\"  H_total={H_total:.1f}\"")

    setattr(p, "_S_in",      S_in)
    setattr(p, "_H_in",      H_in)
    setattr(p, "_L_in",      L_in)
    setattr(p, "_T1",        T1)
    setattr(p, "_T2",        T2)
    setattr(p, "_T3",        T3)
    setattr(p, "_H_total",   H_total)
    return []


# ---------------------------------------------------------------------------
# Rule: DA1 / DA2 — a-bars (C-bars, invert and roof)
# ---------------------------------------------------------------------------

def rule_dbc_a_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    row    = p._dbc_row  # type: ignore[attr-defined]
    S_in   = p._S_in     # type: ignore[attr-defined]
    T2     = p._T2       # type: ignore[attr-defined]
    L_in   = p._L_in     # type: ignore[attr-defined]

    a_size = row["a_size"]
    a_sp   = row["a_sp"]

    # Per Dane: the a-bar spans the WHOLE unit (both barrels), Type-1 with a hook
    # on BOTH ends. B (length) = span + span + 3×wall − 6 (3 walls: 2 outer + 1
    # center). One bar per spacing position across the unit (no ×2).
    B_flat  = 2.0 * S_in + 3.0 * T2 - 6.0
    deduct  = bend_reduce("shape_2", a_size)  # 2 hooks

    qty_total = math.floor(L_in / a_sp) + 2

    # A = G hook leg = CRSI 180° end-hook A/G by bar size (per Dane).
    a_hook = crsi_hook_ag(a_size, 180)

    # DA1 — invert bars (full unit width, hooks both ends)
    inv_leg = _J_INV + a_hook
    len_inv = 2.0 * inv_leg + B_flat - deduct
    note_inv = f"A-bars invert (full unit) @{a_sp}\" oc"
    log.result("DA1", f"qty={qty_total}  len={len_inv:.1f}\"")

    # DA2 — roof bars (full unit width, hooks both ends)
    roof_leg = _J_ROOF + a_hook
    len_roof = 2.0 * roof_leg + B_flat - deduct
    note_roof = f"A-bars roof (full unit) @{a_sp}\" oc"
    log.result("DA2", f"qty={qty_total}  len={len_roof:.1f}\"")

    # Per Dane: Type-1 bend, columns A=hook, B=length, J=tail, and G=2nd hook
    # (double-box a-bars hook at BOTH ends). A = G = CRSI 180° hook.
    return [
        BarRow(
            mark="DA1", size=a_size, qty=qty_total, length_in=len_inv,
            shape="C", bend_type="1",
            leg_a_in=a_hook, leg_b_in=B_flat, leg_j_in=_J_INV, leg_g_in=a_hook,
            notes=note_inv, source_rule="rule_dbc_a_bars",
        ),
        BarRow(
            mark="DA2", size=a_size, qty=qty_total, length_in=len_roof,
            shape="C", bend_type="1",
            leg_a_in=a_hook, leg_b_in=B_flat, leg_j_in=_J_ROOF, leg_g_in=a_hook,
            notes=note_roof, source_rule="rule_dbc_a_bars",
        ),
    ]


# ---------------------------------------------------------------------------
# Rule: DB1 / DB2 — b-bars (L-bars, outer walls and center wall)
# ---------------------------------------------------------------------------

def rule_dbc_b_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    row   = p._dbc_row   # type: ignore[attr-defined]
    H_in  = p._H_in      # type: ignore[attr-defined]
    L_in  = p._L_in      # type: ignore[attr-defined]

    b_size = row["b_size"]
    b_sp   = row["b_sp"]
    B_in   = row["B_in"]   # outer-wall horizontal leg / tail
    Bm_in  = row["Bm_in"]  # center-wall horizontal leg / tail
    T1     = row["T1"]
    T3     = row["T3"]

    # Per Dane: b-bars are Type-2 U-bars with tails on both ends.
    #   gut (vertical, col B) = T1 + H + T3 − 6   (= the E-bar vertical length)
    #   tails A = G = chart B (outer) / Bm (center wall)
    gut        = T1 + H_in + T3 - 6.0
    deduct     = bend_reduce("shape_2", b_size)  # 2-bend U-bar

    qty_per_wall = math.floor(L_in / b_sp) + 2

    # DB1 — outer walls (2 outer walls, one per side)
    qty_db1  = 2 * qty_per_wall
    len_db1  = gut + 2 * B_in - deduct
    note_db1 = f"Outer wall b-bars @{b_sp}\" oc"
    log.result("DB1", f"qty={qty_db1}  len={len_db1:.1f}\"")

    # DB2 — center wall (both faces, lapping into each barrel)
    qty_db2  = 2 * qty_per_wall
    len_db2  = gut + 2 * Bm_in - deduct
    note_db2 = f"Center wall b-bars @{b_sp}\" oc"
    log.result("DB2", f"qty={qty_db2}  len={len_db2:.1f}\"")

    return [
        BarRow(
            mark="DB1", size=b_size, qty=qty_db1, length_in=len_db1,
            shape="U", bend_type="2",
            leg_a_in=B_in, leg_b_in=gut, leg_g_in=B_in,
            notes=note_db1, source_rule="rule_dbc_b_bars",
        ),
        BarRow(
            mark="DB2", size=b_size, qty=qty_db2, length_in=len_db2,
            shape="U", bend_type="2",
            leg_a_in=Bm_in, leg_b_in=gut, leg_g_in=Bm_in,
            notes=note_db2, source_rule="rule_dbc_b_bars",
        ),
    ]


# ---------------------------------------------------------------------------
# Rule: DE1 — e-bars (straight vertical, all 6 wall faces)
# ---------------------------------------------------------------------------

def rule_dbc_e_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    row     = p._dbc_row    # type: ignore[attr-defined]
    T1      = p._T1         # type: ignore[attr-defined]
    H_in    = p._H_in       # type: ignore[attr-defined]
    T3      = p._T3         # type: ignore[attr-defined]
    L_in    = p._L_in       # type: ignore[attr-defined]

    e_size = row["e_size"]
    e_sp   = row["e_sp"]

    # Straight bar through full wall height; -6" for cover top + bottom
    bar_len = T1 + H_in + T3 - 6.0

    # 3 walls × 2 faces = 6 faces
    qty_per_face = math.floor(L_in / e_sp) + 1
    qty = 6 * qty_per_face

    note = f"Vert e-bars @{e_sp}\" oc  6 faces"
    log.result("DE1", f"qty={qty}  len={bar_len:.1f}\"")

    return [
        BarRow(
            mark="DE1", size=e_size, qty=qty, length_in=bar_len,
            shape="Str", bend_type="",
            notes=note, source_rule="rule_dbc_e_bars",
        ),
    ]


# ---------------------------------------------------------------------------
# Rule: DF1 — f-bars (LONG transverse, straight, roof and invert each barrel)
# ---------------------------------------------------------------------------

def rule_dbc_f_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    row   = p._dbc_row   # type: ignore[attr-defined]
    S_in  = p._S_in      # type: ignore[attr-defined]
    T2    = p._T2        # type: ignore[attr-defined]
    L_in  = p._L_in      # type: ignore[attr-defined]

    f_size = row["f_size"]
    f_sp   = row["f_sp"]

    # LONG f-bar spans full barrel width (same formula as D80 a-bar flat)
    bar_len = S_in + 2.0 * T2 - 6.0

    # 2 barrels × (roof + invert) = 4 groups
    qty_per_group = math.floor(L_in / f_sp) + 2
    qty = 4 * qty_per_group

    note = f"Horizontal bars @{f_sp}\" oc  4 groups"
    log.result("DF1", f"qty={qty}  len={bar_len:.1f}\"")

    return [
        BarRow(
            mark="DF1", size=f_size, qty=qty, length_in=bar_len,
            shape="Str", bend_type="",
            notes=note, source_rule="rule_dbc_f_bars",
        ),
    ]


# ---------------------------------------------------------------------------
# Rule: DH1 — h-bars (horizontal longitudinal, all 6 wall faces)
# ---------------------------------------------------------------------------

def rule_dbc_h_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    row     = p._dbc_row   # type: ignore[attr-defined]
    H_total = p._H_total   # type: ignore[attr-defined]
    L_in    = p._L_in      # type: ignore[attr-defined]

    h_size = row["h_size"]
    h_sp   = row["h_sp"]

    bar_len = L_in - 6.0   # 3" clear each end

    bars_per_face = math.floor(H_total / h_sp) + 1
    qty = 6 * bars_per_face   # 3 walls × 2 faces

    note = f"Longitudinal bars @{h_sp}\" oc  6 faces"
    log.result("DH1", f"qty={qty}  len={bar_len:.1f}\"")

    return [
        BarRow(
            mark="DH1", size=h_size, qty=qty, length_in=bar_len,
            shape="Str", bend_type="",
            notes=note, source_rule="rule_dbc_h_bars",
        ),
    ]


# ---------------------------------------------------------------------------
# Rule: DI1 — i-bars (longitudinal, roof slab)
# ---------------------------------------------------------------------------

def rule_dbc_i_bars(p: Params, log: ReasoningLogger) -> list[BarRow]:
    span_ft  = int(p.span_ft)
    cover_ft = int(p.max_earth_cover_ft)
    S_in     = p._S_in   # type: ignore[attr-defined]
    L_in     = p._L_in   # type: ignore[attr-defined]

    bar_len = L_in - 6.0
    i_size  = "#4"   # fixed on D81 plan (both cover cases)

    if cover_ft <= 10:
        count_per_barrel = _D81_I_COUNT.get(span_ft, math.floor((S_in - 4.0) / 4.0) + 1)
        qty = count_per_barrel * 2   # 2 barrels
        roof_note = "Roof i-bars (count table)  ×2 barrels"
        inv_note  = "Invert i-bars (count table)  ×2 barrels"
        log.result("DI1/DI2", f"qty={qty} each (count table, cover≤10')")
    else:
        count_per_barrel = math.floor((S_in - 4.0) / 12.0) + 1
        qty = count_per_barrel * 2   # 2 barrels
        roof_note = "Roof i-bars @12\" max  ×2 barrels"
        inv_note  = "Invert i-bars @12\" max  ×2 barrels"
        log.result("DI1/DI2", f"qty={qty} each (@12\" formula, cover>10')")

    return [
        BarRow(
            mark="DI1", size=i_size, qty=qty, length_in=bar_len,
            shape="Str", bend_type="",
            notes=roof_note, source_rule="rule_dbc_i_bars",
        ),
        # Invert i-bars mirror the roof — i-bars are slab distribution steel in
        # both slabs (per D80). Flagged for Dane to confirm the D81 invert count.
        BarRow(
            mark="DI2", size=i_size, qty=qty, length_in=bar_len,
            shape="Str", bend_type="",
            notes=inv_note, source_rule="rule_dbc_i_bars",
            review_flag=True,
        ),
    ]
