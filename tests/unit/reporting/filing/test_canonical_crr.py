"""
The canonical return for a CRR estate: our COREP templates on the EBA's 3.0 taxonomy.

Pipeline position:
    COREPTemplateBundle (CRR) -> filing.build_canonical_return
        -> CanonicalMapping on COREP_OF_IND / COREP_OF_CON (EBA 3.0.1)

Before 1 January 2027 the PRA collects the CRR own-funds return (COR001) on the
EBA's reporting framework 3.0 taxonomy: module COREP_OF_IND for an individual
return, COREP_OF_CON for a consolidated one. The packs are compiled from the
EBA's own table linkbase (``rwa-filer`` release ``3.0.1``), so they are an
anchor our CRR template generators cannot drift with (LESSONS B3).

Key responsibilities pinned here:
- The module follows the consolidation basis; the taxonomy release follows the
  framework, never the reference date.
- Our class-named CRR sheets land on the EBA's sheet codes, and on the EBA's
  open axes where the EBA lays a template out that way (C 08.05 by exposure
  class and approach, C 08.06 by specialised-lending type, C 09 by country).
- An IRB sheet coarser than the EBA's axis (ours is per class; the EBA's also
  splits by own estimates of LGD) is accounted for as unplaced, never guessed.
- Nothing is dropped: every reported cell is placed or listed with a reason.

References:
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND, COREP_OF_CON)
- src/rwa_calc/reporting/filing/canonical.py — the adapter under test
"""

from __future__ import annotations

from datetime import date
from typing import Any

import polars as pl
import pytest

from rwa_calc.domain.enums import ReportingBasis
from rwa_calc.reporting.evidence import ReportingEvidence
from rwa_calc.reporting.filing import bindings
from rwa_calc.reporting.filing.canonical import (
    FILING_MODULE,
    FILING_TAXONOMY,
    REASON_SHEET_COARSER,
    build_canonical_return,
    filing_target,
)
from rwa_calc.reporting.filing.crr_eba import CRR_FILING_TAXONOMY
from rwa_filer.model import ReturnHeader
from rwa_filer.release import resolve_release

from ._builders import build_corep, build_frame

FRAMEWORK = "CRR"
MODULE = "COREP_OF_IND"
REFERENCE_DATE = date(2026, 3, 31)
LEI = "5493001KJTIIGC8Y1R12"


def header(**overrides: Any) -> ReturnHeader:
    fields: dict[str, Any] = {
        "entity_identifier": LEI,
        "reference_date": REFERENCE_DATE,
        "module": MODULE,
    }
    fields.update(overrides)
    return ReturnHeader(**fields)


def mapping(**templates: Any):
    return build_canonical_return(build_corep(FRAMEWORK, **templates), header())


def placed(result) -> list[tuple]:
    return sorted(
        result.canonical.facts.select(
            "table", "sheet", "open_key", "row", "column", "value"
        ).rows(),
        key=repr,
    )


# ---------------------------------------------------------------------------
# Where a return is filed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("basis", "module"),
    [
        (ReportingBasis.INDIVIDUAL, "COREP_OF_IND"),
        (ReportingBasis.SUB_CONSOLIDATED, "COREP_OF_CON"),
        (ReportingBasis.CONSOLIDATED, "COREP_OF_CON"),
    ],
)
def test_a_crr_return_is_filed_on_the_module_of_its_consolidation_basis(
    basis: ReportingBasis, module: str
) -> None:
    # Act
    target = filing_target(FRAMEWORK, basis)

    # Assert
    assert (target.framework, target.module, target.taxonomy) == (
        FRAMEWORK,
        module,
        CRR_FILING_TAXONOMY,
    )


def test_a_basel_3_1_return_is_filed_on_pra001_whatever_its_basis() -> None:
    # Act
    targets = {
        filing_target("BASEL_3_1", basis) for basis in (None, *(b.value for b in ReportingBasis))
    }

    # Assert
    assert {(t.module, t.taxonomy) for t in targets} == {(FILING_MODULE, FILING_TAXONOMY)}


def test_a_crr_return_with_no_consolidation_basis_has_no_module() -> None:
    with pytest.raises(ValueError, match="individual or consolidated"):
        filing_target(FRAMEWORK, None)


def test_an_unknown_consolidation_basis_has_no_module() -> None:
    with pytest.raises(ValueError, match="basis"):
        filing_target(FRAMEWORK, "solo-ish")


def test_a_framework_with_no_return_has_no_module() -> None:
    with pytest.raises(ValueError, match="framework"):
        filing_target("BASEL_4", ReportingBasis.INDIVIDUAL)


def test_the_crr_estate_is_not_filed_under_pra001() -> None:
    with pytest.raises(ValueError, match="COREP_OF_IND"):
        build_canonical_return(build_corep(FRAMEWORK), header(module=FILING_MODULE))


def test_the_basel_3_1_estate_is_not_filed_on_the_eba_taxonomy() -> None:
    with pytest.raises(ValueError, match=FILING_MODULE):
        build_canonical_return(build_corep("BASEL_3_1"), header())


def test_a_module_that_contradicts_the_headers_basis_is_refused() -> None:
    with pytest.raises(ValueError, match="consolidated return is filed under COREP_OF_CON"):
        build_canonical_return(
            build_corep(FRAMEWORK), header(consolidation_basis=ReportingBasis.CONSOLIDATED.value)
        )


@pytest.mark.parametrize("module", ["COREP_OF_IND", "COREP_OF_CON"])
def test_the_crr_estate_is_placed_in_the_eba_pack_of_its_module(module: str) -> None:
    # Act
    result = build_canonical_return(
        build_corep(FRAMEWORK, c_02_00=build_frame({"0010": {"0010": 1.0}})),
        header(module=module),
    )

    # Assert
    assert placed(result) == [("C 02.00", None, None, "0010", "0010", 1.0)]
    assert result.canonical.header.module == module


def test_the_reference_date_does_not_choose_the_crr_taxonomy_release() -> None:
    """A CRR estate is placed on 3.0.1 even for a date the release no longer covers."""
    # Act
    result = build_canonical_return(
        build_corep(FRAMEWORK, c_02_00=build_frame({"0010": {"0010": 1.0}})),
        header(reference_date=date(2027, 3, 31)),
    )

    # Assert
    assert result.placed_cells == 1


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------


def test_a_crr_class_named_sheet_becomes_the_eba_sheet_code() -> None:
    # Arrange — the EBA's C 07.00 sheet 0008 is "Corporates".
    result = mapping(c07_00={"corporate": build_frame({"0010": {"0010": 100.0, "0210": 7.0}})})

    # Act / Assert
    assert placed(result) == [
        ("C 07.00.a", "0008", None, "0010", "0010", 100.0),
        ("C 07.00.b", "0008", None, "0010", "0210", 7.0),
    ]
    assert result.unplaced.is_empty()


def test_a_country_sheet_is_a_member_of_the_ebas_country_axis() -> None:
    # Arrange
    result = mapping(
        c09_01={
            "TOTAL": build_frame({"0010": {"0010": 100.0}}),
            "GB": build_frame({"0010": {"0010": 70.0}}),
        }
    )

    # Act / Assert
    assert placed(result) == [
        ("C 09.01.a", None, "GB", "0010", "0010", 70.0),
        ("C 09.01.a", None, "x1", "0010", "0010", 100.0),
    ]


def test_a_back_testing_sheet_is_a_member_of_the_ebas_class_and_approach_axis() -> None:
    """C 08.05 takes the C 08.01 sheets as members of eba_dim:EAP, in the same order:
    sheet 0015 "Retail - Qualifying revolving" is member x769 of the same label."""
    # Arrange
    result = mapping(c08_05={"retail_qrre": build_frame({"0010": {"0010": 0.02}})})

    # Act / Assert
    assert placed(result) == [("C 08.05", None, "x769", "0010", "0010", 0.02)]


@pytest.mark.parametrize(
    ("sheet", "member"),
    [
        ("project_finance", "x129"),
        ("ipre", "x130"),
        ("object_finance", "x131"),
        ("commodities_finance", "x132"),
    ],
)
def test_a_slotting_sheet_is_a_member_of_the_ebas_specialised_lending_axis(
    sheet: str, member: str
) -> None:
    # Arrange
    result = mapping(c08_06={sheet: build_frame({"0010": {"0010": 5.0}})})

    # Act / Assert
    assert placed(result) == [("C 08.06", None, member, "0010", "0010", 5.0)]


def test_the_ebas_back_testing_axis_is_the_c_08_01_sheet_axis_in_order() -> None:
    """The member map is held to the pack: seventeen members, x755 to x771."""
    # Arrange
    pack = resolve_release(MODULE, CRR_FILING_TAXONOMY).pack
    axis = pack.tables["C 08.05"].open_axis
    sheets = [sheet.code for sheet in pack.tables["C 08.01.a"].z_axes[0].sheets]

    # Assert
    assert axis is not None
    assert [member.split(":")[1] for member in axis.members] == [
        f"x{754 + int(code)}" for code in sheets
    ]


def test_c08_06_binds_exactly_the_columns_the_eba_publishes() -> None:
    """Column 0070 prints Art. 153(5) Table 1: a fixed column, never a data point."""
    # Arrange
    pack = resolve_release(MODULE, CRR_FILING_TAXONOMY).pack

    # Act
    published = {code for code, _ in pack.tables["C 08.06"].columns}

    # Assert
    assert published == set(bindings._C08_06_DATA_POINT_COLUMNS)
    assert "0070" not in published


def test_an_irb_class_the_eba_splits_by_own_estimates_cannot_be_placed() -> None:
    """Our CRR corporate sheet holds F-IRB and A-IRB; the EBA files them apart (0011/0012)."""
    # Arrange
    result = mapping(c08_01={"corporate": build_frame({"0010": {"0010": 100.0}})})

    # Act / Assert
    assert placed(result) == []
    assert result.unplaced.select("template", "sheet", "reason").rows() == [
        ("c08_01", "corporate", REASON_SHEET_COARSER)
    ]


def test_every_reported_crr_cell_is_either_placed_or_accounted_for() -> None:
    # Arrange
    result = mapping(
        c_02_00=build_frame({"0010": {"0010": 1.0}, "9999": {"0010": 2.0}}),
        c07_00={"corporate": build_frame({"0010": {"0010": 3.0, "9999": 4.0}})},
        c08_01={"corporate": build_frame({"0010": {"0010": 5.0}})},
        c08_06={"ipre": build_frame({"0010": {"0010": 6.0}})},
    )

    # Act
    total = result.canonical.facts["value"].sum() + result.unplaced["value"].sum()

    # Assert
    assert result.placed_cells + result.unplaced.height == 6
    assert total == pytest.approx(21.0)


# ---------------------------------------------------------------------------
# Perimeter
# ---------------------------------------------------------------------------


def test_a_crr_return_without_signed_decisions_is_named_by_its_module() -> None:
    # Act
    result = mapping(c_02_00=build_frame({"0010": {"0010": 1.0}}))

    # Assert
    assert result.perimeter_findings == (
        "COREP_OF_IND: firm reporting perimeter and signed filing decisions unavailable",
    )


def test_a_crr_return_with_signed_eba_decisions_has_no_perimeter_finding() -> None:
    # Arrange
    corep = build_corep(
        FRAMEWORK,
        c_02_00=build_frame({"0010": {"0010": 1.0}}),
        reporting_evidence=eba_perimeter(filed=("C_02.00",)),
    )

    # Act
    result = build_canonical_return(corep, header())

    # Assert
    assert result.perimeter_findings == ()
    assert result.canonical.indicators is not None
    assert result.canonical.indicators["C_02.00"] is True


def eba_perimeter(*, filed: tuple[str, ...]) -> ReportingEvidence:
    """Signed decisions on every EBA COREP_OF_IND filing indicator for the quarter."""
    start = date(2026, 1, 1)
    indicators = sorted(resolve_release(MODULE, CRR_FILING_TAXONOMY).pack.filing_indicators)
    return ReportingEvidence(
        reference_date=REFERENCE_DATE,
        previous_submission=date(2025, 12, 31),
        entity=LEI,
        basis="individual",
        effective_from=start,
        effective_to=REFERENCE_DATE,
        source="Quarterly regulatory reporting schedule",
        approved_by="Test reporting officer",
        irb_permission=False,
        geography_required=False,
        ecai_mapping=False,
        annual_backtest_due=False,
        decisions=pl.DataFrame({"indicator": indicators}).with_columns(
            pl.col("indicator").is_in(filed).alias("filed"),
            pl.lit("COR001 filing schedule").alias("rule"),
            pl.lit("Approved quarterly filing scope").alias("decision_basis"),
            pl.lit("Quarterly regulatory reporting schedule").alias("source"),
            pl.lit("Test reporting officer").alias("approved_by"),
            pl.lit(start).alias("effective_from"),
            pl.lit(REFERENCE_DATE).alias("effective_to"),
        ),
    )
