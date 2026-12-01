"""
C 02.00 IRB class-row reporting portfolio — the F-IRB half of row 0290
(specialised lending), and a native-institution witness for row 0330 (A-IRB
institutions), through the full pipeline.

Pipeline position:
    build_reporting_c02_irb_rows_bundle() -> RawDataBundle -> PipelineOrchestrator
        -> AggregatedResultBundle -> COREPGenerator / Pillar3Generator

Why this exists (LESSONS B5, "registered portfolio, dead cell"). The EBA footing
rules over the two rows bind and are live ERROR rules:

- ``v0211_m``  ``{r0310, c0010} = {r0320, c0010} + {r0330, c0010} + ... + {r0410, c0010}``
- ``v0210_m``  ``{r0250, c0010} = {r0260, c0010} + ... + {r0290, c0010} + {r0300, c0010}``

Measured over every CRR run of ``RUNS`` before this one was registered:

- **Row 0290, F-IRB part: dead.** F-IRB specialised-lending RWEA was 0.00 on every
  CRR run. No CRR run's specialised lending routes F-IRB: it is on slotting
  (the obligor is permissioned for slotting, which
  ``engine/classify/approach.py`` takes before F-IRB), on A-IRB where the obligor
  carries a PD and own LGD (``irb-specialised-lending``), or Standardised (the
  SA-only ``rw-ladder``). So row 0290 had no F-IRB part, ``v0210_m`` never footed an F-IRB SL
  figure, and the catalogue mutant on that row builder
  (``generic-firb-corporate-stranded``) moved nothing in the matrix. This is the
  half no other run reaches.
- **Row 0330: live on one run, by one route.** ``crr/irb-mdb`` (P1.366) puts
  1,394,813.62 there from an A-IRB Art. 147(4)(c) MDB, whose engine class stays
  ``mdb`` and which the reporting projection relabels to ``institution``. No run
  held an A-IRB leg whose own exposure class is ``institution``. So the
  phantom-key mutant (``known-c02-phantom-class-key``) was already reachable
  through ``irb-mdb``, but only through that relabel. This portfolio adds a
  second witness that does not depend on it.

Both rows are pinned on a hand-built ledger in
``tests/unit/reporting/corep/test_c02_00_published_rows.py``. What that cannot
check is the classifier -> ledger -> row key path from real pipeline output
(``irb_sheets.placeable_irb_class`` and the approach / class keys of
``c02.py::_irb_class_amounts``), which a hand-built frame can share assumptions
with (LESSONS B3, C11c).

Composition — three legs, CRR only:

    ref           | obligor              | model id           | approach | C 02.00 row
    --------------|----------------------|--------------------|----------|-------------
    LN_AIRB_INST  | institution          | TEST_FULL_IRB      | A-IRB    | 0330
    LN_FIRB_SL    | project finance      | C2R_FIRB_SL_ONLY   | F-IRB    | 0290 (F-IRB part)
    LN_SLOT_SL    | project finance      | TEST_FULL_IRB      | slotting | 0290 (slotting part)

- ``LN_AIRB_INST`` carries an internal PD and its own LGD estimate under the
  full-IRB model, so under CRR it routes A-IRB: CRR Art. 151(9) permits own
  estimates of LGD and conversion factors for the Art. 147(2)(a)-(c) classes.
- ``LN_FIRB_SL`` carries an internal PD under a SECOND model id whose only
  permission is Foundation IRB for specialised lending. It cannot be built from
  ``create_firb_only_model_permissions``: despite its name that helper also
  grants SLOTTING for specialised lending, and ``engine/classify/approach.py``
  tries slotting before F-IRB, so a leg built from it routes to slotting and
  row 0290 stays slotting-only. The same holds for the full-IRB permissions.
- ``LN_SLOT_SL`` routes to slotting because its model id, the full-IRB one,
  carries a slotting permission for specialised lending. In
  ``engine/classify/approach.py`` the ``is_sl & sl_slotting`` branch does not
  read a PD, and the specialised-lending A-IRB branch above it is closed because
  the leg carries no ``lgd``. So a PD on this leg would not change its route.
  The regulatory framing is CRR Art. 153(5): slotting for specialised lending
  whose PD estimates do not meet Section 6. The leg's rating row is there only
  to attach the model id. It is the B5 two-leg control: C 02.00 puts CRR
  slotting into row 0290 (``c02.py`` — slotting is specialised lending without
  own estimates), so a change that strands the F-IRB part moves row 0290 from
  one non-zero figure to another, rather than to a 0.0 a lazy reader could take
  for "no specialised lending".

Deliberately NOT here, each for a reason:

- **No F-IRB institution.** CRR C 08.01 sheets are keyed by exposure class only
  (``c08_sheets.py``: "CRR IS NOT RE-KEYED"), so an F-IRB institution beside the
  A-IRB one would put both on one ``institution`` sheet. That is why this leg is
  not simply added to ``irb-classes`` or ``crm-substitution``.
- **No A-IRB specialised lending**, for the same reason on the
  ``specialised_lending`` sheet.
- **No Basel 3.1 run.** PS1/26 Art. 147A(1)(b)(ii) sends institutions to F-IRB,
  so OF 02.00 has no A-IRB institutions row, and both catalogue mutants sit on
  the CRR-only branch of ``_irb_class_amounts``. OF 02.00 r0290 (F-IRB
  specialised lending, PS1/26 Art. 147A(1)(d)(ii)) is dead under Basel 3.1 too,
  but covering it needs its own mutant on the ``irb_sheets`` path and its own
  sign-off, and it would move the filing-mapping ratchet and the referee set.
- **No F-IRB corporate anchor.** Not needed to make either footing rule fail
  under its mutant: row 0250 and row 0310 each sum their class rows
  independently.

References:
- CRR Art. 151(9): own LGD / conversion-factor estimates for classes (a)-(c)
- CRR Art. 153(5): slotting where PD estimates do not meet Section 6
- CRR Annex II, C 02.00 r0290 "1.1.2.1.04 Corporates - Specialised Lending" and
  r0330 "1.1.2.2.02 Institutions"
- EBA v3.0 ``v0210_m`` / ``v0211_m``
- PS1/26 Art. 147A(1)(b), (d): why this portfolio is CRR-only
"""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COUNTERPARTY_SCHEMA,
    LOAN_SCHEMA,
    MODEL_PERMISSIONS_SCHEMA,
    RATINGS_SCHEMA,
    SPECIALISED_LENDING_SCHEMA,
)
from rwa_calc.domain.enums import ApproachType, ExposureClass
from tests.fixtures.irb_test_helpers import create_full_irb_model_permissions
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Scenario constants — the single source of truth for test assertions.
# ---------------------------------------------------------------------------

#: Must match ``create_full_irb_model_permissions`` (F-IRB + A-IRB + slotting for
#: every class), or the institution and slotting legs route nowhere.
_FULL_IRB_MODEL_ID: str = "TEST_FULL_IRB"

#: The second model: Foundation IRB for specialised lending and nothing else. No
#: slotting permission, so the F-IRB branch is the first the SL leg can take.
FIRB_SL_MODEL_ID: str = "C2R_FIRB_SL_ONLY"

CP_AIRB_INST: str = "C2R-CP-AIRB-INST"
CP_FIRB_SL: str = "C2R-CP-FIRB-SL"
CP_SLOT_SL: str = "C2R-CP-SLOT-SL"

LN_AIRB_INST: str = "C2R-LN-AIRB-INST"
LN_FIRB_SL: str = "C2R-LN-FIRB-SL"
LN_SLOT_SL: str = "C2R-LN-SLOT-SL"

#: Internal PDs, above the CRR Art. 160(1) 0.03% floor so the floor does not
#: bind and each leg's RWEA is a plain function of its own inputs.
PD_AIRB_INST: float = 0.0040
PD_FIRB_SL: float = 0.0100

#: The institution's own LGD estimate. Its presence is what opens the A-IRB
#: branch (``approach.py``: A-IRB needs an internal PD AND a modelled LGD).
LGD_AIRB_INST: float = 0.35

#: Drawn amounts, in GBP. Distinct and none a multiple of another, so a figure
#: summed from the wrong subset is identifiable from its value alone.
DRAWN_AIRB_INST: float = 6_200_000.0
DRAWN_FIRB_SL: float = 8_300_000.0
DRAWN_SLOT_SL: float = 4_700_000.0

_VALUE_DATE: date = date(2020, 1, 1)
_MATURITY: date = date(2031, 12, 31)  # > both CRR reference dates (2025-06-30, 2025-12-31)

#: ``(approach_applied, exposure_class)`` each leg must resolve to under CRR — the
#: fixture's adequacy contract. If a leg stops resolving here, the C 02.00 row it
#: exists for falls back to dead and the published footing rule over it to
#: "evaluated, never on this row".
C02_IRB_ROWS_EXPECTED_LEG: dict[str, tuple[str, str]] = {
    LN_AIRB_INST: ("advanced_irb", "institution"),
    LN_FIRB_SL: ("foundation_irb", "specialised_lending"),
    LN_SLOT_SL: ("slotting", "specialised_lending"),
}


# ---------------------------------------------------------------------------
# Main public entry point
# ---------------------------------------------------------------------------


def build_reporting_c02_irb_rows_bundle() -> RawDataBundle:
    """Assemble the C 02.00 IRB class-row portfolio as a sealed bundle.

    Sealed against the loader edge contracts by ``make_raw_bundle``, so it is
    shape-identical to a parquet-loaded production bundle. Run it through
    ``PipelineOrchestrator().run_with_data`` under CRR with ``PermissionMode.IRB``.
    """
    return make_raw_bundle(
        counterparties=_counterparties(),
        loans=_loans(),
        ratings=_ratings(),
        model_permissions=_model_permissions(),
        specialised_lending=_specialised_lending(),
    )


# ---------------------------------------------------------------------------
# Table builders (private)
# ---------------------------------------------------------------------------


def _counterparties() -> pl.DataFrame:
    """One obligor per leg. Separate legal entities because PD is assigned per
    obligor and the two SL obligors take different routes."""
    rows: list[dict] = [
        {
            "counterparty_reference": CP_AIRB_INST,
            "entity_type": "institution",
            "country_code": "GB",
        },
        {
            "counterparty_reference": CP_FIRB_SL,
            "entity_type": "specialised_lending",
            "country_code": "GB",
        },
        {
            "counterparty_reference": CP_SLOT_SL,
            "entity_type": "specialised_lending",
            "country_code": "GB",
        },
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA))


def _ratings() -> pl.DataFrame:
    """Internal ratings: a PD under the full-IRB model for the institution, a PD
    under the F-IRB-only model for the F-IRB SL obligor, and the full-IRB model id
    with no PD for the slotting obligor. That last row only attaches the model
    id: the slotting permission on it routes the leg, not the missing PD."""
    rows: list[dict] = [
        _internal(CP_AIRB_INST, model_id=_FULL_IRB_MODEL_ID, pd=PD_AIRB_INST),
        _internal(CP_FIRB_SL, model_id=FIRB_SL_MODEL_ID, pd=PD_FIRB_SL),
        _internal(CP_SLOT_SL, model_id=_FULL_IRB_MODEL_ID, pd=None),
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(RATINGS_SCHEMA))


def _loans() -> pl.DataFrame:
    """One drawn, unmitigated loan per leg. EAD = drawn_amount.

    Only the institution carries ``lgd``: it is the own estimate that opens the
    A-IRB branch. The F-IRB SL leg takes the Art. 161 supervisory LGD, and the
    slotting leg's LGD is not read.
    """
    rows: list[dict] = [
        _loan(LN_AIRB_INST, CP_AIRB_INST, DRAWN_AIRB_INST, lgd=LGD_AIRB_INST),
        _loan(LN_FIRB_SL, CP_FIRB_SL, DRAWN_FIRB_SL),
        _loan(LN_SLOT_SL, CP_SLOT_SL, DRAWN_SLOT_SL),
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(LOAN_SCHEMA))


def _model_permissions() -> pl.DataFrame:
    """The full-IRB permissions plus ONE bespoke row: F-IRB specialised lending
    under :data:`FIRB_SL_MODEL_ID`, with no slotting and no A-IRB beside it."""
    full = create_full_irb_model_permissions().collect()
    firb_sl_only = pl.DataFrame(
        [
            {
                "model_id": FIRB_SL_MODEL_ID,
                "exposure_class": ExposureClass.SPECIALISED_LENDING.value,
                "approach": ApproachType.FIRB.value,
            }
        ],
        schema_overrides=dtypes_of(MODEL_PERMISSIONS_SCHEMA),
    )
    return pl.concat([full, firb_sl_only.select(full.columns)], how="vertical")


def _specialised_lending() -> pl.DataFrame:
    """Both SL obligors are project finance, an Art. 147(8) type that is not
    slotting-only. Only the slotting leg's category is read."""
    rows: list[dict] = [
        {
            "counterparty_reference": CP_FIRB_SL,
            "sl_type": "project_finance",
            "is_hvcre": False,
        },
        {
            "counterparty_reference": CP_SLOT_SL,
            "sl_type": "project_finance",
            "slotting_category": "strong",
            "is_hvcre": False,
        },
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(SPECIALISED_LENDING_SCHEMA))


# ---------------------------------------------------------------------------
# Row helpers (private)
# ---------------------------------------------------------------------------


def _loan(
    loan_reference: str,
    counterparty_reference: str,
    drawn_amount: float,
    *,
    lgd: float | None = None,
) -> dict:
    """Build one loan row dict (unset optional columns take schema defaults)."""
    row: dict = {
        "loan_reference": loan_reference,
        "counterparty_reference": counterparty_reference,
        "product_type": "term_loan",
        "drawn_amount": drawn_amount,
        "currency": "GBP",
        "value_date": _VALUE_DATE,
        "maturity_date": _MATURITY,
        "seniority": "senior",
    }
    if lgd is not None:
        row["lgd"] = lgd
    return row


def _internal(counterparty_reference: str, *, model_id: str, pd: float | None) -> dict:
    """Internal model rating row. ``pd=None`` gives a row that only attaches a
    model id. It does not route anything by itself: the route comes from the
    model's permissions."""
    row: dict = {
        "rating_reference": f"C2R-RTG-{counterparty_reference}",
        "counterparty_reference": counterparty_reference,
        "rating_type": "internal",
        "model_id": model_id,
        "rating_date": _VALUE_DATE,
    }
    if pd is not None:
        row["pd"] = pd
    return row
