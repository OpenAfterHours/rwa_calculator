"""
CRR IRB quasi-sovereign reporting portfolio — the Art. 147(3)(b)-(c) class axis.

Pipeline position:
    build_reporting_crr_irb_quasi_sovereign_bundle() -> RawDataBundle
        -> PipelineOrchestrator -> AggregatedResultBundle
        -> COREPGenerator / Pillar3Generator

Why this portfolio exists (P1.303): CRR Art. 147(3) assigns "(b) exposures to
multilateral development banks referred to in Article 117(2)" and "(c) exposures to
International Organisations which attract a risk weight of 0 % under Article 118"
to the central-government IRB class (Art. 147(2)(a)). Until P1.303 the classifier
overwrote that class with the Standardised label (``mdb`` /
``international_organisation``), so a central-government IRB permission could not
match a named MDB or an international organisation and the row was routed
Standardised at 0% however complete its IRB inputs. No registered portfolio held
an internally rated named MDB or international organisation, so every gate was
structurally blind to it (LESSONS B5).

Composition (every leg drawn, GBP, one country — GB — so the TOTAL and GB sheets
partition the same legs):

    ref              | obligor                 | approach | Art. 147 class | role
    -----------------|-------------------------|----------|----------------|-------------
    LN_SOV           | central government      | F-IRB    | CGCB           | SURVIVES
    LN_MDB_NAMED     | Art. 117(2) named MDB   | F-IRB    | CGCB           | MOVES (SA->IRB)
    LN_IO            | Art. 118 international  | A-IRB    | CGCB           | MOVES (SA->IRB)
                     | organisation            |          |                |
    LN_MDB_NAMED_SA  | named MDB, no internal  | SA       | mdb (Art. 112) | SA control
                     | rating                  |          |                |

Why each leg is load-bearing:

- ``LN_SOV`` is the two-leg control (LESSONS B5): the central-government sheet
  and C 09.02 row 0010 hold it before AND after the fix, so a fix that moved
  nothing is distinguishable from one that moved the quasi-sovereigns into it.
- ``LN_MDB_NAMED`` carries an internal PD BELOW the CRR Art. 160(1) corporate /
  institution floor (a row PAST the clamp, LESSONS B5 fourth form). On the
  central-government class it takes the pack's sovereign floor (CRR sets none,
  P1.277) and keeps its own PD; left on the ``mdb`` label it would fall to the
  corporate arm and be floored. The floored PD is what tells the two apart.
- ``LN_IO`` carries an own-estimate LGD, which is what routes it A-IRB (CRR full
  IRB grants central governments A-IRB), so the A-IRB rows (C 02.00 row 0310,
  CR7-A A-IRB) are reached, not only F-IRB.
- ``LN_MDB_NAMED_SA`` (external CQS 1, no internal PD -> SA) pins the gate: on SA
  ``mdb`` is the correct Art. 112(1)(d) class (C 07.00 ``mdb`` sheet) and the
  Art. 117(2) 0% stays.

CRR only: under PS1/26 Art. 147(3)(f)-(g) + 147A(1)(a) every MDB and
international organisation is Standardised, so there is no Basel 3.1 case (the
Basel 3.1 arm of the same bundle is a negative control in the acceptance test).

References:
- CRR Art. 147(2)(a), 147(3)(b)-(c); Art. 117(2); Art. 118; Art. 160(1)
- COREP Annex II §3.3.2 (C 08.01 central-government sheet), C 09.02 row 0010
- PS1/26 Art. 147(3)(f)-(g), 147A(1)(a): no Basel 3.1 case
"""

from __future__ import annotations

from datetime import date

import polars as pl

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import COUNTERPARTY_SCHEMA, LOAN_SCHEMA, RATINGS_SCHEMA
from tests.fixtures.irb_test_helpers import create_full_irb_model_permissions
from tests.fixtures.raw_bundle import make_raw_bundle

# ---------------------------------------------------------------------------
# Scenario constants — the single source of truth for test assertions.
# ---------------------------------------------------------------------------

#: Must match ``create_full_irb_model_permissions`` (F-IRB + A-IRB for every IRB
#: class, central governments included), or no row routes IRB at all.
_MODEL_ID: str = "TEST_FULL_IRB"

CP_SOV: str = "QSV-CP-SOV"
CP_MDB_NAMED: str = "QSV-CP-MDB-NAMED"
CP_IO: str = "QSV-CP-IO"
CP_MDB_NAMED_SA: str = "QSV-CP-MDB-NAMED-SA"

LN_SOV: str = "QSV-LN-SOV"
LN_MDB_NAMED: str = "QSV-LN-MDB-NAMED"
LN_IO: str = "QSV-LN-IO"
LN_MDB_NAMED_SA: str = "QSV-LN-MDB-NAMED-SA"

#: Drawn amounts, GBP. Distinct per leg so a mis-placed leg is identifiable from a
#: single cell value without a reverse lookup.
DRAWN_SOV: float = 3_000_000.0
DRAWN_MDB_NAMED: float = 1_000_000.0
DRAWN_IO: float = 2_000_000.0
DRAWN_MDB_NAMED_SA: float = 700_000.0

#: Internal PDs. The named MDB's is below the CRR 0.03% corporate / institution
#: floor on purpose — see the module docstring.
PD_SOV: float = 0.001
PD_MDB_NAMED: float = 0.0002
PD_IO: float = 0.004

#: Own-estimate LGD of the A-IRB international-organisation leg.
LGD_IO: float = 0.30

#: External CQS of the SA named-MDB control (Art. 117(2) weights it 0% anyway).
CQS_MDB_NAMED_SA: int = 1

#: Every IRB leg, with its approach — the population the CRR central-government
#: sheet of C 08.01 and C 09.02 row 0010 must hold.
CRR_CGCB_IRB_LEGS: dict[str, str] = {
    LN_SOV: "foundation_irb",
    LN_MDB_NAMED: "foundation_irb",
    LN_IO: "advanced_irb",
}

#: The quasi-sovereign subset of the above — the legs the fix moves onto IRB.
CRR_MOVED_LEGS: frozenset[str] = frozenset({LN_MDB_NAMED, LN_IO})

_VALUE_DATE: date = date(2020, 1, 1)
#: Beyond every reporting date the gate uses (CRR 2025-06-30 prior, 2025-12-31).
_MATURITY: date = date(2031, 12, 31)


# ---------------------------------------------------------------------------
# Main public entry point
# ---------------------------------------------------------------------------


def build_reporting_crr_irb_quasi_sovereign_bundle() -> RawDataBundle:
    """Assemble the CRR IRB quasi-sovereign portfolio as a sealed bundle.

    Sealed against the loader edge contracts by ``make_raw_bundle``, so it is
    shape-identical to a parquet-loaded production bundle. Run it through
    ``PipelineOrchestrator().run_with_data`` with ``PermissionMode.IRB``: every IRB
    obligor carries an internal PD and the full-IRB ``model_permissions`` cover the
    central-government class; the SA control carries an external rating only.
    """
    return make_raw_bundle(
        counterparties=_counterparties(),
        loans=_loans(),
        ratings=_ratings(),
        model_permissions=create_full_irb_model_permissions(),
    )


# ---------------------------------------------------------------------------
# Table builders (private)
# ---------------------------------------------------------------------------


def _counterparties() -> pl.DataFrame:
    """A central government, two named MDBs and an international organisation, all GB.

    ``mdb_named`` is an Art. 117(2) listed MDB and ``international_org`` an
    Art. 118 organisation — the two entity types Art. 147(3)(b)-(c) put in the
    central-government IRB class. Separate legal entities because PD is an obligor
    attribute.
    """
    rows: list[dict] = [
        {"counterparty_reference": CP_SOV, "entity_type": "sovereign", "country_code": "GB"},
        {"counterparty_reference": CP_MDB_NAMED, "entity_type": "mdb_named", "country_code": "GB"},
        {"counterparty_reference": CP_IO, "entity_type": "international_org", "country_code": "GB"},
        {
            "counterparty_reference": CP_MDB_NAMED_SA,
            "entity_type": "mdb_named",
            "country_code": "GB",
        },
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(COUNTERPARTY_SCHEMA))


def _ratings() -> pl.DataFrame:
    """Internal PDs for the IRB obligors; an external CQS for the SA control (no
    internal PD, so it cannot route IRB)."""
    rows: list[dict] = [
        _internal(CP_SOV, pd=PD_SOV),
        _internal(CP_MDB_NAMED, pd=PD_MDB_NAMED),
        _internal(CP_IO, pd=PD_IO),
        _external(CP_MDB_NAMED_SA, cqs=CQS_MDB_NAMED_SA),
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(RATINGS_SCHEMA))


def _loans() -> pl.DataFrame:
    """One drawn senior term loan per obligor. EAD = drawn_amount.

    Only ``LN_IO`` carries an own-estimate LGD (with
    ``has_sufficient_collateral_data``), which is what routes it A-IRB; the other
    IRB legs resolve F-IRB on the Art. 161 supervisory LGD.
    """
    rows: list[dict] = [
        _loan(LN_SOV, CP_SOV, DRAWN_SOV),
        _loan(LN_MDB_NAMED, CP_MDB_NAMED, DRAWN_MDB_NAMED),
        _loan(LN_IO, CP_IO, DRAWN_IO, lgd=LGD_IO, has_sufficient_collateral_data=True),
        _loan(LN_MDB_NAMED_SA, CP_MDB_NAMED_SA, DRAWN_MDB_NAMED_SA),
    ]
    return pl.DataFrame(rows, schema_overrides=dtypes_of(LOAN_SCHEMA))


# ---------------------------------------------------------------------------
# Row helpers (private)
# ---------------------------------------------------------------------------


def _loan(
    loan_reference: str,
    counterparty_reference: str,
    drawn_amount: float,
    *,
    lgd: float | None = None,
    has_sufficient_collateral_data: bool = False,
) -> dict:
    """Build one plain drawn senior term-loan row (unset columns take schema defaults)."""
    row: dict = {
        "loan_reference": loan_reference,
        "counterparty_reference": counterparty_reference,
        "product_type": "term_loan",
        "drawn_amount": drawn_amount,
        "currency": "GBP",
        "value_date": _VALUE_DATE,
        "maturity_date": _MATURITY,
        "seniority": "senior",
        "has_sufficient_collateral_data": has_sufficient_collateral_data,
    }
    if lgd is not None:
        row["lgd"] = lgd
    return row


def _internal(counterparty_reference: str, *, pd: float) -> dict:
    """Internal model rating row (PD + model_id — the IRB routing pair)."""
    return {
        "rating_reference": f"QSV-RTG-{counterparty_reference}",
        "counterparty_reference": counterparty_reference,
        "rating_type": "internal",
        "pd": pd,
        "model_id": _MODEL_ID,
        "rating_date": _VALUE_DATE,
    }


def _external(counterparty_reference: str, *, cqs: int) -> dict:
    """External ECAI rating row (CQS only, no model_id — never routes IRB)."""
    return {
        "rating_reference": f"QSV-RTG-{counterparty_reference}",
        "counterparty_reference": counterparty_reference,
        "rating_type": "external",
        "rating_agency": "S&P",
        "cqs": cqs,
        "rating_date": _VALUE_DATE,
        "is_solicited": True,
    }
