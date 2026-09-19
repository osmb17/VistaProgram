"""Versioned drawing observations and the supported rectangular-vault handoff."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Evidence(ClosedModel):
    sheet: str = Field(min_length=1)
    view: str = Field(min_length=1)
    text: str = Field(min_length=1)


class Dimension(ClosedModel):
    raw: str
    basis: Literal["outside", "inside", "thickness", "top_to_floor_bottom", "unknown"]
    evidence: list[Evidence]


class Condition(ClosedModel):
    state: Literal["present", "absent", "unknown"]
    evidence: list[Evidence]


class Reinforcement(ClosedModel):
    bar_size: str
    spacing_raw: str
    placement: Literal["each_face_vertical", "each_face_horizontal", "top_bottom_each_way", "unknown"]
    evidence: list[Evidence]


class VaultObservations(ClosedModel):
    schema_version: Literal[2]
    structure_label: str
    outside_length: list[Dimension]
    outside_width: list[Dimension]
    overall_height: list[Dimension]
    wall_thickness: list[Dimension]
    floor_thickness: list[Dimension]
    wall_vertical: list[Reinforcement]
    wall_horizontal: list[Reinforcement]
    floor_mat: list[Reinforcement]
    roof: Condition
    sump: Condition
    penetrations: Condition
    epoxy_coated: Condition


class VaultSolverInputs(ClosedModel):
    outside_length_ft: float
    outside_width_ft: float
    overall_height_ft: float
    wall_thickness_in: float
    floor_thickness_in: float
    wall_vert_size: str
    wall_vert_spacing_in: float
    wall_horiz_size: str
    wall_horiz_spacing_in: float
    floor_bar_size: str
    floor_spacing_in: float


def observation_schema() -> dict:
    return VaultObservations.model_json_schema()


def resolve_vault(raw: object) -> dict:
    """Return no solver inputs until every required observation is supported.

    Evidence stays attached to each field, including competing observations.
    Agreement is checked after deterministic unit conversion. Engine range
    checks are reused so this contract cannot drift from template inputs.
    """
    from .param_extract import normalize_dim
    from vistadetail.engine.templates.catch_basin import CatchBasinTemplate

    result = {"schema_version": 2, "observations": raw, "solver_inputs": None,
              "problems": [], "conflicts": [], "needs_review": True,
              "template_id": "VISTA_RECT_VAULT",
              "template_version": CatchBasinTemplate.version}
    try:
        observations = VaultObservations.model_validate(raw)
    except ValidationError as exc:
        result["problems"] = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
                              for e in exc.errors()]
        return result

    problems, conflicts = result["problems"], result["conflicts"]
    dims = {}
    for name, basis, target, divisor in (
        ("outside_length", "outside", "outside_length_ft", 12),
        ("outside_width", "outside", "outside_width_ft", 12),
        ("overall_height", "top_to_floor_bottom", "overall_height_ft", 12),
        ("wall_thickness", "thickness", "wall_thickness_in", 1),
        ("floor_thickness", "thickness", "floor_thickness_in", 1),
    ):
        entries = getattr(observations, name)
        values = []
        if not entries:
            problems.append(f"{name}: missing dimension")
        for entry in entries:
            value = normalize_dim(entry.raw)
            if entry.basis != basis:
                problems.append(f"{name}: expected {basis} basis, got {entry.basis}")
            if not entry.evidence:
                problems.append(f"{name}: missing evidence")
            if value is None or not math.isfinite(value) or value <= 0:
                problems.append(f"{name}: invalid dimension {entry.raw!r}")
            else:
                values.append(value)
        if values:
            if any(not math.isclose(v, values[0], rel_tol=0, abs_tol=1e-6) for v in values):
                conflicts.append(f"{name}: conflicting dimensions")
            dims[target] = values[0] / divisor

    for name, placement, size_key, spacing_key in (
        ("wall_vertical", "each_face_vertical", "wall_vert_size", "wall_vert_spacing_in"),
        ("wall_horizontal", "each_face_horizontal", "wall_horiz_size", "wall_horiz_spacing_in"),
        ("floor_mat", "top_bottom_each_way", "floor_bar_size", "floor_spacing_in"),
    ):
        entries = getattr(observations, name)
        values = []
        if not entries:
            problems.append(f"{name}: missing reinforcement")
        for entry in entries:
            spacing = normalize_dim(entry.spacing_raw)
            if entry.placement != placement:
                problems.append(f"{name}: unsupported or unknown placement")
            if not entry.evidence:
                problems.append(f"{name}: missing evidence")
            if spacing is None or not math.isfinite(spacing) or spacing <= 0:
                problems.append(f"{name}: invalid spacing")
            else:
                values.append((entry.bar_size.strip().upper().replace(" ", ""), spacing))
        if values:
            if len(set(values)) > 1:
                conflicts.append(f"{name}: conflicting reinforcement")
            dims[size_key], dims[spacing_key] = values[0]

    for name in ("roof", "sump", "penetrations", "epoxy_coated"):
        condition = getattr(observations, name)
        if condition.state != "absent":
            problems.append(f"{name}: {condition.state}; requires detailer review")
        if condition.state != "unknown" and not condition.evidence:
            problems.append(f"{name}: missing evidence for {condition.state}")

    template = CatchBasinTemplate()
    for field in template.inputs:
        if field.name in dims:
            try:
                dims[field.name] = field.validate(dims[field.name])
            except ValueError as exc:
                problems.append(str(exc))
    if not problems and not conflicts:
        if min(dims["outside_length_ft"], dims["outside_width_ft"]) * 12 <= 2 * dims["wall_thickness_in"]:
            problems.append("plan dimensions: no clear interior after wall thickness")
        if dims["overall_height_ft"] * 12 <= dims["floor_thickness_in"]:
            problems.append("overall_height: must exceed floor thickness")
    if not problems and not conflicts:
        result["solver_inputs"] = VaultSolverInputs.model_validate(dims).model_dump()
        result["needs_review"] = False
    return result
