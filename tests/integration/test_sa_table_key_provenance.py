"""
P5.42 — the SA ladder names the table key that priced each row, at the site that read it.

The input-domain census (``scripts/check_table_key_census.py``) can only see a
dead table key if the engine says, row by row, WHICH key of WHICH table the
risk-weight ladder actually priced the row on. These tests pin that provenance
column, ``sa_rw_table_key``, end to end through ``PipelineOrchestrator`` and the
SA branch — never on hand-built result frames, where the reason would be typed
in by the test and could not fail (the adversarial review of the P5.42 audit).

What each test discriminates, and why it is the one that matters
----------------------------------------------------------------
- **The read column, not the declared key.** CRR Art. 121(1) Table 5 is declared
  ``key="cqs"`` in the pack and read on ``cp_sovereign_cqs``. ``LN-RATED`` (own
  CQS 2, sovereign CQS 6) must land on the Art. 120(1) Table 3 site at CQS 2 and
  NOT on Table 5 — a census keyed on the declared key counts it as Table 5 CQS 2,
  the exact P1.316 escape (`.claude/LESSONS.md` B3).
- **Precedence.** ``LN-SHORT`` (sovereign CQS 6, 73 days original) is claimed by
  the Art. 121(3) flat 20% before Table 5 is read, and the trade-finance legs
  inside Art. 121(4) are held on the 100% residual: neither may count for
  Table 5. ``LN-TRADE5Y`` has 4.9 years to run, is outside Art. 121(4), and DOES
  reach Table 5 at CQS 1 (``tests/fixtures/p1_316/p1_316.py``).
- **The residual is not a key.** ``LN-SOVNULL`` takes the Art. 121(2) 100%, the
  same weight as Table 5 at CQS 3/4/5; it must read DEFAULT, never a CQS. A null
  SCRA grade takes Grade C's 150% and must read DEFAULT, never C.
- **One table, two sites.** ``cgcb_risk_weights`` is read on a rated sovereign's
  own ``cqs`` and on an unrated corporate's ``cp_sovereign_cqs`` (CRR
  Art. 122(2)). A rated CQS 6 sovereign must not mark the Art. 122(2) site.
- **The exact key, not the collapsed weight.** The Basel 3.1 Table 5A branch
  prices ``A`` and ``A_ENHANCED`` with one value; an ``A_ENHANCED`` row must
  still read ``A_ENHANCED``.
- **Reached means the output depends on it.** Art. 127 replaces a defaulted
  row's weight without reading the base, so a defaulted, unsecured, unrated PSE
  or RGLA must NOT realise its sovereign-derived residual — the very rows that
  had the census bank both residuals as covered while a wrong value there moved
  nothing (the review of P5.42's first attempt). Its non-defaulted twin still
  does, so the test cannot pass by the site going dark.
- **Precedence inside a limb.** The Art. 115(2)/(4) RGLA-as-sovereign limb is
  0% by Art. 114(4) on a sterling-funded GB row BEFORE it reads
  ``cgcb_risk_weights`` on ``cp_sovereign_cqs``; such a row must not count for
  Table 1, and a non-sterling one must.

Both regimes, each able to fail on its own: the CRR class reads the
sovereign-derived ladder, the Basel 3.1 class the SCRA grades — disjoint sites.

References:
- CRR Art. 120(1), 121(1)-(4), 122(2), 114(2); PS1/26 Art. 121(2)/(3)/(5)
- IMPLEMENTATION_PLAN.md P5.42; P1.316 (the escape the census targets)
- src/rwa_calc/domain/table_keys.py — the sites and ids
- src/rwa_calc/engine/sa/table_key_provenance.py — the traced ladder
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import polars as pl
import pytest
from scripts.check_table_key_census import reached_counts

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import CQS
from rwa_calc.domain.table_keys import (
    B31_ART_115_1A_RGLA_UNRATED,
    B31_ART_115_2_RGLA_SOVEREIGN,
    B31_ART_116_1_PSE_UNRATED,
    B31_ART_120_1_INSTITUTION,
    B31_ART_121_2_INSTITUTION_SCRA,
    B31_ART_121_3_INSTITUTION_SCRA_SHORT_TERM,
    CRR_ART_114_CGCB,
    CRR_ART_115_1A_RGLA_UNRATED,
    CRR_ART_115_2_RGLA_SOVEREIGN,
    CRR_ART_116_1_PSE_UNRATED,
    CRR_ART_120_1_INSTITUTION,
    CRR_ART_121_1_INSTITUTION_UNRATED,
    CRR_ART_122_2_CORPORATE_UNRATED,
    NOT_TABLE_KEYED,
    SA_RW_TABLE_KEY,
    TableKeySite,
)
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.engine.sa import SACalculator
from rwa_calc.engine.sa.crr_risk_weight_tables import CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS
from tests.fixtures.p1_316.p1_316 import (
    LEGS,
    REPORTING_DATE_GUIDANCE,
    create_p1316_counterparties,
    create_p1316_facilities,
    create_p1316_facility_mappings,
    create_p1316_loans,
    create_p1316_ratings,
)
from tests.fixtures.raw_bundle import make_raw_bundle
from tests.fixtures.single_exposure import calculate_single_sa_exposure

_EAD = Decimal("1000000")
_B31_REPORTING_DATE = date(2027, 6, 30)

_CONFIGS = {
    "crr": CalculationConfig.crr(reporting_date=REPORTING_DATE_GUIDANCE),
    "b31": CalculationConfig.basel_3_1(reporting_date=_B31_REPORTING_DATE),
}

#: An unrated PSE / RGLA whose sovereign carries no CQS: each lands on its
#: sovereign-derived site's residual (Art. 116(1) / Art. 115(1)(a)) — a GB
#: sterling PSE and a French euro RGLA, so no other limb claims either first.
_UNRATED_RESIDUAL_ROWS: dict[str, dict] = {
    "pse": {"exposure_class": "pse", "country_code": "GB", "currency": "GBP"},
    "rgla": {"exposure_class": "rgla", "country_code": "FR", "currency": "EUR"},
}
_UNRATED_RESIDUAL_SITES = [
    pytest.param("crr", "pse", CRR_ART_116_1_PSE_UNRATED, id="crr-pse"),
    pytest.param("crr", "rgla", CRR_ART_115_1A_RGLA_UNRATED, id="crr-rgla"),
    pytest.param("b31", "pse", B31_ART_116_1_PSE_UNRATED, id="b31-pse"),
    pytest.param("b31", "rgla", B31_ART_115_1A_RGLA_UNRATED, id="b31-rgla"),
]
_RGLA_SOVEREIGN_SITES = [
    pytest.param("crr", CRR_ART_115_2_RGLA_SOVEREIGN, id="crr"),
    pytest.param("b31", B31_ART_115_2_RGLA_SOVEREIGN, id="b31"),
]

#: The SCRA grade each long-dated P1.316 leg carries in the Basel 3.1 run. The
#: CRR fixture has no grade (the CRR ladder never reads one), so the Basel 3.1
#: run adds it — one leg per grade, one with none, and the rated control.
_B31_SCRA_GRADES: dict[str, str | None] = {
    "SOV1": "A",
    "SOV4": "B",
    "SOV6": "A_ENHANCED",
    "SOVNULL": None,
    "TRADE5Y": "C",
    "TRADE5Y6": "B",
    "RATED": "A",
}


def _run(config: CalculationConfig, *, scra_grades: dict[str, str | None] | None = None) -> dict:
    """The P1.316 bundle through the full pipeline, keyed by loan reference."""
    counterparties = create_p1316_counterparties()
    if scra_grades is not None:
        counterparties = counterparties.with_columns(
            pl.col("counterparty_reference")
            .replace_strict(
                {LEGS[label].cp_ref: grade for label, grade in scra_grades.items()},
                default=None,
                return_dtype=pl.String,
            )
            .alias("scra_grade")
        )
    bundle = make_raw_bundle(
        counterparties=counterparties,
        facilities=create_p1316_facilities(),
        loans=create_p1316_loans(),
        facility_mappings=create_p1316_facility_mappings(),
        ratings=create_p1316_ratings(),
        # No FX rows: a rate rewrites `currency` and re-arms the Art. 121(6)
        # floor, which is not under test here.
        fx_rates=None,
    )
    df = PipelineOrchestrator().run_with_data(bundle, config).results.collect()
    return {row["exposure_reference"]: row for row in df.to_dicts()}


@pytest.fixture(scope="module")
def crr_rows() -> dict:
    return _run(CalculationConfig.crr(reporting_date=REPORTING_DATE_GUIDANCE))


@pytest.fixture(scope="module")
def b31_rows() -> dict:
    return _run(
        CalculationConfig.basel_3_1(reporting_date=_B31_REPORTING_DATE),
        scra_grades=_B31_SCRA_GRADES,
    )


def _key(rows: dict, label: str) -> str:
    """The provenance id the pipeline wrote on one P1.316 leg."""
    return rows[LEGS[label].loan_ref][SA_RW_TABLE_KEY]


class TestCrrArt121Table5:
    """CRR: Table 5 is reached on ``cp_sovereign_cqs``, after Art. 121(3)/(4) precedence."""

    @pytest.mark.parametrize(
        ("label", "sovereign_cqs"),
        [("SOV1", 1), ("SOV4", 4), ("SOV6", 6), ("TRADE5Y", 1), ("TRADE5Y6", 6)],
    )
    def test_a_long_dated_unrated_institution_reads_table_5_at_its_sovereign_cqs(
        self, crr_rows: dict, label: str, sovereign_cqs: int
    ) -> None:
        """Arrange: an unrated GB institution, 5y, sovereign CQS n. Act: the pipeline.

        Assert: the row names Table 5 at the Art. 121(1) site, key CQS n.
        """
        assert _key(crr_rows, label) == CRR_ART_121_1_INSTITUTION_UNRATED.key_id(sovereign_cqs)

    def test_a_null_sovereign_cqs_reads_the_art_121_2_residual_not_a_cqs(
        self, crr_rows: dict
    ) -> None:
        """Art. 121(2) 100% equals Table 5 at CQS 3/4/5 — the id must not say so."""
        assert _key(crr_rows, "SOVNULL") == CRR_ART_121_1_INSTITUTION_UNRATED.default_id

    @pytest.mark.parametrize("label", ["SHORT", "TRADE1Y", "TRADESEAS"])
    def test_a_row_claimed_before_table_5_is_read_does_not_count_for_it(
        self, crr_rows: dict, label: str
    ) -> None:
        """Art. 121(3) (73 days) and Art. 121(4) (residual <= 1y) price on a flat scalar."""
        assert _key(crr_rows, label) == NOT_TABLE_KEYED

    def test_a_rated_institution_reads_table_3_on_its_own_cqs_not_table_5(
        self, crr_rows: dict
    ) -> None:
        """The declared-key trap: own CQS 2 beside a CQS 6 sovereign is Table 3 CQS 2."""
        assert _key(crr_rows, "RATED") == CRR_ART_120_1_INSTITUTION.key_id(2)

    def test_the_risk_weights_are_the_ones_the_ladder_set_before_instrumentation(
        self, crr_rows: dict
    ) -> None:
        """RWA-neutral: every leg keeps the weight P1.316 hand-calculated."""
        actual = {label: crr_rows[leg.loan_ref]["risk_weight"] for label, leg in LEGS.items()}

        assert actual == pytest.approx({label: leg.expected_rw for label, leg in LEGS.items()})


class TestB31Art121Scra:
    """Basel 3.1: Tables 5 and 5A are reached on ``cp_scra_grade``, exact grade."""

    @pytest.mark.parametrize(
        ("label", "grade"),
        [("SOV1", "A"), ("SOV4", "B"), ("SOV6", "A_ENHANCED"), ("TRADE5Y", "C")],
    )
    def test_a_long_dated_unrated_institution_reads_table_5_at_its_grade(
        self, b31_rows: dict, label: str, grade: str
    ) -> None:
        """Arrange: unrated institution, 5y original, SCRA grade g. Assert: Table 5 key g."""
        assert _key(b31_rows, label) == B31_ART_121_2_INSTITUTION_SCRA.key_id(grade)

    def test_a_null_grade_reads_the_residual_not_grade_c(self, b31_rows: dict) -> None:
        """A null grade takes Grade C's 150%; the id must say DEFAULT, not C."""
        assert _key(b31_rows, "SOVNULL") == B31_ART_121_2_INSTITUTION_SCRA.default_id

    def test_a_rated_institution_reads_the_ecra_table_not_scra(self, b31_rows: dict) -> None:
        """Own CQS 2 is ECRA Table 3, whatever SCRA grade the counterparty also carries."""
        assert _key(b31_rows, "RATED") == B31_ART_120_1_INSTITUTION.key_id(2)

    @pytest.mark.parametrize("grade", ["A", "A_ENHANCED", "B", "C"])
    def test_a_short_dated_unrated_institution_reads_table_5a_at_its_exact_grade(
        self, grade: str
    ) -> None:
        """Table 5A prices A and A_ENHANCED alike; the id still names the exact grade."""
        row = calculate_single_sa_exposure(
            SACalculator(),
            ead=_EAD,
            exposure_class="institution",
            config=CalculationConfig.basel_3_1(reporting_date=_B31_REPORTING_DATE),
            scra_grade=grade,
            country_code="GB",
            currency="GBP",
            local_currency="GBP",
            residual_maturity_years=0.2,
            original_maturity_years=0.2,
        )

        assert row[SA_RW_TABLE_KEY] == B31_ART_121_3_INSTITUTION_SCRA_SHORT_TERM.key_id(grade)


class TestCrrOneTableTwoSites:
    """``cgcb_risk_weights`` is read at two sites on two columns; they stay apart."""

    def test_an_unrated_corporate_reads_the_cgcb_table_on_its_sovereign_cqs(self) -> None:
        """CRR Art. 122(2): max(100%, the sovereign's weight) — CQS 6 binds at 150%."""
        row = calculate_single_sa_exposure(
            SACalculator(),
            ead=_EAD,
            exposure_class="corporate",
            config=CalculationConfig.crr(reporting_date=REPORTING_DATE_GUIDANCE),
            sovereign_cqs=6,
            country_code="GB",
            currency="GBP",
        )

        assert row[SA_RW_TABLE_KEY] == CRR_ART_122_2_CORPORATE_UNRATED.key_id(6)
        assert row["risk_weight"] == pytest.approx(1.50)

    def test_a_rated_sovereign_reads_its_own_cqs_and_not_the_art_122_2_site(self) -> None:
        """A non-domestic CQS 6 sovereign is Art. 114 Table 1 CQS 6, nothing else."""
        row = calculate_single_sa_exposure(
            SACalculator(),
            ead=_EAD,
            exposure_class="central_govt_central_bank",
            config=CalculationConfig.crr(reporting_date=REPORTING_DATE_GUIDANCE),
            cqs=6,
            country_code="US",
            currency="USD",
        )

        assert row[SA_RW_TABLE_KEY] == CRR_ART_114_CGCB.key_id(6)
        assert row[SA_RW_TABLE_KEY] != CRR_ART_122_2_CORPORATE_UNRATED.key_id(6)


def _single(regime: str, **inputs: object) -> dict:
    """One 5-year SA row through the SA branch under ``regime``."""
    return calculate_single_sa_exposure(
        SACalculator(),
        ead=_EAD,
        config=_CONFIGS[regime],
        residual_maturity_years=5.0,
        original_maturity_years=5.0,
        **inputs,
    )


class TestReachedMeansTheOutputDependsOnTheKey:
    """Art. 127 discards the base weight unread, so a defaulted row reaches no key."""

    @pytest.mark.parametrize(("regime", "kind", "site"), _UNRATED_RESIDUAL_SITES)
    def test_a_performing_unrated_pse_or_rgla_realises_its_residual(
        self, regime: str, kind: str, site: TableKeySite
    ) -> None:
        """The control: the same row, not defaulted, does reach the residual at 100%."""
        row = _single(regime, **_UNRATED_RESIDUAL_ROWS[kind])

        assert row[SA_RW_TABLE_KEY] == site.default_id
        assert row["risk_weight"] == pytest.approx(1.00)

    @pytest.mark.parametrize(("regime", "kind", "site"), _UNRATED_RESIDUAL_SITES)
    def test_a_defaulted_unsecured_unrated_pse_or_rgla_does_not_realise_its_residual(
        self, regime: str, kind: str, site: TableKeySite
    ) -> None:
        """Arrange: defaulted, unsecured, unprovisioned. Act: the SA branch, then the census.

        Assert: Art. 127's 150% stands and the row reads ``not_table_keyed``, so the
        census's own counting rule does not credit the site's residual with it.
        """
        # Act
        row = _single(regime, is_defaulted=True, **_UNRATED_RESIDUAL_ROWS[kind])
        counted = reached_counts(pl.DataFrame({SA_RW_TABLE_KEY: [row[SA_RW_TABLE_KEY]]}))

        # Assert
        assert row["risk_weight"] == pytest.approx(1.50)
        assert row[SA_RW_TABLE_KEY] == NOT_TABLE_KEYED
        assert site.default_id not in counted


class TestArt1152RglaAsSovereign:
    """Art. 115(2)/(4) prices on ``cgcb_risk_weights`` read on ``cp_sovereign_cqs``."""

    @pytest.mark.parametrize(("regime", "site"), _RGLA_SOVEREIGN_SITES)
    def test_a_non_sterling_devolved_rgla_reads_table_1_at_its_sovereign_cqs(
        self, regime: str, site: TableKeySite
    ) -> None:
        """Arrange: GB devolved government, USD, UK at CQS 2. Assert: Table 1 CQS 2, 20%."""
        row = _single(
            regime,
            exposure_class="rgla",
            entity_type="rgla_sovereign",
            country_code="GB",
            currency="USD",
            sovereign_cqs=2,
        )

        assert row[SA_RW_TABLE_KEY] == site.key_id(2)
        assert row["risk_weight"] == pytest.approx(
            float(CENTRAL_GOVT_CENTRAL_BANK_RISK_WEIGHTS[CQS.CQS2])
        )

    @pytest.mark.parametrize(("regime", "site"), _RGLA_SOVEREIGN_SITES)
    def test_a_sterling_funded_devolved_rgla_takes_art_114_4_before_the_table(
        self, regime: str, site: TableKeySite
    ) -> None:
        """Sterling-funded GB: the 0% is Art. 114(4)'s, read before Table 1 — no key."""
        row = _single(
            regime,
            exposure_class="rgla",
            entity_type="rgla_sovereign",
            country_code="GB",
            currency="GBP",
            sovereign_cqs=1,
        )

        assert row[SA_RW_TABLE_KEY] == NOT_TABLE_KEYED
        assert row[SA_RW_TABLE_KEY] != site.key_id(1)
        assert row["risk_weight"] == pytest.approx(0.0)

    @pytest.mark.parametrize(("regime", "site"), _RGLA_SOVEREIGN_SITES)
    def test_a_devolved_rgla_with_no_sovereign_cqs_reads_the_devolved_residual(
        self, regime: str, site: TableKeySite
    ) -> None:
        """Non-sterling GB with no UK CQS: the devolved 0% residual is the site's DEFAULT.

        Pins current behaviour, which may understate capital (Art. 114(1) gives an
        unassessed central government 100%). OWNER: P1.497.
        """
        row = _single(
            regime,
            exposure_class="rgla",
            entity_type="rgla_sovereign",
            country_code="GB",
            currency="USD",
        )

        assert row[SA_RW_TABLE_KEY] == site.default_id
        assert row["risk_weight"] == pytest.approx(0.0)
