# Rectangular Vault Parameter Handoff

New `extract_parameters(..., "rect_vault")` calls use version 2 observations
from `src/vault_handoff.py`. Other archetypes keep their existing schemas.
Historical vault extraction can explicitly request `schema_version=1`;
the legacy schema registry and historical replay fixtures remain version 1.
Version 2 responses never fall back to version 1 when malformed.

Dimensions contain verbatim text, endpoint basis, and sheet/view/text evidence.
Arrays preserve competing readings. The resolver converts units and rejects
conflicting values, missing evidence, incorrect bases, unsupported placement,
and dimensions outside the engine template's bounds. It does not derive
overall height from ambiguous elevations or convert inside to outside sizes.

Conditions have `present`, `absent`, or `unknown` states. The current supported
case requires evidenced absence of a roof slab, sump, penetrations, and epoxy
coating. These conditions require manual review when present or unknown because
the current template does not implement them. A missing detail is not evidence
of absence. This intentionally limits automatic coverage.

`resolve_vault` returns the original observations, problems, conflicts,
template identity/version, and typed `solver_inputs` in explicit feet/inches.
Blocked handoffs have `solver_inputs: null`. The dispatcher retains this under
`structure.param_extraction.resolved_params`, flags the structure for review,
and generates no new rows. Valid handoffs go directly to VISTA_RECT_VAULT.

Passing input validation is not fabrication approval. The template remains
0.1-draft: generated rows still require detailer review for conventions and
missing shop extras. Evidence is recorded, not independently verified against
the drawing. Existing general-dimension and legacy extraction paths are not
migrated by this change.

Run the focused tests with:

```sh
python -m pytest tests/test_vault_handoff.py tests/test_param_extract.py tests/test_param_solver_bridge.py tests/test_archetype_schemas.py tests/test_catch_basin_wiring.py tests/test_replay_regression.py -q
```
