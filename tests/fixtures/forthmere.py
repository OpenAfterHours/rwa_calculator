"""Run a fictional consolidated UK group through the public PRA001 export path."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from math import exp, isclose, log, sqrt
from pathlib import Path
from statistics import NormalDist
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.api import CreditRiskCalc
from rwa_calc.api.export import ResultExporter
from rwa_calc.config.data_sources import DATA_SOURCES
from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import LENDING_MAPPING_SCHEMA
from rwa_calc.domain.enums import ReportingBasis
from rwa_calc.reporting.corep.irb_movements import IRBMovement, IRBMovementBridge
from rwa_calc.reporting.evidence import LEDGER_SCHEMAS, ReportingEvidence
from rwa_filer.xbrl.reader import read_instance

if TYPE_CHECKING:
    from rwa_calc.api.models import CalculationResponse
    from rwa_calc.reporting.filing.package import FilingOutcome

AS_OF = date(2027, 3, 31)
OPENING = date(2027, 1, 1)
PRIOR = date(2026, 12, 31)
MATURITY = date(2032, 3, 30)  # 1,825 days from the reporting date
GROUP = "FORTHMERE"
TEST_ID = "FORTHMERE-SYNTHETIC"
TEST_SCHEME = "https://example.invalid/filing-id"
SOURCE = "Forthmere synthetic group schedule"
APPROVER = "Synthetic test approver"


@dataclass(frozen=True)
class Position:
    ref: str
    book: str
    amount: float
    entity_type: str
    model: str | None = None
    intragroup: str | None = None


POSITIONS = (
    Position("CONSUMER", "RETAIL", 120_000, "individual", "RETAIL-POOL"),
    Position("MORTGAGE", "RETAIL", 240_000, "individual"),
    Position("SME", "COMMERCIAL", 600_000, "corporate"),
    Position("CORPORATE", "COMMERCIAL", 2_000_000, "corporate", "CORP-FIRB"),
    Position("TREASURY", "TREASURY", 1_000_000, "sovereign"),
    Position("INTERNAL", "TREASURY", 400_000, "institution", intragroup="RETAIL"),
)


def _party(p: Position) -> dict:
    retail = p.entity_type == "individual"
    return {
        "counterparty_reference": p.ref,
        "counterparty_name": p.ref,
        "entity_type": p.entity_type,
        "country_code": "GB",
        "annual_revenue": 20_000_000.0 if p.ref == "SME" else 100_000_000.0,
        "total_assets": 150_000_000.0,
        "default_status": False,
        "is_natural_person": retail,
        "is_managed_as_retail": retail,
        "borrower_income_currency": "GBP",
    }


def _loan(p: Position) -> dict:
    return {
        "loan_reference": p.ref,
        "product_type": "mortgage" if p.ref == "MORTGAGE" else "term_loan",
        "book_code": p.book,
        "counterparty_reference": p.ref,
        "value_date": OPENING,
        "maturity_date": MATURITY,
        "currency": "GBP",
        "drawn_amount": p.amount,
        "interest": 0.0,
        "due_diligence_performed": True,
        "lgd": 0.40 if p.model == "RETAIL-POOL" else None,
        "seniority": "senior",
        "intragroup_entity_reference": p.intragroup,
    }


def _facility(p: Position) -> dict:
    return {
        "facility_reference": f"F-{p.ref}",
        "product_type": "term_facility",
        "book_code": p.book,
        "counterparty_reference": p.ref,
        "value_date": OPENING,
        "maturity_date": MATURITY,
        "currency": "GBP",
        "limit": p.amount,
        "committed": True,
        "is_revolving": False,
        "seniority": "senior",
        "risk_type": "FR",
        "intragroup_entity_reference": p.intragroup,
    }


def _rating(p: Position) -> dict:
    return {
        "rating_reference": f"R-{p.ref}",
        "counterparty_reference": p.ref,
        "rating_type": "internal",
        "internal_rating_grade": "TEST-GRADE",
        "model_id": p.model,
        "rating_date": OPENING,
        "pd": 0.02 if p.model == "RETAIL-POOL" else 0.01,
    }


def _entities() -> list[dict]:
    return [
        {
            "entity_reference": ref,
            "entity_name": name,
            "parent_entity_reference": parent,
            "institution_type": kind,
        }
        for ref, name, parent, kind in (
            (GROUP, "Forthmere Banking Group", None, "crr_consolidation_entity"),
            ("RETAIL", "Forthmere Retail", GROUP, "ring_fenced_body"),
            ("COMMERCIAL", "Forthmere Commercial", GROUP, None),
            ("TREASURY", "Forthmere Treasury", GROUP, None),
        )
    ]


def write_inputs(directory: Path) -> None:
    """Write auditable source data through the same file layout used by the API."""
    sources = {source.id: source.get_path("parquet") for source in DATA_SOURCES}
    tables = {
        "counterparties": [_party(p) for p in POSITIONS],
        "loans": [_loan(p) for p in POSITIONS],
        "facilities": [_facility(p) for p in POSITIONS],
        "facility_mapping": [
            {
                "parent_facility_reference": f"F-{p.ref}",
                "child_reference": p.ref,
                "child_type": "loan",
            }
            for p in POSITIONS
        ],
        "reporting_entities": _entities(),
        "book_entity_mapping": [
            {"book_code": book, "reporting_entity_reference": book}
            for book in ("RETAIL", "COMMERCIAL", "TREASURY")
        ],
        "ratings": [_rating(p) for p in POSITIONS if p.model],
        "model_permissions": [
            {"model_id": "CORP-FIRB", "exposure_class": "corporate", "approach": "foundation_irb"},
            {
                "model_id": "RETAIL-POOL",
                "exposure_class": "retail_other",
                "approach": "advanced_irb",
            },
        ],
        "collateral": [
            {
                "collateral_reference": "HOME",
                "collateral_type": "real_estate",
                "beneficiary_reference": "MORTGAGE",
                "beneficiary_type": "loan",
                "currency": "GBP",
                "market_value": 480_000.0,
                "nominal_value": 480_000.0,
                "valuation_type": "market",
                "valuation_date": AS_OF,
                "property_ltv": 0.5,
                "is_qualifying_re": True,
                "property_type": "residential",
                "is_income_producing": False,
                "is_first_lien": True,
                "is_eligible_financial_collateral": False,
                "is_eligible_irb_collateral": True,
            }
        ],
    }
    for name, rows in tables.items():
        path = directory / sources[name]
        path.parent.mkdir(parents=True, exist_ok=True)
        pl.DataFrame(rows, infer_schema_length=None).write_parquet(path)
    lending = directory / sources["lending_mapping"]
    lending.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(schema=dtypes_of(LENDING_MAPPING_SCHEMA)).write_parquet(lending)


def calculate(directory: Path, entity: str = GROUP) -> CalculationResponse:
    return CreditRiskCalc(
        data_path=directory,
        framework="BASEL_3_1",
        reporting_date=AS_OF,
        permission_mode="irb",
        reporting_entity=entity,
        reporting_basis=ReportingBasis.CONSOLIDATED
        if entity == GROUP
        else ReportingBasis.INDIVIDUAL,
    ).calculate()


def expected_irb(ead: float, pd: float, lgd: float, *, maturity: float | None = None) -> float:
    """Independent application of Arts 153 and 154, without production helpers."""
    if maturity is None:
        blend = (1 - exp(-35 * pd)) / (1 - exp(-35))
        correlation = 0.03 * blend + 0.16 * (1 - blend)
        maturity_factor = 1.0
    else:
        blend = (1 - exp(-50 * pd)) / (1 - exp(-50))
        correlation = 0.12 * blend + 0.24 * (1 - blend)
        b = (0.11852 - 0.05478 * log(pd)) ** 2
        maturity_factor = (1 + (maturity - 2.5) * b) / (1 - 1.5 * b)
    n = NormalDist()
    stressed_pd = n.cdf(
        (n.inv_cdf(pd) + sqrt(correlation) * n.inv_cdf(0.999)) / sqrt(1 - correlation)
    )
    return 12.5 * ead * lgd * (stressed_pd - pd) * maturity_factor


def expected_positions() -> dict[str, tuple[str, float, float]]:
    """Approach, EAD and RWA controls, kept separate from reported results."""
    return {
        "MORTGAGE": ("standardised", 240_000, 240_000 * 0.20),
        "SME": ("standardised", 600_000, 600_000 * 0.85),
        "TREASURY": ("standardised", 1_000_000, 0),
        "CONSUMER": ("advanced_irb", 120_000, expected_irb(120_000, 0.02, 0.40)),
        "CORPORATE": ("foundation_irb", 2_000_000, expected_irb(2_000_000, 0.01, 0.40, maturity=5)),
    }


MARKET = 150_000.0
OPERATIONAL = 900_000.0
SETTLEMENT = 20_000.0
OTHER_RISK = MARKET + OPERATIONAL + SETTLEMENT
FLOOR_ADJUSTMENT = 50_000.0


def reporting_evidence() -> ReportingEvidence:
    """Document affirmative and negative synthetic decisions; leave unknowns unsigned."""
    positive = {
        "C01.00.01": "Group capital resources are in scope; no sourced amounts supplied yet.",
        "C03.00.01": "Group ratios are in scope; the capital resources source is still missing.",
        "C08.04.01": "Reconcile new IRB credit exposures to the prior quarter and closing book.",
        "C04.00.01": "Group memorandum items are in scope; no complete source supplied.",
        "OF02.00.01": "Consolidated risk exposure, contributors and output floor apply.",
        "OF02.01.01": "Consolidated output floor breakdown applies.",
        "OF07.00.01": "The group has standardised credit exposures.",
        "OF08.01.01": "The group has corporate Foundation and retail IRB exposures.",
        "OF08.02.01": "The group has current IRB grades and pools.",
        "OF08.03.01": "The group reports the non-defaulted IRB PD breakdown.",
        "OF08.07.01": "The group has IRB permission and reports the remaining IRB information.",
        "OF09.01.01": "Standardised approach total remains in scope.",
        "OF09.02.01": "IRB total remains in scope.",
    }
    negative = {
        "C13.01.01": "No securitisation positions in the declared synthetic inventory.",
        "OF08.05.01": "Neither IRB model uses the Article 180(1)(f) mapping method.",
    }
    decisions = [
        {
            "indicator": indicator,
            "filed": filed,
            "rule": "Forthmere synthetic template applicability schedule",
            "decision_basis": reason,
            "source": SOURCE,
            "approved_by": APPROVER,
            "effective_from": OPENING,
            "effective_to": AS_OF,
        }
        for filed, items in ((True, positive), (False, negative))
        for indicator, reason in items.items()
    ]
    contributors = [
        {
            "risk": risk,
            "reference_date": AS_OF,
            "entity": GROUP,
            "basis": "consolidated",
            "source": f"Synthetic {risk} risk ledger",
            "approved_by": APPROVER,
            "own_modelled": 0.0,
            "own_standardised": amount,
            "standardised_floor": amount,
        }
        for risk, amount in (
            ("market", MARKET),
            ("operational", OPERATIONAL),
            ("settlement", SETTLEMENT),
        )
    ]
    return ReportingEvidence(
        reference_date=AS_OF,
        previous_submission=PRIOR,
        entity=GROUP,
        basis="consolidated",
        effective_from=OPENING,
        effective_to=AS_OF,
        source=SOURCE,
        approved_by=APPROVER,
        filing_identifier=TEST_ID,
        irb_permission=True,
        geography_required=False,
        ecai_mapping=False,
        annual_backtest_due=False,
        movements=pl.DataFrame(schema=LEDGER_SCHEMAS["movements"]),
        contributors=pl.DataFrame(contributors),
        decisions=pl.DataFrame(decisions),
        expected_u_trea=sum(row[2] for row in expected_positions().values()) + OTHER_RISK,
        # Home mortgage 20%, SME 85%, consumer book 75%, unrated corporate 100%, UK sovereign 0%.
        expected_s_trea=48_000 + 510_000 + 90_000 + 2_000_000 + OTHER_RISK,
        floor_adjustment=FLOOR_ADJUSTMENT,
    )


def export(
    response: CalculationResponse, directory: Path, *, diagnostic: bool = False
) -> FilingOutcome:
    # Both IRB positions originated after the independently declared 31 December
    # empty IRB credit book. This is not an assumption about any real bank.
    opening = pl.LazyFrame(schema={"reporting_approach": pl.String, "rwa_final": pl.Float64})
    expected = expected_positions()
    movements = tuple(
        IRBMovement("asset_size", Decimal(str(expected[ref][2])), f"ORIGINATION-{ref}")
        for ref in ("CORPORATE", "CONSUMER")
    )
    bridge = IRBMovementBridge(
        PRIOR,
        AS_OF,
        GROUP,
        "consolidated",
        Decimal(0),
        sum((movement.amount for movement in movements), start=Decimal(0)),
        movements,
    )
    return ResultExporter().export_filing_package(
        response,
        directory,
        entity_identifier=TEST_ID,
        entity_scheme=TEST_SCHEME,
        reference_date=AS_OF,
        monetary_decimals=2,
        previous_period_results=opening,
        movement_bridge=bridge,
        allow_incomplete=diagnostic,
        allow_rule_breaks=diagnostic,
        # The reserved test scheme is one the Bank rejects (STR008): the file is
        # written only as a diagnostic, never as something that could be filed.
        allow_structure_findings=diagnostic,
        name="FORTHMERE-NOT-FOR-SUBMISSION",
    )


def _compare(label: str, actual: float, expected: float) -> None:
    if not isclose(actual, expected, rel_tol=0, abs_tol=0.005):
        raise ValueError(f"{label}: actual {actual!r}, independently expected {expected!r}")


def check_positions(positions: pl.DataFrame) -> None:
    expected = expected_positions()
    if sorted(positions["exposure_reference"].to_list()) != sorted(expected):
        raise ValueError(
            "Group population differs from the independently declared external inventory"
        )
    for row in positions.iter_rows(named=True):
        ref = row["exposure_reference"]
        approach, ead, rwa = expected[ref]
        if row["approach_applied"] != approach:
            raise ValueError(
                f"{ref}: actual approach {row['approach_applied']}, expected {approach}"
            )
        _compare(f"{ref} EAD", row["ead_final"], ead)
        _compare(f"{ref} RWA", row["rwa_final"], rwa)


def check_instance(cells: pl.DataFrame) -> pl.DataFrame:
    """Reconcile selected facts read from the written XBRL, not the pre-export frames."""
    expected = expected_positions()
    u_trea = sum(row[2] for row in expected.values()) + OTHER_RISK
    s_trea = 48_000 + 510_000 + 90_000 + 2_000_000 + OTHER_RISK
    irb = "OF08.01.01.01"
    own = "OF02.00.01.01"
    sa = "OF07.00.01.01"
    irb_total = sum(expected[key][2] for key in ("CORPORATE", "CONSUMER"))
    cases = [
        ("C08.04.01.01", "", "", "0010", "0010", 0.0),
        ("C08.04.01.01", "", "", "0020", "0010", irb_total),
        ("C08.04.01.01", "", "", "0090", "0010", irb_total),
        (own, "", "", "0010", "0010", u_trea),
        (own, "", "", "0010", "0030", 0.60 * s_trea + FLOOR_ADJUSTMENT),
        (own, "", "", "0035", "0030", 0.60),
        (own, "", "", "0036", "0030", FLOOR_ADJUSTMENT),
        (own, "", "", "0040", "0020", s_trea - OTHER_RISK),
        (own, "", "", "0490", "0010", SETTLEMENT),
        (own, "", "", "0520", "0010", MARKET),
        (own, "", "", "0590", "0010", OPERATIONAL),
        (sa, "0001", "", "0010", "0200", 1_840_000.0),
        (sa, "0001", "", "0010", "0220", 558_000.0),
        (irb, "0012", "", "0010", "0110", expected["CORPORATE"][1]),
        (irb, "0012", "", "0010", "0260", expected["CORPORATE"][2]),
        (irb, "0017", "", "0010", "0110", expected["CONSUMER"][1]),
        (irb, "0017", "", "0010", "0260", expected["CONSUMER"][2]),
        ("OF09.01.01.01", "", "x1", "0170", "0075", 1_840_000.0),
        ("OF09.01.01.01", "", "x1", "0170", "0090", 558_000.0),
        ("OF09.02.01.01", "", "x1", "0150", "0105", 2_120_000.0),
        (
            "OF09.02.01.01",
            "",
            "x1",
            "0150",
            "0110",
            sum(expected[k][2] for k in ("CORPORATE", "CONSUMER")),
        ),
    ]
    cells = cells.with_columns(pl.col("sheet", "open_key").fill_null(""))
    records = []
    for table, sheet, open_key, row, col, amount in cases:
        coords = {"table": table, "sheet": sheet, "open_key": open_key, "row": row, "column": col}
        matches = cells.filter(**coords)["value"]
        if len(matches) != 1 or matches.item() is None:
            raise ValueError(f"Expected one numeric fact: {coords}; got {matches.to_list()}")
        actual = matches.item()
        _compare(str(coords), actual, amount)
        records.append(coords | {"expected": amount, "actual": actual})
    return pl.DataFrame(records)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for synthetic evidence")
    args = parser.parse_args()
    output: Path = args.output
    output.mkdir(parents=True, exist_ok=False)
    inputs = output / "inputs"
    write_inputs(inputs)
    evidence_dir = inputs / "reporting"
    evidence_dir.mkdir()
    reporting_evidence().write_snapshot(evidence_dir)
    response = calculate(inputs)
    if not response.success:
        raise RuntimeError(response.errors)
    positions = response.collect_results().select(
        "exposure_reference", "approach_applied", "exposure_class", "ead_final", "rwa_final"
    )
    check_positions(positions)
    positions.sort("exposure_reference").write_csv(output / "positions.csv")
    strict = export(response, output / "strict")
    diagnostic = export(response, output / "diagnostic", diagnostic=True)
    if diagnostic.package is None or diagnostic.package.instance_path is None:
        raise RuntimeError(f"No diagnostic instance was written: {diagnostic.blocked_by}")
    validation = diagnostic.package.validation
    instance = read_instance(diagnostic.package.instance_path, taxonomy="4.1.1")
    check_instance(instance.ret.facts).write_csv(output / "instance-checks.csv")
    if strict.written or diagnostic.is_submittable:
        raise RuntimeError("The known incomplete fixture must not be treated as submittable")
    report = {
        "instance_sha256": sha256(diagnostic.package.instance_path.read_bytes()).hexdigest(),
        "input_entity": response.reporting_entity,
        "input_basis": response.reporting_basis,
        "strict_written": strict.written,
        "strict_blocked_by": strict.blocked_by,
        "submittable": diagnostic.is_submittable,
        "status": validation.status,
        "diagnostic_blocked_by": diagnostic.blocked_by,
        "perimeter_findings": diagnostic.mapping.perimeter_findings,
        "missing_reporting_inputs": diagnostic.missing_reporting_inputs,
        "missing_source_cells": diagnostic.mapping.missing_sources.to_dicts(),
        "unplaced_nonzero": diagnostic.unplaced_figures.height,
        "blocking": [
            {"subject": f.subject, "code": f.code, "message": f.message}
            for f in validation.blocking
        ],
        "warnings": [
            {"subject": f.subject, "code": f.code, "message": f.message}
            for f in validation.findings
            if not f.is_blocking
        ],
    }
    (output / "status.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
