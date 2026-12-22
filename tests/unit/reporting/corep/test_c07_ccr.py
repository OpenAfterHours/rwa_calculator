"""
COREP C 07.00 — counterparty-credit-risk rows (0090-0130) and the QCCP "of which".

Annex II puts CCR exposures in C 07.00 rows 0090-0130: row 0110 is the additive
parent (ALL derivative netting sets, including QCCP-cleared ones) and row 0120 is
its "of which: centrally cleared through a QCCP" subset.

The QCCP discriminator is the project's canonical one —
``(cp_entity_type == "ccp") & cp_is_qccp.fill_null(True)`` — under which an ABSENT
flag on a ``ccp`` entity QUALIFIES, and only an explicit ``False`` demotes it:
- engine/sa/risk_weights.py (the Art. 306(1)(a) 2% pin)
- engine/aggregator/aggregator.py (the rwa_ccr_qccp_trade partition)
- reporting/pillar3/templates.py (mirrors the aggregator partition)
- data/schemas.py ("only an explicit False demotes a ccp entity_type")

A null flag therefore lands in row 0120. Keying the row on a bare
``cp_is_qccp == True`` silently under-reported the "of which" cell while the same
sheet's 2% risk-weight band showed the exposure — the regression these tests pin.

References:
- COREP Annex II, C 07.00 rows 0110/0120; CRR Art. 301(1), Art. 306(1)(a)
- docs/plans/c07-ccr-derivatives.md
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.reporting.corep.c07 import c07_class_sheets, c07_population
from tests.fixtures.recon_ledger import LedgerShimCorepGenerator


def _ccr_derivative_results() -> pl.LazyFrame:
    """Derivative netting-set rows (risk_type == "CCR_DERIVATIVE") on the institution sheet.

    - CCR_QCCP_NULL_FLAG: a ``ccp`` counterparty whose ``cp_is_qccp`` flag is
      NULL. Under the canonical QCCP rule an absent flag QUALIFIES, so this
      netting set is risk-weighted at the Art. 306(1)(a) 2% pin.
    - CCR_CCP_DEMOTED: a ``ccp`` counterparty with an explicit
      ``cp_is_qccp = False`` — only an explicit False demotes it, so it takes
      the ordinary institution weight (20%).
    - CCR_BANK: a bilateral (non-CCP) bank netting set, 20%.
    - SA_INST_LOAN: a plain SA loan (no ``risk_type``) that must not reach the
      derivative netting-set rows at all.
    """
    return pl.LazyFrame(
        {
            "exposure_reference": [
                "CCR_QCCP_NULL_FLAG",
                "CCR_CCP_DEMOTED",
                "CCR_BANK",
                "SA_INST_LOAN",
            ],
            "approach_applied": ["standardised"] * 4,
            "exposure_class": ["institution"] * 4,
            "drawn_amount": [1000.0, 400.0, 600.0, 5000.0],
            "undrawn_amount": [0.0, 0.0, 0.0, 0.0],
            "ead_final": [1000.0, 400.0, 600.0, 5000.0],
            "rwa_final": [20.0, 80.0, 120.0, 1000.0],
            "risk_weight": [0.02, 0.20, 0.20, 0.20],
            "risk_type": ["CCR_DERIVATIVE", "CCR_DERIVATIVE", "CCR_DERIVATIVE", None],
            "cp_entity_type": ["ccp", "ccp", "institution", "institution"],
            "cp_is_qccp": [None, False, None, None],
            "counterparty_reference": ["CCP_1", "CCP_2", "BANK_1", "BANK_2"],
            "scra_provision_amount": [0.0] * 4,
            "gcra_provision_amount": [0.0] * 4,
        }
    )


class TestC0700QCCPDerivativeRows:
    """C 07.00 rows 0110 / 0120 — derivative netting sets and the QCCP "of which".

    COREP Annex II: row 0110 "Derivatives & Long Settlement Transactions netting
    sets" is the ADDITIVE PARENT of row 0120 "of which: centrally cleared through
    a QCCP".

    Why: the project's canonical QCCP discriminator is
    ``(cp_entity_type == "ccp") & cp_is_qccp.fill_null(True)`` — an ABSENT flag on
    a ``ccp`` entity is treated as QUALIFYING, and only an explicit ``False``
    demotes it to the institution ladder:

    - ``engine/sa/risk_weights.py`` (QCCP trade-exposure weight)
    - ``engine/aggregator/aggregator.py`` (QCCP roll-up)
    - ``reporting/pillar3/templates.py`` (Pillar 3 QCCP split)
    - ``data/schemas.py`` ``cp_is_qccp``: "only an explicit ``False`` demotes a
      ``ccp`` entity_type"

    A CCP netting set with a null flag is therefore risk-weighted at 2% and must
    also be reported in row 0120 — otherwise the "of which" cell understates and
    contradicts the 2% band on its own sheet.

    References:
        CRR Art. 306(1)(a): 2% trade-exposure weight for QCCP-cleared trades
        CRR Art. 272(88): qualifying CCP definition
        COREP Annex II C 07.00 rows 0110 / 0120
    """

    def test_row_0120_counts_ccp_netting_set_with_null_qccp_flag(self) -> None:
        """A ``ccp`` netting set with a NULL ``cp_is_qccp`` lands in both 0110 and 0120."""
        # Arrange
        gen = LedgerShimCorepGenerator()
        lf = _ccr_derivative_results()

        # Act
        bundle = gen.generate_from_lazyframe(lf, framework="CRR")
        inst = bundle.c07_00["institution"]
        row_0110 = inst.filter(pl.col("row_ref") == "0110")
        row_0120 = inst.filter(pl.col("row_ref") == "0120")

        # Assert: parent row 0110 holds every derivative netting set (and only those)
        assert len(row_0110) == 1
        assert row_0110["0200"][0] == pytest.approx(2000.0)  # 1000 + 400 + 600
        assert row_0110["0220"][0] == pytest.approx(220.0)  # 20 + 80 + 120

        # Assert: row 0120 holds the null-flag CCP netting set — an absent flag qualifies
        assert len(row_0120) == 1
        assert row_0120["0200"][0] == pytest.approx(1000.0)
        assert row_0120["0220"][0] == pytest.approx(20.0)

    def test_row_0120_excludes_explicitly_non_qualifying_ccp(self) -> None:
        """An explicit ``cp_is_qccp = False`` on a ``ccp`` stays out of 0120, but is in 0110."""
        # Arrange — a single demoted CCP netting set, nothing else
        gen = LedgerShimCorepGenerator()
        lf = pl.LazyFrame(
            {
                "exposure_reference": ["CCR_CCP_DEMOTED"],
                "approach_applied": ["standardised"],
                "exposure_class": ["institution"],
                "drawn_amount": [400.0],
                "undrawn_amount": [0.0],
                "ead_final": [400.0],
                "rwa_final": [80.0],
                "risk_weight": [0.20],
                "risk_type": ["CCR_DERIVATIVE"],
                "cp_entity_type": ["ccp"],
                "cp_is_qccp": [False],
                "counterparty_reference": ["CCP_2"],
                "scra_provision_amount": [0.0],
                "gcra_provision_amount": [0.0],
            }
        )

        # Act
        bundle = gen.generate_from_lazyframe(lf, framework="CRR")
        inst = bundle.c07_00["institution"]
        row_0110 = inst.filter(pl.col("row_ref") == "0110")
        row_0120 = inst.filter(pl.col("row_ref") == "0120")

        # Assert: the parent still reports it
        assert row_0110["0200"][0] == pytest.approx(400.0)
        assert row_0110["0220"][0] == pytest.approx(80.0)

        # Assert: the QCCP "of which" is empty — only an explicit False demotes
        assert row_0120["0200"][0] is None
        assert row_0120["0220"][0] is None


#: One counterparty-credit-risk leg per ORIGIN-approach label a CCR row can carry,
#: with whether the C 07.00 population admits it (P1.341, ``docs/plans/
#: c07-ccr-derivatives.md`` D7). C 07.00 holds "each SA exposure" (PS1/26 Annex II
#: para 46, CCR by para 49); an IRB-treated CCR row is an IRB exposure, which the IRB
#: templates cover (para 72), so it is excluded under EVERY IRB origin label, not
#: only the one the census corpus happens to reach. Reachable shapes:
#: ``foundation_irb`` is ``golden_ccr_irb1``'s ``ccr__NS_IRB_001`` derivative,
#: ``advanced_irb`` is ``tests/properties/corpus.py::BRANCH_LIMBS``' repo;
#: ``slotting`` is the third member of ``c07_inflows.IRB_ORIGINS`` and is pinned so that set
#: cannot be narrowed silently. ``standardised_ccr`` is the output floor's relabel of
#: an SA CCR row (``engine/stages/calc.py``), ``standardised`` the same row under CRR,
#: and a null label is a row no approach was stamped on — all three SA, all admitted.
_CCR_ORIGIN_CASES: tuple[tuple[str, str, str | None, bool], ...] = (
    ("CCR_FIRB_DERIVATIVE", "CCR_DERIVATIVE", "foundation_irb", False),
    ("CCR_AIRB_SFT", "CCR_SFT", "advanced_irb", False),
    ("CCR_SLOTTING_DERIVATIVE", "CCR_DERIVATIVE", "slotting", False),
    ("CCR_NULL_ORIGIN_DERIVATIVE", "CCR_DERIVATIVE", None, True),
    ("CCR_FLOOR_RELABELLED_SFT", "CCR_SFT", "standardised_ccr", True),
    ("CCR_SA_DERIVATIVE", "CCR_DERIVATIVE", "standardised", True),
)


def _ccr_origin_ledger() -> pl.LazyFrame:
    """Every ``_CCR_ORIGIN_CASES`` leg plus two credit-risk controls, in the sealed shape.

    The controls pin the approach population the CCR limb is ORed onto: an SA loan
    (admitted by approach) and an F-IRB loan (excluded by approach). Every leg here
    is UNGUARANTEED, so its post-substitution approach equals its origin and the two
    bases agree on it. A CCR row CAN be substituted — ``engine/crm/guarantees.py``
    allocates a counterparty-level guarantee pro rata over every exposure of the
    counterparty, the synthetic ``ccr__`` row included — and that shape, whose
    covered part the post basis DOES admit, is pinned by
    ``TestC0700AdmitsTheSaGuaranteedPartOfAnIrbCcrRow``.
    """
    refs = [case[0] for case in _CCR_ORIGIN_CASES] + ["SA_LOAN", "FIRB_LOAN"]
    origins = [case[2] for case in _CCR_ORIGIN_CASES] + ["standardised", "foundation_irb"]
    return pl.LazyFrame(
        {
            "exposure_reference": refs,
            "risk_type": [case[1] for case in _CCR_ORIGIN_CASES] + [None, None],
            "reporting_approach_origin": origins,
            "reporting_approach": origins,
            "ead_final": [1_000.0] * len(refs),
        },
        schema_overrides={"reporting_approach_origin": pl.String, "reporting_approach": pl.String},
    )


class TestC0700CcrPopulationExcludesIrbTreatedRows:
    """The CCR limb of ``c07_population`` admits SA CCR rows and no IRB-treated one.

    Both bases are pinned: ``both_bases=False`` is the ORIGIN-approach population
    alone, ``both_bases=True`` the origin/post union that C 07.00 and C 09.01 both read
    (``c07.py`` and ``c09.py`` each call it with ``both_bases=True``; no production
    caller reads the origin basis alone). A mutant that excluded only the
    A-IRB origin (the one ``branch_limbs`` reaches) left every census and corpus guard
    green while an F-IRB derivative returned to the C 07.00 corporate sheet; the
    per-label cases below are what make that mutant fail.

    References:
        PS1/26 Annex II paras 46, 49, 72; docs/plans/c07-ccr-derivatives.md D7
    """

    @pytest.mark.parametrize("both_bases", [False, True], ids=["origin_basis", "both_bases"])
    @pytest.mark.parametrize(
        ("reference", "risk_type", "origin", "admitted"),
        _CCR_ORIGIN_CASES,
        ids=[case[0] for case in _CCR_ORIGIN_CASES],
    )
    def test_ccr_row_is_admitted_only_when_its_origin_is_not_irb(
        self,
        reference: str,
        risk_type: str,
        origin: str | None,
        admitted: bool,
        both_bases: bool,
    ) -> None:
        """A CCR row is in the C 07.00 population exactly when its origin approach is not IRB."""
        # Arrange
        lf = _ccr_origin_ledger()
        cols = set(lf.collect_schema().names())

        # Act
        population = c07_population(lf, cols, both_bases=both_bases).collect()
        refs = set(population["exposure_reference"].to_list())

        # Assert
        assert {"SA_LOAN"} <= refs, "the SA control loan left the population"
        assert "FIRB_LOAN" not in refs, "the F-IRB control loan entered the population"
        assert (reference in refs) is admitted, (
            f"{risk_type} row with origin {origin!r}: expected "
            f"{'admitted' if admitted else 'excluded'}, population is {sorted(refs)}"
        )

    def test_firb_derivative_is_not_published_on_the_c07_corporate_sheet(self) -> None:
        """An F-IRB derivative netting set contributes nothing to C 07.00 row 0110.

        The ``golden_ccr_irb1`` shape: a CCR derivative on ``foundation_irb`` beside an
        SA bank's derivative. Before P1.341 the F-IRB netting set's exposure value was
        published on the C 07.00 corporate sheet as well as on C 08.01.
        """
        # Arrange
        gen = LedgerShimCorepGenerator()
        lf = pl.LazyFrame(
            {
                "exposure_reference": ["CCR_SA_BANK", "CCR_FIRB_CORP"],
                "approach_applied": ["standardised", "foundation_irb"],
                "exposure_class": ["institution", "corporate"],
                "drawn_amount": [600.0, 3_000_000.0],
                "undrawn_amount": [0.0, 0.0],
                "ead_final": [600.0, 3_000_000.0],
                "rwa_final": [120.0, 2_400_000.0],
                "risk_weight": [0.20, 0.80],
                "risk_type": ["CCR_DERIVATIVE", "CCR_DERIVATIVE"],
                "cp_entity_type": ["institution", "corporate"],
                "counterparty_reference": ["BANK_1", "CORP_1"],
                "scra_provision_amount": [0.0, 0.0],
                "gcra_provision_amount": [0.0, 0.0],
            }
        )

        # Act
        bundle = gen.generate_from_lazyframe(lf, framework="CRR")
        sheets = c07_class_sheets(bundle.c07_00 or {})
        row_0110 = {
            key: sheet.filter(pl.col("row_ref") == "0110")["0200"][0]
            for key, sheet in sheets.items()
        }

        # Assert
        assert row_0110.get("institution") == pytest.approx(600.0)
        assert not row_0110.get("corporate"), (
            f"the F-IRB derivative is on the C 07.00 corporate sheet: {row_0110}"
        )


#: The two halves of an A-IRB repo whose obligor carries a counterparty-level
#: guarantee from an SA sovereign, as ``PipelineOrchestrator`` emits them: the covered
#: part substituted onto the guarantor (origin ``advanced_irb``, post
#: ``standardised``) and the uncovered remainder, still A-IRB on both bases. Measured
#: on ``tests/properties/corpus.py::BRANCH_LIMBS`` with a 3,000,000 guarantee on
#: ``CP003`` (each half EAD 2,500,000, both regimes) and pinned end to end by
#: ``tests/properties/test_branch_census_limbs.py::
#: test_the_sa_guaranteed_part_of_the_a_irb_repo_is_on_the_guarantors_c07_sheet``.
_GUARANTEED_CCR_COVERED = "ccr__NS003__G_GCP003"
_GUARANTEED_CCR_REMAINDER = "ccr__NS003__REM"


def _guaranteed_irb_ccr_ledger() -> pl.LazyFrame:
    """The guaranteed A-IRB repo's two halves plus an SA control loan, in the sealed shape."""
    return pl.LazyFrame(
        {
            "exposure_reference": [_GUARANTEED_CCR_COVERED, _GUARANTEED_CCR_REMAINDER, "SA_LOAN"],
            "risk_type": ["CCR_SFT", "CCR_SFT", None],
            "reporting_approach_origin": ["advanced_irb", "advanced_irb", "standardised"],
            "reporting_approach": ["standardised", "advanced_irb", "standardised"],
            "ead_final": [2_500_000.0, 2_500_000.0, 1_000.0],
        }
    )


class TestC0700AdmitsTheSaGuaranteedPartOfAnIrbCcrRow:
    """An IRB-origin CCR row's SA-guaranteed covered part is on the POST basis only.

    The CCR limb excludes an IRB-treated CCR row by its ORIGIN approach; it does not
    exclude the row from C 07.00 altogether. Under Art. 235 the covered part of an
    exposure guaranteed by an SA protection provider is treated under SA, so its
    exposure value and RWEA belong on the guarantor's C 07.00 sheet, which is where
    the post basis places it — by approach, exactly as it places an IRB loan's
    covered part. A "drop IRB-origin CCR rows everywhere" variant (measured: 2,500,000
    of SA exposure value lost from the guarantor's sheet) passed every other guard,
    and so did a variant keying the exclusion on the POST approach (which readmits
    the covered part on the obligor's ORIGIN basis); these two tests fail each.

    References:
        CRR / PS1/26 Art. 235; PS1/26 Annex II paras 46, 49, 72;
        docs/plans/c07-ccr-derivatives.md D7
    """

    def test_the_covered_part_is_not_in_the_origin_basis(self) -> None:
        """Neither half of the IRB-origin repo is in the origin-approach population."""
        # Arrange
        lf = _guaranteed_irb_ccr_ledger()
        cols = set(lf.collect_schema().names())

        # Act
        population = c07_population(lf, cols, both_bases=False).collect()
        refs = set(population["exposure_reference"].to_list())

        # Assert
        assert "SA_LOAN" in refs, "the SA control loan left the population"
        assert _GUARANTEED_CCR_COVERED not in refs, (
            f"the SA-guaranteed part of an A-IRB repo is on the origin basis: {sorted(refs)}"
        )
        assert _GUARANTEED_CCR_REMAINDER not in refs, (
            f"the A-IRB repo's uncovered remainder is on the origin basis: {sorted(refs)}"
        )

    def test_the_covered_part_is_admitted_on_the_post_basis_only(self) -> None:
        """The covered part is in the union with ``c07_pop_origin`` False, ``c07_pop_post`` True."""
        # Arrange
        lf = _guaranteed_irb_ccr_ledger()
        cols = set(lf.collect_schema().names())

        # Act
        population = c07_population(lf, cols, both_bases=True).collect()
        flags = {
            row["exposure_reference"]: (row["c07_pop_origin"], row["c07_pop_post"])
            for row in population.iter_rows(named=True)
        }

        # Assert
        assert flags.get("SA_LOAN") == (True, True), f"the SA control loan moved: {flags}"
        assert flags.get(_GUARANTEED_CCR_COVERED) == (False, True), (
            "the SA-guaranteed part of an A-IRB repo must sit on the post basis only "
            f"(origin False, post True); population flags are {flags}"
        )
        assert _GUARANTEED_CCR_REMAINDER not in flags, (
            f"the A-IRB repo's uncovered remainder entered C 07.00: {flags}"
        )
