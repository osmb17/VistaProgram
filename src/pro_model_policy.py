"""
Which model a CNStruct PRO extraction may run on.

One model: Claude Opus 5.5 (src.llm_claude.DEFAULT_PRO_MODEL). The policy is
enforced where a job is created and where an extraction is started, which is
before anything is known about the drawing: PRO cannot tell a cage job from any
other until it has read the sheet, so the rule is per PRO extraction, not per
structure type.

    new job, no model named      -> Opus 5.5
    new job, another model named -> refused (ModelPolicyError); never switched quietly
    extraction on an older job created with another model
                                 -> refused; the job and its model record stay as they are
    Opus unavailable             -> the call fails and the job fails; there is no fallback model

Historical jobs keep the model they ran on. Nothing here reprocesses a job.
Front Desk and Classic choose their models elsewhere and are not affected.

CNSTRUCT_PRO_MODEL_POLICY=open turns the policy off (benchmarks and tests that
need another model through the API). Anything else, or unset, is "opus_only".
"""

from __future__ import annotations

import os
from typing import Optional

from .llm_claude import DEFAULT_PRO_MODEL

PRO_EXTRACTION_MODEL = DEFAULT_PRO_MODEL          # "claude-opus-5-5", the exact supported identifier
_LABEL = "Claude Opus 5.5"


class ModelPolicyError(ValueError):
    """A PRO extraction was asked to run on a model the policy does not allow."""


def policy_enabled() -> bool:
    return os.getenv("CNSTRUCT_PRO_MODEL_POLICY", "opus_only").strip().lower() != "open"


def resolve_new_job_model(requested: Optional[str]) -> str:
    """The model a NEW PRO job is created with. Raises ModelPolicyError for any other model."""
    name = (requested or "").strip()
    if not name:
        return PRO_EXTRACTION_MODEL
    if policy_enabled() and name != PRO_EXTRACTION_MODEL:
        raise ModelPolicyError(
            f"CNStruct PRO extraction runs on {_LABEL} ({PRO_EXTRACTION_MODEL}) only; "
            f"'{name}' was requested. The job was not created and no other model was used.")
    return name


def extraction_block(job_model: Optional[str]) -> Optional[str]:
    """Why an extraction may not start on a job stored with ``job_model``, or None when it may."""
    name = (job_model or "").strip() or PRO_EXTRACTION_MODEL
    if not policy_enabled() or name == PRO_EXTRACTION_MODEL:
        return None
    return (f"This job was created with '{name}'. CNStruct PRO extraction now runs on {_LABEL} "
            f"({PRO_EXTRACTION_MODEL}) only, and the job was not switched to it. "
            f"Reprocess the job to create a new {_LABEL} job; this job and its record are unchanged.")
