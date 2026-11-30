"""
P1.400 portfolio — an obligor flagged for the Art. 153(2) 1.25x multiplier is a
financial sector entity (Basel 3.1).

Pipeline position:
    build_p1_400_bundle() -> RawDataBundle -> PipelineOrchestrator
        -> AggregatedResultBundle (both regimes, ``PermissionMode.IRB``)

Why it exists. PS1/26 Art. 153(2) applies the 1.25 multiplier "for all exposures
to large financial sector entities and unregulated financial sector entities",
and the IRB Part glossary (rule 1.3) defines BOTH populations as financial sector
entities: a large FSE "means any financial sector entity whose total assets ...",
an unregulated FSE "means a financial sector entity that is not prudentially
regulated ...". So an obligor the firm flags ``apply_fi_scalar=True`` is an FSE,
and three Basel 3.1 consequences follow that the engine used to key on the raw
``is_financial_sector_entity`` input alone:

- Art. 147(4C)(b)(i): the financial-corporates-and-large-corporates subclass;
- Art. 147A(1)(e): F-IRB only, A-IRB blocked even with an own LGD estimate;
- Art. 161(1)(a): 45% senior F-IRB LGD (and Foundation Collateral Method LGDU),
  not the Art. 161(1)(aa) 40% for "corporates which are not financial sector
  entities".

Composition — one counterparty per limb, every corporate that stays corporate the
same size (GBP 400m revenue, below the GBP 440m large-corporate test) so the FSE
status is the only thing that can move its subclass:

    ref               | obligor                                   | loan(s)
    ------------------|-------------------------------------------|-------------------------------
    P400-CP-FLAG      | corporate, apply_fi_scalar=True,          | LN_FLAG (unsecured, F-IRB);
                      | is_financial_sector_entity=False          | LN_FLAG_COLL (half cash-secured)
    P400-CP-FLAG-AIRB | the same flags, loan carries an own LGD   | LN_FLAG_AIRB (own LGD 0.50)
    P400-CP-FSE       | plain sub-threshold FSE (GBP 5bn assets), | LN_FSE (unsecured, F-IRB)
                      | apply_fi_scalar unset                     |
    P400-CP-CORP      | ordinary corporate, neither flag          | LN_CORP (the non-FSE control)
    P400-CP-RETAIL    | natural person, retail, apply_fi_scalar   | LN_RETAIL (own LGD, A-IRB)
    P400-CP-SME-RTL   | SME corporate (not a natural person),     | LN_SME_RTL (own LGD, GBP 200k:
                      | managed as retail, apply_fi_scalar=True,  | reclassified to retail_other,
                      | is_financial_sector_entity=False          | A-IRB)

``P400-CP-FSE`` is the guard against the nearest sibling: ``requires_fi_scalar``
(``engine/classify/subtypes.py``) is ``apply_fi_scalar OR (FSE AND large)``, and an
implementation reusing it as the effective-FSE carrier would drop this
sub-threshold FSE to 40% and ``corporate_other``. ``P400-CP-RETAIL`` is the class
scope: the A-IRB block is not class-gated, so a class-agnostic implication would
push a retail leg off A-IRB.

``P400-CP-SME-RTL`` pins WHERE the derivation runs. Its obligor is a corporate,
not a natural person, so the only thing that takes it out of scope is its FINAL
class: ``reclassify_corporate_to_retail`` (Art. 147(5)) moves it from corporate to
``retail_other`` because it is managed as retail, SME-sized, under the retail
threshold and carries an own LGD. A derivation placed next to its sibling
``requires_fi_scalar`` (inside ``classify_exposure_subtypes``, or earlier in
``derive_independent_flags``) still sees the corporate class, reads the flag as
FSE status, and the Art. 147A A-IRB block then pushes the retail leg to the
Standardised Approach (F-IRB is not available for retail).

References:
- PS1/26 Art. 153(2); IRB Part rule 1.3 (large / unregulated FSE definitions)
- PS1/26 Art. 147(4C)(b)(i), 147A(1)(e), 161(1)(a)/(aa)
- PS1/26 Art. 147(5) (retail class: the corporate-to-retail reclassification)
- CRR Art. 142(1)(4)/(5), 153(2), 161(1)(a) (no FSE split; regression only)
"""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import (
    COLLATERAL_SCHEMA,
    COUNTERPARTY_SCHEMA,
    LOAN_SCHEMA,
    RATINGS_SCHEMA,
)
from tests.fixtures.irb_test_helpers import create_full_irb_model_permissions
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Scenario constants — the single source of truth for test assertions.
# ---------------------------------------------------------------------------

#: Must match ``create_full_irb_model_permissions``.
_MODEL_ID: str = "TEST_FULL_IRB"

CP_FLAG: str = "P400-CP-FLAG"
CP_FLAG_AIRB: str = "P400-CP-FLAG-AIRB"
CP_FSE: str = "P400-CP-FSE"
CP_CORP: str = "P400-CP-CORP"
CP_RETAIL: str = "P400-CP-RETAIL"
CP_SME_RTL: str = "P400-CP-SME-RTL"

LN_FLAG: str = "P400-LN-FLAG"
LN_FLAG_COLL: str = "P400-LN-FLAG-COLL"
LN_FLAG_AIRB: str = "P400-LN-FLAG-AIRB"
LN_FSE: str = "P400-LN-FSE"
LN_CORP: str = "P400-LN-CORP"
LN_RETAIL: str = "P400-LN-RETAIL"
LN_SME_RTL: str = "P400-LN-SME-RTL"

#: Every corporate is sized identically: GBP 400m revenue is below the GBP 440m
#: Art. 147(4C)(b)(ii) large-corporate test, so only FSE status can make a leg
#: ``corporate_financial_large``.
CORPORATE_REVENUE: float = 400_000_000.0

#: The plain FSE's total assets: well below the GBP 79bn large-FSE size test, so
#: ``requires_fi_scalar`` is False for it and only the raw FSE flag makes it an FSE.
FSE_TOTAL_ASSETS: float = 5_000_000_000.0

PD_CORPORATE: float = 0.0180
PD_RETAIL: float = 0.0250
PD_SME_RTL: float = 0.0200

#: ``P400-CP-SME-RTL``'s size: SME by turnover, far below the pack's SME turnover
#: threshold in either regime, so ``reclassify_corporate_to_retail`` can fire.
SME_RTL_REVENUE: float = 5_000_000.0
SME_RTL_TOTAL_ASSETS: float = 4_000_000.0

#: The own-estimate LGD on ``LN_FLAG_AIRB``. ABOVE the 45% supervisory value on
#: purpose: blocking A-IRB under Art. 147A(1)(e) then LOWERS this leg's RWA, which
#: is the RWA-reducing limb of the change and must be visible in a test.
OWN_LGD_FLAG_AIRB: float = 0.50
LGD_RETAIL: float = 0.45
#: The own-estimate LGD on ``LN_SME_RTL`` — the corporate-to-retail
#: reclassification needs one (internally modelled LGD).
LGD_SME_RTL: float = 0.30

DRAWN_FLAG: float = 3_300_000.0
DRAWN_FLAG_COLL: float = 2_000_000.0
DRAWN_FLAG_AIRB: float = 3_300_000.0
DRAWN_FSE: float = 2_900_000.0
DRAWN_CORP: float = 3_300_000.0
DRAWN_RETAIL: float = 210_000.0
#: Far below the retail aggregate-exposure threshold in either regime, so
#: ``qualifies_as_retail`` holds.
DRAWN_SME_RTL: float = 200_000.0

#: Cash pledged to ``LN_FLAG_COLL``: exactly half the drawn amount, no haircut
#: (Art. 224 cash, same currency), so the Foundation Collateral Method LGD* is
#: half the unsecured LGDU — 0.225 at the 45% FSE LGDU, 0.20 at 40%.
CASH_FLAG_COLL: float = 1_000_000.0

#: The Basel 3.1 supervisory values the tests assert (PS1/26 Art. 161(1)).
FIRB_LGD_FSE: float = 0.45
FIRB_LGD_NON_FSE: float = 0.40

_VALUE_DATE: date = date(2020, 1, 1)
_MATURITY: date = date(2031, 12, 31)


# ---------------------------------------------------------------------------
# Main public entry point
# ---------------------------------------------------------------------------


def build_p1_400_bundle() -> RawDataBundle:
    """Assemble the P1.400 portfolio as a sealed raw bundle.

    Sealed against the loader edge contracts by ``make_raw_bundle``, so it is
    shape-identical to a parquet-loaded bundle. Run it through
    ``PipelineOrchestrator().run_with_data`` with ``PermissionMode.IRB``.
    """
    return make_raw_bundle(
        counterparties=_counterparties(),
        loans=_loans(),
        ratings=_ratings(),
        collateral=_collateral(),
        model_permissions=create_full_irb_model_permissions(),
    )


# ---------------------------------------------------------------------------
# Table builders (private)
# ---------------------------------------------------------------------------


def _counterparties() -> pl.DataFrame:
    """One counterparty per limb (module docstring table)."""
    rows: list[dict] = [
        _corporate(CP_FLAG, apply_fi_scalar=True, is_fse=False),
        _corporate(CP_FLAG_AIRB, apply_fi_scalar=True, is_fse=False),
        {
            **_corporate(CP_FSE, apply_fi_scalar=False, is_fse=True),
            "total_assets": FSE_TOTAL_ASSETS,
        },
        _corporate(CP_CORP, apply_fi_scalar=False, is_fse=False),
        {
            "counterparty_reference": CP_RETAIL,
            "entity_type": "individual",
            "country_code": "GB",
            "is_natural_person": True,
            "is_managed_as_retail": True,
            # Contradictory input: a natural person cannot be a large or
            # unregulated financial sector entity. The flag must NOT be read as
            # FSE status (CLS019), so the retail leg keeps A-IRB.
            "apply_fi_scalar": True,
        },
        {
            # Not a natural person: only the corporate-to-retail
            # reclassification (its FINAL class) takes it out of FSE scope.
            "counterparty_reference": CP_SME_RTL,
            "entity_type": "corporate",
            "country_code": "GB",
            "annual_revenue": SME_RTL_REVENUE,
            "total_assets": SME_RTL_TOTAL_ASSETS,
            "is_managed_as_retail": True,
            "apply_fi_scalar": True,
            "is_financial_sector_entity": False,
        },
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA))


def _loans() -> pl.DataFrame:
    """Unsecured senior term loans, one secured by cash, three with own LGDs."""
    rows: list[dict] = [
        _loan(LN_FLAG, CP_FLAG, DRAWN_FLAG),
        _loan(LN_FLAG_COLL, CP_FLAG, DRAWN_FLAG_COLL),
        _loan(LN_FLAG_AIRB, CP_FLAG_AIRB, DRAWN_FLAG_AIRB, lgd=OWN_LGD_FLAG_AIRB),
        _loan(LN_FSE, CP_FSE, DRAWN_FSE),
        _loan(LN_CORP, CP_CORP, DRAWN_CORP),
        _loan(LN_RETAIL, CP_RETAIL, DRAWN_RETAIL, lgd=LGD_RETAIL),
        _loan(LN_SME_RTL, CP_SME_RTL, DRAWN_SME_RTL, lgd=LGD_SME_RTL),
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(LOAN_SCHEMA))


def _ratings() -> pl.DataFrame:
    """Internal PDs — an internal PD plus the full-IRB permission routes IRB."""
    rows: list[dict] = [
        _internal(reference, pd=PD_CORPORATE)
        for reference in (CP_FLAG, CP_FLAG_AIRB, CP_FSE, CP_CORP)
    ]
    rows.append(_internal(CP_RETAIL, pd=PD_RETAIL))
    rows.append(_internal(CP_SME_RTL, pd=PD_SME_RTL))
    return pl.DataFrame(rows, schema_overrides=dtypes_of(RATINGS_SCHEMA))


def _collateral() -> pl.DataFrame:
    """Eligible GBP cash on ``LN_FLAG_COLL`` — the Foundation Collateral Method leg."""
    rows: list[dict] = [
        {
            "collateral_reference": "P400-COLL-CASH",
            "collateral_type": "cash",
            "is_eligible_irb_collateral": True,
            # Art. 207 attestation: without it the Foundation Collateral Method
            # recognises no financial collateral (CRM031, P1.445) and the leg
            # shows the unsecured 45% — indistinguishable from the 45% LGDU.
            "is_eligible_financial_collateral": True,
            "market_value": CASH_FLAG_COLL,
            "currency": "GBP",
            "beneficiary_type": "loan",
            "beneficiary_reference": LN_FLAG_COLL,
        }
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(COLLATERAL_SCHEMA))


# ---------------------------------------------------------------------------
# Row helpers (private)
# ---------------------------------------------------------------------------


def _corporate(reference: str, *, apply_fi_scalar: bool, is_fse: bool) -> dict:
    """A GB corporate at :data:`CORPORATE_REVENUE` with the two FSE-related flags."""
    return {
        "counterparty_reference": reference,
        "entity_type": "corporate",
        "country_code": "GB",
        "annual_revenue": CORPORATE_REVENUE,
        "apply_fi_scalar": apply_fi_scalar,
        "is_financial_sector_entity": is_fse,
    }


def _loan(
    loan_reference: str,
    counterparty_reference: str,
    drawn_amount: float,
    *,
    lgd: float | None = None,
) -> dict:
    """One senior GBP term loan; an ``lgd`` makes it A-IRB-eligible."""
    row: dict = {
        "loan_reference": loan_reference,
        "counterparty_reference": counterparty_reference,
        "product_type": "term_loan",
        "drawn_amount": drawn_amount,
        "currency": "GBP",
        "value_date": _VALUE_DATE,
        "maturity_date": _MATURITY,
        "seniority": "senior",
        "has_sufficient_collateral_data": lgd is not None,
    }
    if lgd is not None:
        row["lgd"] = lgd
    return row


def _internal(counterparty_reference: str, *, pd: float) -> dict:
    """Internal model rating row (PD + model_id — the IRB routing pair)."""
    return {
        "rating_reference": f"P400-RTG-{counterparty_reference}",
        "counterparty_reference": counterparty_reference,
        "rating_type": "internal",
        "pd": pd,
        "model_id": _MODEL_ID,
        "rating_date": _VALUE_DATE,
    }
