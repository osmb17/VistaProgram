"""One-off: freezes the three 2026-10-04 Cowork cage runs into SUCCESS_REGRESSION case files.
Reads only source_runs/*.json (the engine outputs saved during the runs) plus the drawing facts
transcribed below by the model that read the PDFs. Kept for provenance; rerunning it rewrites cases/."""
import json
from pathlib import Path
HERE = Path(__file__).resolve().parent

def ref(bars, w):
    return {"bars": [{"rule_mark": b["rule_mark"], "mark": b["mark"], "size": b["size"], "qty": b["qty"], "shape": b["shape"],
                      "bend_type": b["bend_type"], "length_in": round(b["length_in"], 3)} for b in bars], "weight_lb": round(w, 1)}

def scen(run, sid, label, checks, primary=None):
    return {"id": sid, "label": label, "drawing_supported": primary, "engine_inputs": run["inputs"],
            "reference_output": ref(run["bars"], run["weight"]),
            "reference_provenance": "VISTA_DETERMINISTIC output captured 2026-10-04 (RebarGenerator 2193179). CHARACTERIZATION, NOT GOLD.",
            "drawing_fact_checks": checks,
            "known_warnings": ["CAGE_SPACING_VALIDATION_STALE_DEFAULT", "CAGE_LINGO_REAL_CALLOUT_MISS"]}

def ck(vc, vs, rs, sched_note, dia_in, cover):
    return [
        {"id": "vert_count", "rule_mark": "V1", "kind": "equals", "field": "qty", "value": vc, "evidence": "drawing"},
        {"id": "vert_size", "rule_mark": "V1", "kind": "equals", "field": "size", "value": vs, "evidence": "drawing"},
        {"id": "tie_size", "rule_mark": "H1", "kind": "equals", "field": "size", "value": rs, "evidence": "drawing"},
        {"id": "tie_spacing_zones", "rule_mark": "H1", "kind": "notes_contains", "value": sched_note, "evidence": "drawing spacing as placed"},
        {"id": "ring_od_from_drawn_cover", "rule_mark": "H1", "kind": "od_from_cover", "hole_diameter_in": dia_in, "cover_in": cover, "evidence": "drawing diameter + clear cover"},
    ]

COMMON_PATH = [
    "PDF uploaded to a Cowork chat (Claude desktop app); same file later copied by the user to VistaSteel/tests/",
    "Cloud container: pdftoppm rasterised the WHOLE page (no crops) -> Read tool -> the model viewed the full sheet",
    "Model identified the structure and chose RebarGenerator template 'Circular Cage' v3.0 by reading vistadetail/engine/templates/cage.py (no routing code ran)",
    "Model transcribed the callouts and rewrote them as engine inputs (dict) — including normalising the tie note into the ring_schedule dialect",
    "User's VM (device_bash): python3 3.10.12 (system, not the venv), cwd=RebarGenerator, PYTHONPATH=. ; a throwaway driver (/tmp/run_*.py, since deleted) imported vistadetail.engine.templates.cage.TEMPLATE and called vistadetail.engine.calculator.generate_barlist(TEMPLATE, params, ReasoningLogger(None), call_ai=False) — the same function and arguments api/main.py::_generate_bars uses for Classic",
    "Engine output (BarRow list, ReasoningLogger text, barlist_total_weight_lb) dumped to 'Claude outputs/<case>_run.json'",
    "Cloud container: build.py rendered the HTML report from that JSON (ft-in formatting, per-row lb, any job multiplier) and published it as a claude.ai Artifact",
]

def provenance(extra):
    base = {
        "structure_recognition": "MODEL_EXTRACTED",
        "template_selection": "MODEL_DERIVED_OUTSIDE_VISTA (manual choice; no Vista router ran)",
        "hole_diameter / vert count / vert size / tie size / tie spacing / cover": "MODEL_EXTRACTED (transcribed from the drawing)",
        "ring_schedule string": "MODEL_DERIVED_OUTSIDE_VISTA (drawing note rewritten into Vista's schedule dialect; Vista's own reader cannot parse the verbatim notes)",
        "top/bottom clearance": "MODEL_DERIVED_OUTSIDE_VISTA unless noted (engine default 3/3 kept or set by the model)",
        "transverse_type T3/T13": "MODEL_DERIVED_OUTSIDE_VISTA (drawing does not state lap vs hook)",
        "vertical length": "VISTA_DETERMINISTIC (depth - top clr - bottom clr)",
        "ring OD / ID": "VISTA_DETERMINISTIC (hole - 2 x cover)",
        "ring count": "VISTA_DETERMINISTIC (rings_from_schedule)",
        "ring cut length": "VISTA_DETERMINISTIC (pi x OD + 36\" lap [+ 2 hooks])",
        "rack braces (B1)": "VISTA_DETERMINISTIC engine default (brace_count=2, legs 12\"); NOT on any drawing",
        "marks (S500/300/400)": "VISTA_DETERMINISTIC",
        "weight per scenario": "VISTA_DETERMINISTIC (barlist_total_weight_lb)",
        "per-row weight in HTML report": "MODEL_DERIVED_OUTSIDE_VISTA (build.py, same ASTM lb/ft table)",
        "ft-in strings in HTML report": "MODEL_DERIVED_OUTSIDE_VISTA (build.py formatter, not Vista's fmt_inches)",
        "validator / warning lines": "VISTA_DETERMINISTIC",
        "unresolved items": "MODEL_EXTRACTED",
    }
    base.update(extra)
    return base

runs = {k: json.loads((HERE / "source_runs" / f).read_text()) for k, f in
        [("c", "carlos_13cages_run.json"), ("r", "crs_marana_caisson_run.json"), ("h", "heritage_ridge_light_pole_run.json")]}
c = {r["key"]: r for r in runs["c"]["runs"]}; r = {x["key"]: x for x in runs["r"]["runs"]}; h = {x["key"]: x for x in runs["h"]["runs"]}

cases = [
 {"case_id": "SR01_carlos_light_pole_pier", "title": "Carlos M.M. — light pole pier, 2'-0\" dia, (8) #5, #3 ties @ 6\"",
  "source_pdf": {"path": "tests/carlos.m.m.13cages.pdf", "sha256": "339f10816c37ec6c600b6d2b9895e4dd7395aa46ae8c792e15fe0f9276aec7e8", "pages": 1, "producer": "Adobe Illustrator (vector, no text layer)"},
  "structure": {"family": "round_cage", "name": "Concrete pier footing for light pole", "views_used": ["elevation", "Section A"], "count_on_job": "13 per filename only (not on drawing)"},
  "expected_families": ["V1 vertical #5", "H1 ring/tie #3", "B1 rack brace #4 (engine convention, not drawn)"],
  "verbatim_callout": "(8) #5 VERT. REINF., #3 CLOSED TIES SPACED @ 6\" O.C., 2 1/2\" CLR.",
  "lingo_should_yield": {"vert_count": 8, "vert_bar_size": "#5", "cover_in": 2.5, "ring_schedule": "__present__"},
  "drawing_facts": {"hole_diameter": "2'-0\" dia (match existing)", "verticals": "(8) #5 VERT. REINF.", "ties": "#3 CLOSED TIES SPACED @ 6\" O.C.",
                    "cover": "2 1/2\" CLR (Section A)", "depth_below_grade": "7ft (handwritten)", "above_grade": "3'-0\" (match existing) grade to top of pier",
                    "tie_ends": "Section A shows hooked ends (model reading)", "excluded": "anchor bolts per pole manufacturer (hardware)"},
  "unresolved": ["Concrete length 7 ft total vs 7 ft embed + 3'-0\" reveal = 10 ft (cage drawn through the reveal)", "T3 lap vs T13 hooked ring", "Job count 13 is from the filename; engine ignored num_structures (cage template has no such input)", "Cover 2 1/2\" < ACI 3\" cast against earth — S.E.O.R. call", "Rack brace size/leg pending Dane"],
  "field_provenance": provenance({"cage_depth 10 ft": "MODEL_DERIVED_OUTSIDE_VISTA (7 + 3 reveal reading)", "job total x13 (1,920 / 1,346 lb)": "MODEL_DERIVED_OUTSIDE_VISTA (multiplied in build.py; engine ignored num_structures)"}),
  "scenarios": [
    scen(c["10ft"], "S1_10ft_T13", "10 ft pier (7 embed + 3 reveal), T13", ck(8, "#5", "#3", '20@6" oc', 24, 2.5), primary="ambiguous — depth unresolved"),
    scen(c["7ft"], "S2_7ft_T13", "7 ft as annotated, T13", ck(8, "#5", "#3", '14@6" oc', 24, 2.5), primary="ambiguous — depth unresolved"),
    scen(c["7ftT3"], "S3_7ft_T3", "7 ft as annotated, T3", ck(8, "#5", "#3", '14@6" oc', 24, 2.5), primary="ambiguous — depth and tie end unresolved"),
  ]},
 {"case_id": "SR02_crs_marana_caisson", "title": "CRS Inc. direct bury caisson, 22'x30' Marana model — 3'-0\" dia x 20'-0\"",
  "source_pdf": {"path": "tests/2026-09-29 14-45trialcnstruct.pdf", "sha256": "56eb7286c45d61bd25c4275dca85d0b93517d10427f9bb7e91b4ff7962cce824", "pages": 1, "producer": "Genius Scan (phone scan, highlighter marks)"},
  "structure": {"family": "round_cage", "name": "Direct bury caisson footing, #25127 sheet 18 of 18", "views_used": ["plan view", "section"], "count_on_job": "not stated (column plan)"},
  "expected_families": ["V1 vertical #5", "H1 hoop #3 incl. top band", "B1 rack brace #4 (engine convention, not drawn)", "grade beam (4) #4 — NOT produced (no length; not a cage)"],
  "verbatim_callout": "(20) # 5 VERTICAL REBAR, (3)-#3 REBAR HOOPS IN TOP 5\", #3 REBAR HOOPS 6\" OC, 3\" CLR TYP",
  "lingo_should_yield": {"vert_count": 20, "vert_bar_size": "#5", "cover_in": 3.0, "ring_schedule": "__present__"},
  "drawing_facts": {"hole_diameter": "3'-0\" DIA / plan dia 3'", "depth": "20'-0\" handwritten over a crossed-out value", "verticals": "(20) #5 VERTICAL REBAR",
                    "hoops": "#3 REBAR HOOPS 6\" OC; (3)-#3 REBAR HOOPS IN TOP 5\"", "cover": "3\" CLR TYP; 3\" dobie brick", "grade_beam": "(4) #4 REBAR (2) TOP & (2) BTM, 1' wide",
                    "excluded": "columns, base plates, 1/4\" plate (steel)"},
  "unresolved": ["Caisson count for the 22'x30' model (column plan)", "Grade beam length", "20'-0\" handwritten depth", "Hoop lap vs hook", "Top-band tie positions (engine split 5\" evenly)", "Rack braces pending Dane"],
  "field_provenance": provenance({}),
  "scenarios": [
    scen(r["t3"], "S1_T3", "T3 plain-lap hoops", ck(20, "#5", "#3", '3@1.66667" oc, 38@6" oc', 36, 3.0), primary="hoop end unresolved"),
    scen(r["t13"], "S2_T13", "T13 hooked hoops", ck(20, "#5", "#3", '3@1.66667" oc, 38@6" oc', 36, 3.0), primary="hoop end unresolved"),
  ]},
 {"case_id": "SR03_heritage_ridge_light_pole", "title": "Heritage Ridge Apartments light pole footing — 24\" dia, raised (sheet 1) and flush (sheet 2)",
  "source_pdf": {"path": "tests/260831_Raised Light Pole Footingcnstrcuttest.pdf", "sha256": "d9c34c59f240b3d6a1e27ccbca32125a32c3b71aea490c7c40d2345feaaf50c7", "pages": 2, "producer": "Bluebeam (vector)"},
  "structure": {"family": "round_cage", "name": "Light pole footing (Gouvis Engineering, project 66335)", "views_used": ["elevation sheet 1 (raised)", "elevation sheet 2 (flush)", "general notes 1-8"], "count_on_job": "not stated"},
  "expected_families": ["V1 vertical #5", "H1 tie #3 incl. top band", "B1 rack brace #4 (engine convention, not drawn)"],
  "verbatim_callout": "(4) #5 VERT. BARS EQUALLY SPACED AROUND FOOTING PERIMETER, (3)#3 CIRCULAR TIES AT FIRST 5\", #3 CIRCULAR TIES @ 12\" O.C. MAX, 3\" MIN.",
  "lingo_should_yield": {"vert_count": 4, "vert_bar_size": "#5", "cover_in": 3.0, "ring_schedule": "__present__"},
  "drawing_facts": {"hole_diameter": "24\" dia", "raised_depth": "24\" above grade + 54\" MIN below", "flush_depth": "54\" MIN", "verticals": "note 1: (4) #5 VERT. equally spaced",
                    "ties": "note 3: (3)#3 circular ties at first 5\"; note 4: #3 circular ties @ 12\" O.C. MAX", "clearances": "2\" dim at top (model read as top clearance to cage), 3\" bottom, 3\" MIN side",
                    "excluded": "anchor bolts, base cover (per manufacturer)"},
  "unresolved": ["Count of raised vs flush footings (site/electrical plan)", "Note: enlarge footing for anchor-bolt edge distance may change diameter", "Rack braces on a short 4-bar cage — ask Dane", "No bottom tie: ~9 3/4\" gap below last tie (inside 12\" max)", "2\" top dim interpreted as top clearance"],
  "field_provenance": provenance({"top_clear_in = 2": "MODEL_DERIVED_OUTSIDE_VISTA (from the 2\" dim at the top of the footing)", "raised depth 6.5 ft": "MODEL_DERIVED_OUTSIDE_VISTA (24 + 54 in, summed by the model)"}),
  "scenarios": [
    scen(h["raised"], "S1_raised", "Raised footing, sheet 1 (6'-6\")", ck(4, "#5", "#3", '3@1.66667" oc, 5@12" oc', 24, 3.0), primary="drawing-supported"),
    scen(h["flush"], "S2_flush", "Flush footing, sheet 2 (4'-6\")", ck(4, "#5", "#3", '3@1.66667" oc, 3@12" oc', 24, 3.0), primary="drawing-supported"),
  ]},
]
for cs in cases:
    cs.update({"category": "SUCCESS_REGRESSION", "phase": "SUCCESS_REGRESSION (not EASY/HARD; not blended into accuracy)",
               "gold_quality": "NO_GOLD — drawing-fact checks + independent arithmetic + frozen characterization",
               "solver": {"repo": "RebarGenerator", "template": "Circular Cage", "template_version": "3.0",
                          "entry": "vistadetail.engine.calculator.generate_barlist(template, params, ReasoningLogger(None), call_ai=False)",
                          "store": None, "commit_at_run": "2193179fcbcee9afe892fa625b8d0bd108405141",
                          "not_used": ["VistaProgram src/pipeline.py", "page_classifier / region_propose crops", "vista_engine_adapter", "param_solver_bridge", "caltrans_cage.solve_cage", "rebar_calculator", "api/main.py HTTP layer"]},
               "captured_on": "2026-10-04", "execution_path": COMMON_PATH})
    (HERE / "cases" / f"{cs['case_id']}.json").write_text(json.dumps(cs, indent=1))
    print("wrote", cs["case_id"])
