"""
standees.py -- an explicitly supplied mat standee, as one fabrication row.

REPRESENTATION ONLY. Nothing here decides whether a structure gets standees,
how many, or how tall. Standees are almost never on the design drawing; they
are an estimator / shop convention that is still pending (benchmark rule
STANDEE_SUPPORT_STEEL). So every value is supplied by the caller together with
its source, and nothing is defaulted:

    quantity, bar size, top (D), leg (C = E), foot (B = F)

Shape: the same Caltrans Type 27 five-segment standee the headwall
(rule_hw_standees) and wingwall (rule_ww_abc_standees) rows use --
shape "S", bend type "27", B = F feet, C = E legs, D top:

        D (top)
      +-----+
      |     |  C = E (legs, the support height)
  ----+     +----
   B (foot)   F (foot)

Stock length = 2B + 2C + D - bend_reduce("shape_4", size), the headwall
rule's own arithmetic (four 90-degree bends); no new bend math.

Provenance per value: DRAWING | COMPANY_RULE | ESTIMATOR_OVERRIDE |
REVIEW_REQUIRED. DRAWING, COMPANY_RULE and ESTIMATOR_OVERRIDE (a person typed
the value in on purpose) are trusted; REVIEW_REQUIRED (e.g. a value from an
unconfirmed hypothesis) keeps the row flagged. A missing dimension is never
filled in: the row is emitted with that leg blank and flagged, so an estimator
sees that standees were asked for but are not fabricable yet.
"""
from __future__ import annotations

from dataclasses import dataclass

from vistadetail.engine.hooks import bend_reduce
from vistadetail.engine.schema import BarRow, fmt_inches

SRC_DRAWING = "DRAWING"
SRC_COMPANY_RULE = "COMPANY_RULE"
SRC_ESTIMATOR_OVERRIDE = "ESTIMATOR_OVERRIDE"
SRC_REVIEW_REQUIRED = "REVIEW_REQUIRED"
SOURCES = (SRC_ESTIMATOR_OVERRIDE, SRC_DRAWING, SRC_COMPANY_RULE, SRC_REVIEW_REQUIRED)
TRUSTED = (SRC_DRAWING, SRC_COMPANY_RULE, SRC_ESTIMATOR_OVERRIDE)

SHAPE = "S"
BEND_TYPE = "27"
ROLE_TOP_MAT = "top mat support"

_FIELDS = ("qty", "size", "top", "leg", "foot")


@dataclass(frozen=True)
class StandeeSpec:
    size: str
    qty: int
    top_in: float | None          # D
    leg_in: float | None          # C = E, the support height
    foot_in: float | None         # B = F
    source: dict                  # field -> one of SOURCES, for qty/size/top/leg/foot
    role: str = ROLE_TOP_MAT

    def src(self, field: str) -> str:
        return str(self.source.get(field) or SRC_REVIEW_REQUIRED)


def make_spec(size, qty, top_in=0.0, leg_in=0.0, foot_in=0.0, source=None, *,
              default_source=SRC_ESTIMATOR_OVERRIDE, role=ROLE_TOP_MAT) -> StandeeSpec:
    """Build a spec from raw inputs. 0 / blank dimensions mean 'not supplied'
    (kept None, never defaulted). Unknown source names raise."""
    src = {f: default_source for f in _FIELDS}
    src.update({k: v for k, v in (source or {}).items() if v})
    for f, v in src.items():
        if v not in SOURCES:
            raise ValueError(f"standee {f} source {v!r} not in {SOURCES}")

    def _dim(x):
        x = float(x or 0.0)
        return x if x > 0 else None

    return StandeeSpec(str(size), int(qty or 0), _dim(top_in), _dim(leg_in), _dim(foot_in), src, role)


def standee_rows(spec: StandeeSpec, *, mark: str = "ST", source_rule: str = "",
                 note_prefix: str = "") -> list[BarRow]:
    """One Type 27 row for an explicitly supplied standee, or [] when qty is 0."""
    if spec.qty <= 0:
        return []
    flags = []
    missing = [n for n, v in (("top", spec.top_in), ("leg", spec.leg_in), ("foot", spec.foot_in)) if v is None]
    if missing:
        flags.append(f"standee {', '.join(missing)} not supplied: legs left blank, not fabricable yet")
    untrusted = [f for f in _FIELDS if spec.src(f) not in TRUSTED]
    if untrusted:
        flags.append(f"standee {', '.join(untrusted)} {'is' if len(untrusted) == 1 else 'are'} "
                     f"{SRC_REVIEW_REQUIRED}: confirm before fabrication")

    if missing:
        stock = 0.0
    else:
        stock = 2 * spec.foot_in + 2 * spec.leg_in + spec.top_in - bend_reduce("shape_4", spec.size)
    dims = (f"top {fmt_inches(spec.top_in) if spec.top_in else '?'}, "
            f"legs {fmt_inches(spec.leg_in) if spec.leg_in else '?'}, "
            f"feet {fmt_inches(spec.foot_in) if spec.foot_in else '?'}")
    srcs = ", ".join(f"{f}={spec.src(f)}" for f in _FIELDS)
    notes = f"{note_prefix}Standees ({spec.role}): {dims}; source {srcs}"
    return [BarRow(mark=mark, size=spec.size, qty=spec.qty, length_in=stock, shape=SHAPE,
                   bend_type=BEND_TYPE, leg_a_in=None, leg_b_in=spec.foot_in, leg_c_in=spec.leg_in,
                   leg_d_in=spec.top_in, leg_e_in=spec.leg_in, leg_f_in=spec.foot_in, leg_g_in=None,
                   notes=notes, source_rule=source_rule, review_flag=" | ".join(flags))]
