from copy import deepcopy

import pytest

from src.param_extract import extract_parameters
from src.param_solver_bridge import params_to_solver_dims
from src.parametric_dispatcher import apply_parametric_solvers
from src.vault_handoff import resolve_vault


@pytest.fixture
def observations():
    def evidence(text):
        return [{"sheet": "S3", "view": "SECTION A-A", "text": text}]

    data = {"schema_version": 2, "structure_label": "Utility Vault"}
    for name, raw, basis in (
        ("outside_length", "13ft 2in", "outside"),
        ("outside_width", "7ft", "outside"),
        ("overall_height", "5ft", "top_to_floor_bottom"),
        ("wall_thickness", "18in", "thickness"),
        ("floor_thickness", "12in", "thickness"),
    ):
        data[name] = [{"raw": raw, "basis": basis, "evidence": evidence(raw)}]
    for name, size, spacing, placement in (
        ("wall_vertical", "#8", "10in", "each_face_vertical"),
        ("wall_horizontal", "#6", "12in", "each_face_horizontal"),
        ("floor_mat", "#8", "10in", "top_bottom_each_way"),
    ):
        data[name] = [{"bar_size": size, "spacing_raw": spacing,
                       "placement": placement, "evidence": evidence(f"{size} @ {spacing} {placement}")}]
    for name in ("roof", "sump", "penetrations", "epoxy_coated"):
        data[name] = {"state": "absent", "evidence": evidence(f"No {name}")}
    return data


def test_valid_observations_produce_typed_inputs_and_keep_evidence(observations):
    result = resolve_vault(observations)
    assert result["problems"] == []
    assert result["conflicts"] == []
    assert result["solver_inputs"]["outside_length_ft"] == pytest.approx(158 / 12)
    assert result["solver_inputs"]["floor_spacing_in"] == 10
    assert result["observations"] == observations
    assert result["template_version"] == "0.1-draft"


@pytest.mark.parametrize("field", ["outside_length", "overall_height", "floor_mat"])
def test_missing_required_observations_block_solver(observations, field):
    observations[field] = []
    assert resolve_vault(observations)["solver_inputs"] is None
    assert params_to_solver_dims("VISTA_RECT_VAULT", observations) == {}


def test_conflicting_sections_are_preserved_and_blocked(observations):
    other = deepcopy(observations["outside_length"][0])
    other["raw"] = "14ft"
    other["evidence"][0]["view"] = "SECTION B-B"
    observations["outside_length"].append(other)
    result = resolve_vault(observations)
    assert result["conflicts"] == ["outside_length: conflicting dimensions"]
    assert len(result["observations"]["outside_length"]) == 2
    assert result["solver_inputs"] is None


def test_equivalent_units_agree(observations):
    other = deepcopy(observations["outside_length"][0])
    other["raw"] = "158in"
    observations["outside_length"].append(other)
    assert resolve_vault(observations)["needs_review"] is False


def test_inside_dimension_cannot_be_used_as_outside(observations):
    observations["outside_length"][0]["basis"] = "inside"
    result = resolve_vault(observations)
    assert result["solver_inputs"] is None
    assert "expected outside basis" in result["problems"][0]


@pytest.mark.parametrize("field", ["roof", "sump", "penetrations", "epoxy_coated"])
@pytest.mark.parametrize("state", ["present", "unknown"])
def test_unsupported_or_unknown_conditions_block(observations, field, state):
    observations[field]["state"] = state
    assert resolve_vault(observations)["solver_inputs"] is None


def test_absence_requires_evidence(observations):
    observations["roof"]["evidence"] = []
    assert resolve_vault(observations)["solver_inputs"] is None


def test_reinforcement_conflict_blocks_first_callout_selection(observations):
    other = deepcopy(observations["wall_horizontal"][0])
    other["bar_size"] = "#8"
    observations["wall_horizontal"].append(other)
    result = resolve_vault(observations)
    assert result["conflicts"]
    assert result["solver_inputs"] is None


@pytest.mark.parametrize("mutation", ["placement", "range", "geometry", "version", "type"])
def test_invalid_inputs_block(observations, mutation):
    if mutation == "placement":
        observations["floor_mat"][0]["placement"] = "unknown"
    elif mutation == "range":
        observations["wall_thickness"][0]["raw"] = "1in"
    elif mutation == "geometry":
        observations["outside_width"][0]["raw"] = "3ft"
    elif mutation == "version":
        observations["schema_version"] = 3
    else:
        observations["outside_length"][0]["raw"] = 158
    assert resolve_vault(observations)["solver_inputs"] is None


def test_default_extraction_uses_v2(observations):
    class Extractor:
        def _call(self, prompt, image, **kwargs):
            assert "basis" in prompt and "unknown" in prompt
            return observations
    result = extract_parameters(Extractor(), None, "rect_vault")
    assert result["resolved_params"]["solver_inputs"]


@pytest.mark.parametrize("raw", [None, [], {}, {"schema_version": 1}])
def test_malformed_model_output_is_reviewed_without_legacy_fallback(raw):
    class Extractor:
        def _call(self, *args, **kwargs):
            return raw
    def extractor(struct, archetype):
        return extract_parameters(Extractor(), None, archetype)
    output = apply_parametric_solvers(
        {"structures": [{"structure_label": "Utility Vault", "rebar_callouts": []}]},
        param_extractor=extractor,
    )
    struct = output["structures"][0]
    assert struct["needs_review"] is True
    assert struct["rebar_callouts"] == []
    assert struct["param_extraction"]["resolved_params"]["problems"]


@pytest.mark.parametrize("blocked", [False, True])
def test_dispatcher_handoff_and_traceability(observations, blocked):
    if blocked:
        observations["outside_length"][0]["basis"] = "inside"
    def extractor(struct, archetype):
        return {"params": observations, "needs_review": False}
    output = apply_parametric_solvers(
        {"structures": [{"structure_label": "Utility Vault", "rebar_callouts": []}]},
        param_extractor=extractor,
    )
    struct = output["structures"][0]
    resolved = struct["param_extraction"]["resolved_params"]
    assert resolved["observations"] == observations
    if blocked:
        assert struct["needs_review"] is True
        assert struct["rebar_callouts"] == []
    else:
        assert struct["rebar_callouts"]
        assert all(row.get("needs_review") for row in struct["rebar_callouts"])
