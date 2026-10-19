"""Vista Gauntlet — the permanent, reproducible development benchmark.

Isolated under VistaProgram/benchmark/. Never modifies production Vista code.
Observation only: wraps/monkeypatches functions *in the benchmark process* to
record what each stage produced, then calls the real function unchanged.

Modes (always reported separately, never blended):
  ENGINE_CEILING         verified drawing facts (gold) -> deterministic engine
  DOWNSTREAM_FIDELITY    known-correct engine rows -> adapter -> calculator -> BarRecord
  SUBSCRIPTION_ASSISTED  real PDF -> current Vista pipeline; Vista's model requests answered in a Claude
                         subscription session and replayed from saved answers ($0, default)
  VISTA_E2E              real PDF -> current Vista pipeline, deployed configuration (PAID API, opt-in)
  EXPERIMENTAL_VISTA     real PDF -> Vista pipeline with the benchmark-only best-model client
  LA4525_DETAILER        blind full-plan detailer test (blind input / grading truth separated)

Run:  cd VistaProgram/benchmark && $PY -m gauntlet.run --help
"""
GAUNTLET_VERSION = "1.3.0"
RESULT_SCHEMA = "gauntlet.case_result.v1"
MODES = ("ENGINE_CEILING", "VISTA_TEMPLATE_CEILING", "DOWNSTREAM_FIDELITY", "SUBSCRIPTION_ASSISTED", "VISTA_E2E", "EXPERIMENTAL_VISTA", "LA4525_DETAILER")
MODE_LABEL = {
    "ENGINE_CEILING": "Legacy Engine Ceiling — known drawing facts → old CNStruct engine (NOT drawing reading, NOT Vista's template path)",
    "VISTA_TEMPLATE_CEILING": "Vista Template Ceiling — known drawing facts → the vistadetail template Vista production routes to",
    "DOWNSTREAM_FIDELITY": "Downstream Fidelity — correct engine result → adapter → calculator → final",
    "SUBSCRIPTION_ASSISTED": "Vista E2E (subscription-assisted) — real drawing → Vista; model requests answered in a subscription session",
    "VISTA_E2E": "Vista E2E — real drawing → Vista as deployed (paid API)",
    "EXPERIMENTAL_VISTA": "Best-Model Experimental Vista — real drawing → Vista + benchmark-only model client",
    "LA4525_DETAILER": "LA4525 Full-Plan Detailer Test — blind",
}
