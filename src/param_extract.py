"""
Archetype parameter extraction — the perception layer's shrunken job.

Given a structure's drawing image and its archetype, ask the vision model for
ONLY the small parameter set defined in src/archetype_schemas.py, then run
deterministic checks on what came back:

    extract_parameters()      LLM call constrained to the archetype schema
    validate_params_instance() shape conformance (missing/unknown/malformed)
    detect_conflicts()         cross-view disagreements (e.g. #6 vs #8 wall
                               horizontals read from two different sections)
    normalize_dim()            verbatim ft-in text -> inches (signed)

The model reads; it never counts, computes, or invents. Anything missing
stays missing (flags review); anything conflicting is surfaced, never
silently picked. The deterministic template downstream does the math.

No solver consumes raw LLM output directly: it consumes a validated,
conflict-annotated parameter instance produced here.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from .archetype_schemas import ARCHETYPE_PARAM_SCHEMAS, get_schema

# Reuse the battle-tested ft-in parser rather than duplicating it.
# (Private import from a sibling module is deliberate — one parser, one truth.)
from .export import _parse_dim_token_to_inches

logger = logging.getLogger(__name__)


# ── dimension normalization ────────────────────────────────────────────────

_LABEL_RE = re.compile(r"(?i)^\s*(?:EL(?:EV)?\.?\s*[.=]?\s*)")


def normalize_dim(verbatim: Any) -> Optional[float]:
    """
    Convert a verbatim drawing dimension to inches. Returns None when the
    text carries no parseable dimension (caller decides whether that flags
    review — this function never guesses).

    Handles the notations seen on real sheets:
        13'-2"      -> 158.0        10" O.C.   -> 10.0
        1'-6"       -> 18.0         8-6        -> 102.0
        3ft         -> 36.0         EL. -4'-8" -> -56.0   (signed)
    """
    if verbatim is None:
        return None
    s = str(verbatim).strip()
    if not s:
        return None
    s = _LABEL_RE.sub("", s).strip()
    negative = s.startswith("-")
    if negative:
        s = s[1:].strip()
    val = _parse_dim_token_to_inches(s)
    if val is None:
        return None
    return -val if negative else val


# ── instance validation (deterministic, schema-driven) ─────────────────────

from .cage_dimension_referent import (AXIS_DIMENSIONS_KEY as _AXIS_KEY, DIM_REFERENT_KEYS as _REFERENT_KEYS,
                                      EXTENT_FIELDS as _REFERENT_ARCHETYPES)


def validate_params_instance(archetype: str, instance: Dict[str, Any]) -> List[str]:
    """
    Check an extracted parameter instance against its archetype schema.
    Returns a list of problems (empty = conforms). Keys starting with "_"
    are metadata and ignored.

    This is a closed-world check: unknown keys are problems (the model
    invented a field), missing required keys are problems (the model must
    not silently drop them — an empty value is fine, absence is not).
    """
    schema = get_schema(archetype)

    def _check_object(node_schema: Dict[str, Any], node: Any, path: str) -> List[str]:
        problems: List[str] = []
        if not isinstance(node, dict):
            return [f"{path}: expected object, got {type(node).__name__}"]
        props: Dict[str, Any] = node_schema.get("properties", {})
        keys = {k for k in node.keys() if not k.startswith("_")}
        if path == archetype and archetype in _REFERENT_ARCHETYPES:
            keys.discard(_AXIS_KEY)        # optional canonical axis list (src/cage_dimension_referent.py)
        for unknown in sorted(keys - set(props)):
            problems.append(f"{path}: unknown field '{unknown}'")
        for req in node_schema.get("required", []):
            if req not in node:
                problems.append(f"{path}: missing required field '{req}'")
        for name, child_schema in props.items():
            if name not in node:
                continue
            child = node[name]
            ctype = child_schema.get("type")
            if ctype == "object":
                problems.extend(_check_object(child_schema, child, f"{path}.{name}"))
            elif ctype == "array":
                if not isinstance(child, list):
                    problems.append(f"{path}.{name}: expected array")
                    continue
                items_schema = child_schema.get("items", {})
                if items_schema.get("type") == "object":
                    for i, el in enumerate(child):
                        problems.extend(
                            _check_object(items_schema, el, f"{path}.{name}[{i}]")
                        )
            elif "anyOf" in child_schema:
                # Authority-capable dimension: a verbatim string or the object form.
                if isinstance(child, str):
                    continue
                obj = next((o for o in child_schema["anyOf"] if o.get("type") == "object"), None)
                if obj is None or not isinstance(child, dict):
                    problems.append(f"{path}.{name}: expected a string or an object")
                    continue
                # what the dimension measures (optional; src/cage_dimension_referent.py)
                checked = {k: v for k, v in child.items() if k not in _REFERENT_KEYS}
                problems.extend(_check_object(obj, checked, f"{path}.{name}"))
                auth = obj["properties"].get("authority", {})
                if "enum" in auth and child.get("authority") not in auth["enum"]:
                    problems.append(f"{path}.{name}.authority: '{child.get('authority')}' not in {auth['enum']}")
                for i, c in enumerate(child.get("candidates") or []):
                    if isinstance(c, dict) and "enum" in auth and c.get("authority") not in auth["enum"]:
                        problems.append(f"{path}.{name}.candidates[{i}].authority: '{c.get('authority')}' "
                                        f"not in {auth['enum']}")
            elif "enum" in child_schema and child not in child_schema["enum"]:
                problems.append(
                    f"{path}.{name}: '{child}' not in {child_schema['enum']}"
                )
        return problems

    return _check_object(schema, instance, archetype)


# ── conflict detection ──────────────────────────────────────────────────────

def _callout_fields(archetype: str) -> List[str]:
    """Schema properties that are arrays of rebar callouts."""
    schema = get_schema(archetype)
    out = []
    for name, prop in schema.get("properties", {}).items():
        if prop.get("type") == "array":
            item_props = prop.get("items", {}).get("properties", {})
            if "bar_size" in item_props and "verbatim" in item_props:
                out.append(name)
    return out


def detect_conflicts(archetype: str, instance: Dict[str, Any]) -> List[str]:
    """
    Flag cross-view disagreements within each callout field: when two views
    give different bar sizes or spacings for the same member, that is a REAL
    signal (the Yara vault's #6 vs #8 wall horizontals were two genuinely
    different callouts), and per project guardrails it must be flagged for
    review — never silently resolved.

    `special_bars` is exempt: it is a bag of one-off explicit bars, not
    repeated descriptions of one member.
    """
    conflicts: List[str] = []
    for field in _callout_fields(archetype):
        if field == "special_bars":
            continue
        callouts = instance.get(field) or []
        if len(callouts) < 2:
            continue
        sizes = {str(c.get("bar_size", "")).strip().upper().replace(" ", "")
                 for c in callouts if c.get("bar_size")}
        spacings = {normalize_dim(c.get("spacing"))
                    for c in callouts if str(c.get("spacing", "")).strip()}
        spacings.discard(None)
        if len(sizes) > 1:
            detail = "; ".join(
                f"{c.get('bar_size')} ({c.get('evidence_view', '?')}: {c.get('verbatim', '')})"
                for c in callouts
            )
            conflicts.append(f"{field}: bar size conflict — {detail}")
        if len(spacings) > 1:
            detail = "; ".join(
                f"{c.get('spacing')} ({c.get('evidence_view', '?')})" for c in callouts
            )
            conflicts.append(f"{field}: spacing conflict — {detail}")
    return conflicts


# ── prompt + extraction call ────────────────────────────────────────────────

AUTHORITY_RULES = """5b. DIMENSION AUTHORITY. Dimension fields that accept an object say WHO set
   the dimension. Give {"verbatim", "authority", "source_ref"} (plus
   "approval_ref" / "candidates" when they apply):
   - DESIGN: a dimension printed as part of the issued engineering drawing.
   - MARKUP: handwritten or added after issue (estimator, shop or field
     notes) that is not part of the printed design.
   - APPROVED_REVISION: a revision annotation that itself cites an approval
     reference; copy that reference into "approval_ref" exactly as written.
   - UNKNOWN: you cannot tell. When in doubt, use UNKNOWN.
   Never assume red means approved, handwriting means authoritative, a
   revision cloud proves approval, or the newer-looking value governs.
   If the same dimension appears with DIFFERENT values, give one as the value
   and every other one under "candidates" with its own authority and
   source_ref. Do not pick one. "source_ref" says where and how it appears
   (sheet / view / "red handwritten arrow"). A plain string is still allowed
   but records no authority.
"""


def _authority_rules(schema: Dict[str, Any]) -> str:
    """Authority instructions, only for schemas with authority-capable dimensions."""
    if any("anyOf" in v for v in (schema.get("properties") or {}).values()):
        return AUTHORITY_RULES
    return ""


def build_extraction_prompt(archetype: str, *, schema_version: int = 2) -> str:
    """Schema-constrained parameter-extraction prompt for one archetype."""
    if schema_version not in (1, 2):
        raise ValueError(f"unsupported extraction schema version: {schema_version}")
    schema = get_schema(archetype)
    if archetype == "rect_vault" and schema_version == 2:
        from .vault_handoff import observation_schema
        return f"""Read one rectangular vault from the supplied drawing.
Extract VERBATIM observations only. Do not compute dimensions or infer absence.
Include every conflicting observation separately. Do not pick one.
Use [] for missing dimensions or reinforcement; use state 'unknown' for
conditions that cannot be established from the supplied views. An omitted
detail does not establish absence. Every observation needs sheet, view and
verbatim evidence text. Never invent sheet identifiers or evidence.
Use basis 'unknown' when dimension endpoints are unclear. Overall height
must explicitly measure structure top to floor bottom; rim-to-invert or clear
height is not overall height. Record unsupported placements as 'unknown'.
Output only JSON for archetype rect_vault conforming to this schema:
{json.dumps(observation_schema(), indent=2)}
"""
    return f"""You are a rebar detailer reading a structural construction drawing of one structure.
The structure's archetype is: {archetype} — {schema['description']}

Extract ONLY the parameters below. You are reading, not computing: never count
bars, never derive lengths, never fill in values that are not written on the
drawing.

Rules (all mandatory):
1. Every value VERBATIM as written on the drawing (e.g. "13'-2\\"",
   "#8 @ 10\\" O.C. EACH SIDE, VERTICAL"). Do not normalize or convert.
2. Every rebar callout must include its `verbatim` text and `evidence_view`
   (the plan/section/detail it was read from).
3. If different views give DIFFERENT callouts for the same member, include
   ALL of them as separate array entries. Do not pick one.
4. Missing is missing: use "" for absent strings, [] for absent lists. Never
   invent a plausible value.
5. Reinforcing steel only — anchor rods, threaded rods, bolts, pipes,
   flanges, sleeves-as-hardware, grating, and ladders are NOT rebar (list
   pipe openings under `penetrations`, since concrete trim bars depend on
   them).
{_authority_rules(schema)}6. Output ONLY a single JSON object conforming exactly to this schema
   (no prose, no markdown fences):

{json.dumps({k: v for k, v in schema.items() if not k.startswith('$')}, indent=2)}
"""


ANSWER_SHAPE_KEY = "_answer_shape"
SCHEMA_ENVELOPE = "schema_envelope"


def _drop_echoed_schema_header(archetype: str, params: Any) -> Any:
    """Drop the schema's own `name` / `description` when the model copies them
    into its answer verbatim (seen on equipment_pad). They are not drawing
    data; left in, they surface as 'unknown field' problems on every row.
    Anything else, or a different value under those keys, is left for the
    validator to report."""
    if not isinstance(params, dict):
        return params
    schema = ARCHETYPE_PARAM_SCHEMAS[archetype]
    props = schema.get("properties") or {}
    if params.get("name") != schema.get("name") or "name" in props:
        return params
    out = {k: v for k, v in params.items() if k != "name"}
    if "description" not in props and out.get("description") == schema.get("description"):
        out.pop("description")
    return out


def _unwrap_schema_envelope(archetype: str, params: Any) -> Any:
    """Return the values when the model answered INSIDE a copy of the schema.

    The prompt prints the schema as a JSON document. Some models (recorded on
    Sonnet 4.6 and GPT 5.1, never on Opus 5.5) fill that document in instead of
    answering it: `{"name": ..., "type": "object", "properties": {<values>},
    "required": [...]}`. Read at the top level, every required field is then
    "missing" although each was read from the drawing.

    Unwrapped only when the wrapper is unmistakably the schema's own:
      * `properties` holds an object and is not itself a field of the schema;
      * every other top-level key is one of the schema document's keys and
        carries the schema's exact value (so no answer lives at the top level);
      * no value under `properties` is that field's schema definition (the
        model echoed the form without filling it in).
    Anything else is returned untouched for the validator to report. Nothing is
    added, renamed or defaulted: blank stays blank, unknown fields stay unknown.

    The recovered instance carries `_answer_shape = "schema_envelope"` (metadata;
    the validator ignores `_` keys). A reply that did not follow the answer
    format is evidence to review, not authority to solve from: the cage
    dispatcher lists the recovered values and blocks the engine
    (parametric_dispatcher.RECOVERED_READ_REASON), so no row, estimate or cut
    length is built on them.
    """
    if not isinstance(params, dict):
        return params
    schema = ARCHETYPE_PARAM_SCHEMAS[archetype]
    fields = schema.get("properties") or {}
    inner = params.get("properties")
    if "properties" in fields or not isinstance(inner, dict) or not inner:
        return params
    for key, value in params.items():
        if key != "properties" and (key in fields or key not in schema or value != schema[key]):
            return params
    if "name" not in params and "type" not in params:
        return params
    if any(name in fields and value == fields[name] for name, value in inner.items()):
        return params
    return {**inner, ANSWER_SHAPE_KEY: SCHEMA_ENVELOPE}


def extract_parameters(
    extractor: Any,
    image: Any,
    archetype: str,
    *,
    max_tokens: int = 2500,
    schema_version: int = 2,
) -> Dict[str, Any]:
    """
    Run schema-constrained parameter extraction for one structure.

    `extractor` is any object with the ClaudeExtractor._call contract
    (provider-agnostic — Claude, GLM, or a future fine-tune all fit).

    Returns:
        {
          "archetype": ...,
          "params": <raw extracted instance>,
          "problems": [shape violations],
          "conflicts": [cross-view disagreements],
          "needs_review": bool
        }
    """
    if archetype not in ARCHETYPE_PARAM_SCHEMAS:
        raise KeyError(f"unknown archetype '{archetype}'")
    prompt = build_extraction_prompt(archetype, schema_version=schema_version)
    params = extractor._call(prompt, image, max_tokens=max_tokens,
                             context=f"params:{archetype}")
    if archetype in _REFERENT_ARCHETYPES:
        # Cages only: their dispatcher keeps a recovered read as review evidence and
        # blocks the engine. Other archetypes have no such path, so a wrapped answer
        # stays a shape problem there, as before.
        params = _unwrap_schema_envelope(archetype, params)
    params = _drop_echoed_schema_header(archetype, params)
    if archetype == "rect_vault" and schema_version == 2:
        from .vault_handoff import resolve_vault
        resolved = resolve_vault(params)
        return {"archetype": archetype, "params": params,
                "resolved_params": resolved,
                "problems": resolved["problems"],
                "conflicts": resolved["conflicts"],
                "needs_review": resolved["needs_review"]}
    problems = validate_params_instance(archetype, params)
    conflicts = detect_conflicts(archetype, params)
    if problems:
        logger.warning("params:%s: %d shape problem(s): %s",
                       archetype, len(problems), problems[:5])
    if conflicts:
        logger.warning("params:%s: %d cross-view conflict(s): %s",
                       archetype, len(conflicts), conflicts)
    return {
        "archetype": archetype,
        "params": params,
        "problems": problems,
        "conflicts": conflicts,
        "needs_review": bool(problems or conflicts),
    }
