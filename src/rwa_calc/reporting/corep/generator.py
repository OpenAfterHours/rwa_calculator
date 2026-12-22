"""
COREP template generator for credit risk reporting.

Pipeline position:
    calculation results (ResultsSource) -> COREPGenerator -> COREPTemplateBundle -> Excel

Key responsibilities:
- Generate per-exposure-class COREP template DataFrames with row sections
- Populate COREP columns from pipeline calculation results using 4-digit refs
- Generate C 08.04 / OF 08.04 RWEA flow statements per IRB exposure class
- Generate C 08.05 / OF 08.05 PD backtesting per IRB exposure class
- Generate C 08.06 / OF 08.06 specialised lending slotting per SL type
- Generate C 08.07 / OF 08.07 IRB scope of use (portfolio-level)
- Generate OF 02.01 output floor comparison (Basel 3.1, portfolio-level)
- Generate C 09.01 / OF 09.01 geographical breakdown SA (per country)
- Generate C 09.02 / OF 09.02 geographical breakdown IRB (per country)
- Support both CRR and Basel 3.1 framework variants
- Export to Excel with per-class sheet structure

Why: COREP templates are the regulatory reporting format mandated by
the PRA for quarterly capital adequacy returns. Each template is submitted
once per exposure class with a fixed multi-section row structure. This module
reshapes exposure-level results into that fixed layout.

References:
- Regulation (EU) 2021/451, Annex I/II (CRR templates)
- CRR Art. 111-134 (SA), Art. 142-191 (IRB)
- PRA PS1/26 (Basel 3.1 reporting amendments)
- PRA PS1/26, Annex I/II (Basel 3.1 OF templates)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.reporting.contributions import apply_external_contributions
from rwa_calc.reporting.corep import ccr_layouts
from rwa_calc.reporting.corep.c02 import generate_c02_00
from rwa_calc.reporting.corep.c07 import generate_c07_with_total
from rwa_calc.reporting.corep.c08 import (
    generate_c08_01,
    generate_c08_02,
    generate_c08_03,
    generate_c08_05,
    generate_c08_06,
)
from rwa_calc.reporting.corep.c08_07 import generate_c08_07
from rwa_calc.reporting.corep.c09 import generate_c09_01, generate_c09_02
from rwa_calc.reporting.corep.c34 import (
    generate_c34_01,
    generate_c34_02,
    generate_c34_04,
    generate_c34_08,
)
from rwa_calc.reporting.corep.ccr_inputs import CCRReportingInputs
from rwa_calc.reporting.corep.ccr_returns import CCRReturns, generate_ccr_returns
from rwa_calc.reporting.corep.cva import generate_cva
from rwa_calc.reporting.corep.irb_movements import generate_c08_04
from rwa_calc.reporting.corep.irb_sheets import get_irb_sheet_tabs
from rwa_calc.reporting.corep.of02 import generate_of_02_01
from rwa_calc.reporting.corep.sheet_labels import get_c07_sheet_labels
from rwa_calc.reporting.corep.templates import (
    C07_00_TOTAL_SHEET_KEY,
    IRB_EXPOSURE_CLASS_LABELS,
    OF_02_01_COLUMNS,
    get_c02_00_columns,
    get_c07_columns,
    get_c08_02_columns,
    get_c08_03_columns,
    get_c08_04_columns,
    get_c08_05_columns,
    get_c08_06_columns,
    get_c08_06_sl_types,
    get_c08_07_columns,
    get_c08_columns,
    get_c09_01_columns,
    get_c09_02_columns,
)
from rwa_calc.reporting.evidence import ReportingEvidence
from rwa_calc.reporting.geographic_movements import apply_geographic_movements
from rwa_calc.reporting.kernel import (
    available_columns as _available_columns,
)
from rwa_calc.reporting.kernel import (
    column_name_map,
    ensure_gross_side_carriers,
    materialise_results,
    write_metadata_sheet,
    write_template_sheet,
)
from rwa_calc.reporting.kernel.sa_use_reason import sa_use_reason_conflict_message
from rwa_calc.reporting.metadata import ResultsSource

if TYPE_CHECKING:
    from collections.abc import Mapping

    from xlsxwriter import Workbook

    from rwa_calc.contracts.bundles import OutputFloorSummary
    from rwa_calc.contracts.config import OutputFloorConfig
    from rwa_calc.contracts.results import ExportResult
    from rwa_calc.reporting.corep.irb_movements import IRBMovementBridge
    from rwa_calc.reporting.facts import FilingMetadata

logger = logging.getLogger(__name__)


# =============================================================================
# COREP TEMPLATE BUNDLE
# =============================================================================


@dataclass(frozen=True)
class COREPTemplateBundle:
    """Bundle of generated COREP template DataFrames.

    Each per-class template is a dict keyed by exposure class value, where
    each value is a DataFrame with row sections and 4-digit COREP column refs.

    C 07.00 (SA): One DataFrame per SA exposure class, with 5 row sections.
    C 08.01 (IRB): One DataFrame per IRB sheet, with 3 row sections. The
        sheets are the exposure classes under CRR; under Basel 3.1 they are
        the published OF 08 axis — fifteen class-and-approach sheets and the
        two Total sheets (``corep/irb_sheets.py``, ``corep/c08_sheets.py``).
        A reader that adds the sheets up must add the CLASS sheets
        (``c08_sheets.c08_class_sheets``).
    C 08.02 (IRB by PD grade): One DataFrame per IRB sheet, as C 08.01.
    C 08.03 (IRB PD ranges): One DataFrame per IRB sheet, as C 08.01; 17 fixed
        regulatory PD range buckets, 11 columns. Slotting excluded.
    C 08.04 (IRB RWEA flow): One DataFrame per IRB exposure class, 9 rows
        (opening RWEA, 7 movement drivers, closing RWEA), 1 column (RWEA).
        Closing RWEA populated from pipeline; opening and drivers require
        prior-period data. Slotting excluded.
    C 08.05 (IRB PD backtesting): One DataFrame per IRB sheet, as C 08.01; 17
        fixed PD range buckets, 5 columns. Validates PD model calibration by
        comparing assigned PDs against observed default rates. Slotting excluded.
    C 08.06 (IRB slotting): One DataFrame per SL type, rows by slotting
        category (Strong-Default) × maturity band (< 2.5yr / ≥ 2.5yr).
        10 columns (CRR) / 11 columns (Basel 3.1 adds FCCM deduction).
    C 08.07 / OF 08.07 (IRB scope of use): Single DataFrame showing IRB vs SA
        coverage per exposure class. 5 columns (CRR) / 18 columns (Basel 3.1
        adds RWEA decomposition and materiality). CRR: 17 rows by Art. 147(2)
        exposure class. Basel 3.1: 11 rows by Art. 147B roll-out class.
    OF 02.01 (Output Floor comparison): Single DataFrame, 8 risk-type rows,
        4 columns (modelled RWA, SA RWA, U-TREA, S-TREA). Basel 3.1 only.
    C 02.00 / OF 02.00 (Own Funds Requirements): Single DataFrame aggregating
        RWEA across all risk types. CRR: 1 column. Basel 3.1: 3 columns
        (all approaches, SA-only, output floor). Includes output floor
        indicator rows (0034-0036) under Basel 3.1.
    C 09.01 / OF 09.01 (Geo breakdown SA): One DataFrame per country code,
        rows by SA exposure class. 13 columns (CRR) / 10 columns (Basel 3.1
        removes supporting factors). Includes total-level aggregation.
    C 09.02 / OF 09.02 (Geo breakdown IRB): One DataFrame per country code,
        rows by IRB exposure class. 17 columns (CRR) / 15 columns (Basel 3.1
        adds defaulted EV, removes supporting factors).
    C 34.01 (CCR analysis by approach): Single DataFrame, SA-CCR total EAD
        (col 0010) and RWEA (col 0020). None when the portfolio has no CCR
        (``ccr__``-prefixed) rows.
    C 34.02 (SA-CCR EAD per netting set): dict keyed by ``netting_set_id``,
        each a 1-row DataFrame carrying that netting set's EAD (col 0010).
        Empty dict when the portfolio has no CCR rows.
    C 34.04 (CVA capital): Single DataFrame, total BA-CVA RWEA (col 0010).
        Basel 3.1 only — None under CRR or when ``cva_rwa`` is absent.
    C 34.08 (CCP exposures): Single DataFrame, QCCP trade-leg (2%/4%),
        non-QCCP, and default-fund EAD (col 0010) / RWEA (col 0020). The
        population is restricted to CCP counterparties
        (``cp_entity_type == "ccp"``), split by ``cp_is_qccp.fill_null(True)``
        into the QCCP (row 0010) and non-QCCP (row 0020) rows. None when the
        portfolio has no CCP exposures (no CCP trade legs and no default-fund
        contributions).

    Why: COREP templates are submitted per exposure class to the regulator.
    Each class gets a fixed row structure (totals, exposure types, risk weights,
    CIU approach, memorandum) and fixed column structure (the credit risk
    waterfall from original exposure through CRM to final RWEA).
    """

    c07_00: dict[str, pl.DataFrame]
    c08_01: dict[str, pl.DataFrame]
    c08_02: dict[str, pl.DataFrame]
    c08_03: dict[str, pl.DataFrame] = field(default_factory=dict)
    c08_04: dict[str, pl.DataFrame] = field(default_factory=dict)
    c08_05: dict[str, pl.DataFrame] = field(default_factory=dict)
    c08_06: dict[str, pl.DataFrame] = field(default_factory=dict)
    c08_07: pl.DataFrame | None = None
    of_02_01: pl.DataFrame | None = None
    c_02_00: pl.DataFrame | None = None
    c09_01: dict[str, pl.DataFrame] = field(default_factory=dict)
    c09_02: dict[str, pl.DataFrame] = field(default_factory=dict)
    c34_01: pl.DataFrame | None = None
    c34_02: dict[str, pl.DataFrame] = field(default_factory=dict)
    c34_04: pl.DataFrame | None = None
    c34_08: pl.DataFrame | None = None
    c34_03: dict[str, pl.DataFrame] = field(default_factory=dict)
    c34_10: pl.DataFrame | None = None
    of34_07: dict[str, pl.DataFrame] = field(default_factory=dict)
    missing_reporting_inputs: list[str] = field(default_factory=list)
    of25_notional: pl.DataFrame | None = None
    of25_methods: pl.DataFrame | None = None
    of25_summary: pl.DataFrame | None = None
    of25_full: pl.DataFrame | None = None
    of25_reduced: pl.DataFrame | None = None
    framework: str = "CRR"
    reporting_basis: str | None = None
    institution_type: str | None = None
    errors: list[str] = field(default_factory=list)
    reporting_evidence: ReportingEvidence | None = None
    c08_05_ranges: dict[str, pl.DataFrame] = field(default_factory=dict)
    c08_05_agencies: dict[str, pl.DataFrame] = field(default_factory=dict)
    ccr_reporting_inputs: CCRReportingInputs | None = field(default=None, repr=False)


# =============================================================================
# COREP GENERATOR
# =============================================================================


class COREPGenerator:
    """Generates COREP credit risk templates from RWA calculation results.

    Produces per-exposure-class DataFrames for C 07.00 (SA), C 08.01 (IRB totals),
    C 08.02 (IRB PD grade breakdown), C 08.03 (IRB PD ranges), C 08.04
    (IRB RWEA flow statements), C 08.05 (PD backtesting), C 08.06
    (IRB specialised lending slotting), C 08.07 / OF 08.07 (IRB scope of use),
    C 09.01 / OF 09.01 (Geographical Breakdown SA), and C 09.02 / OF 09.02
    (Geographical Breakdown IRB) with correct 4-digit COREP column references
    and multi-section row structure.

    Usage:
        generator = COREPGenerator()
        bundle = generator.generate(response)
        bundle = generator.generate_from_lazyframe(results_lf, framework="CRR")
    """

    def generate(
        self,
        response: ResultsSource,
        *,
        output_floor_summary: OutputFloorSummary | None = None,
        output_floor_config: OutputFloorConfig | None = None,
        previous_period_results: pl.LazyFrame | None = None,
        ccr_reporting_inputs: CCRReportingInputs | None = None,
        movement_bridge: IRBMovementBridge | None = None,
        reporting_evidence: ReportingEvidence | None = None,
        low_memory: bool = False,
    ) -> COREPTemplateBundle:
        """Generate all COREP templates from a calculation results source.

        Set ``low_memory=True`` for an immutable source that can be re-read per
        template to avoid keeping the entire ledger resident between reads.

        When ``previous_period_results`` (a prior-run results LazyFrame of the
        same sealed shape as the current results) is supplied, the C 08.04
        RWEA flow statement gains an opening balance (row 0010) and a signed
        residual (row 0080); otherwise C 08.04 rows 0010-0080 stay null
        (unchanged behaviour).
        """
        date = getattr(response, "reporting_date", None)
        if (
            ccr_reporting_inputs is not None
            and date is not None
            and date != ccr_reporting_inputs.reference_date
        ):
            raise ValueError(
                "CCR reporting controls have a different reference date from the calculation"
            )
        reporting_evidence = ReportingEvidence.from_source(response, reporting_evidence)
        results_lf = response.scan_results()
        return self.generate_from_lazyframe(
            results_lf,
            framework=response.framework,
            output_floor_summary=output_floor_summary,
            output_floor_config=output_floor_config,
            previous_period_results=previous_period_results,
            ccr_reporting_inputs=ccr_reporting_inputs,
            movement_bridge=movement_bridge,
            reporting_evidence=reporting_evidence,
            low_memory=low_memory,
        )

    def generate_from_lazyframe(
        self,
        results: pl.LazyFrame,
        *,
        framework: str = "CRR",
        output_floor_summary: OutputFloorSummary | None = None,
        output_floor_config: OutputFloorConfig | None = None,
        previous_period_results: pl.LazyFrame | None = None,
        ccr_reporting_inputs: CCRReportingInputs | None = None,
        movement_bridge: IRBMovementBridge | None = None,
        reporting_evidence: ReportingEvidence | None = None,
        low_memory: bool = False,
    ) -> COREPTemplateBundle:
        """Generate all COREP templates from a results LazyFrame.

        ``low_memory=True`` allows repeated reads of an immutable source.

        Primary entry point for direct pipeline integration. Produces
        per-exposure-class DataFrames with correct row sections and
        4-digit COREP column references.

        Args:
            results: Combined results LazyFrame with all approaches
            framework: Regulatory framework ("CRR" or "BASEL_3_1")
            output_floor_summary: Optional floor summary for OF 02.00
                rows 0035 (multiplier) and 0036 (OF-ADJ).
            output_floor_config: Optional floor config for reporting
                basis conditionality (Art. 92 para 2A). When provided,
                gates floor indicator rows and materiality columns on
                entity-type applicability and reporting basis.
            previous_period_results: Optional prior-period results LazyFrame
                (same sealed shape as ``results``) used to populate the
                C 08.04 opening balance (row 0010) and signed residual
                (row 0080). When ``None`` C 08.04 rows 0010-0080 stay null.
        """
        errors: list[str] = []
        # Preserve the controls of this revision even if the caller subsequently
        # edits its Polars frames in place. clone() shares the buffers.
        if ccr_reporting_inputs is not None:
            ccr_reporting_inputs = ccr_reporting_inputs.snapshot()
        if reporting_evidence is not None and reporting_evidence.contributors is not None:
            reporting_evidence = replace(
                reporting_evidence, contributors=reporting_evidence.contributors.clone()
            )
        cols = _available_columns(results)
        # The sealed aggregator exit carries the per-side gross carriers; a
        # direct/synthetic frame gets the same mirror derivation so every
        # on/off-BS gross cell (C 07/C 08) can read them unconditionally.
        results = ensure_gross_side_carriers(results, cols)
        # Read the source once. Every ``generate_*`` below collects its own
        # population, so against a ``scan_parquet`` handle each would otherwise
        # re-read the parquet and re-derive the carriers just added above.
        # An immutable parquet source can instead be scanned per template.
        # This trades extra reads for a shorter lifetime of the wide frame.
        if not low_memory:
            results = materialise_results(results)
        cols = _available_columns(results)
        # ``previous_period_results`` is deliberately left LAZY. Only C 08.04
        # reads it, and on a portfolio with no IRB rows ``generate_c08_04``
        # returns before touching it at all — so projection pushdown into the
        # prior parquet beats a full collect, which would cost ~85 ms and a
        # resident copy for a template that is often never emitted. Measured:
        # lazy 26.8 ms vs materialised 100.1 ms.

        # SA templates (C 07.00)
        # Both CCR populations — FCCM SFTs and SA-CCR derivative netting sets —
        # are SA-risk-weighted but carry the CCR-via-SA ``approach_applied`` tag
        # (``standardised_ccr``) under the output floor, so a plain
        # ``approach_applied == "standardised"`` filter would drop them under
        # Basel 3.1. They are admitted explicitly by ``risk_type`` so their EAD
        # lands in C 07.00 — the total row 0010 plus the Annex II exposure-type
        # breakdown (row 0090 SFT netting sets, row 0110 derivative + long
        # settlement netting sets, and their QCCP "of which" rows 0100/0120;
        # PS1/26 App. 17). See the c07 module docstring /
        # docs/plans/c07-ccr-derivatives.md.
        c07_00 = self._generate_all_c07(results, cols, framework, errors)

        # IRB templates (C 08.01, C 08.02, C 08.03, C 08.06)
        c08_01 = self._generate_all_c08_01(results, cols, framework, errors)
        c08_02 = self._generate_all_c08_02(results, cols, framework, errors)
        c08_03 = self._generate_all_c08_03(results, cols, framework, errors)
        c08_04 = self._generate_all_c08_04(
            results, cols, framework, errors, previous_period_results, movement_bridge
        )
        from rwa_calc.reporting.history import backtesting_tables

        graded, agencies = {}, {}
        if framework != "BASEL_3_1":
            c08_05 = self._generate_all_c08_05(results, cols, framework, errors)
            if c08_05 and "prior_year_obligor_count" not in cols:
                errors.append(
                    "C 08.05: columns 0020 and 0050 are estimated from today's obligors, because "
                    "a run holds no earlier period; replace them with the number of obligors at "
                    "the end of last year and your historical default rate"
                )
        elif reporting_evidence is None:
            c08_05 = {}
            errors.append("OF 08.05: dated opening cohort and firm reporting scope unavailable")
        elif reporting_evidence.annual_backtest_due and reporting_evidence.irb_permission:
            try:
                c08_05, graded, agencies = backtesting_tables(reporting_evidence, findings=errors)
            except (ValueError, pl.exceptions.PolarsError) as exc:
                errors.append(f"OF 08.05: invalid history or model mapping: {exc}")
                c08_05 = {}
            if reporting_evidence.cohorts is None or reporting_evidence.defaults is None:
                errors.append("OF 08.05: opening cohort or default event ledger unavailable")
            if reporting_evidence.ecai_mapping and reporting_evidence.ratings is None:
                errors.append("OF 08.05.1: applicable Article 180(1)(f) ECAI mapping unavailable")
        else:
            c08_05 = {}
        c08_06 = generate_c08_06(results, cols, framework, errors)

        # C 08.07 / OF 08.07 — IRB scope of use
        conflict = sa_use_reason_conflict_message(results, cols)
        if conflict is not None:
            errors.append(conflict)
        if framework == "BASEL_3_1" and reporting_evidence is None:
            errors.append(
                "OF 08.07: not produced, because it is for firms with permission to use the "
                "IRB Approach and the run does not say; state irb_permission in the "
                "reporting evidence"
            )
        c08_07 = (
            generate_c08_07(results, cols, framework, errors)
            if framework != "BASEL_3_1"
            or (reporting_evidence is not None and reporting_evidence.irb_permission)
            else None
        )

        # OF 02.01 — Output floor comparison (Basel 3.1 only)
        of_02_01 = generate_of_02_01(
            results,
            cols,
            framework,
            errors,
            output_floor_config=output_floor_config,
        )

        # C 02.00 / OF 02.00 — Own Funds Requirements
        c_02_00 = generate_c02_00(
            results,
            cols,
            framework,
            errors,
            output_floor_summary=output_floor_summary,
            output_floor_config=output_floor_config,
        )

        # C 09.01 / OF 09.01 — Geographical Breakdown SA
        c09_01 = generate_c09_01(results, cols, framework, errors)

        # C 09.02 / OF 09.02 — Geographical Breakdown IRB
        c09_02 = generate_c09_02(results, cols, framework, errors)

        if framework == "BASEL_3_1" and reporting_evidence is not None:
            try:
                c_02_00, of_02_01 = apply_external_contributions(
                    c_02_00, of_02_01, reporting_evidence, errors
                )
            except (ValueError, pl.exceptions.PolarsError) as exc:
                errors.append(f"OF 02: {exc}")
                c_02_00, of_02_01 = None, None
            try:
                c09_01, c09_02 = apply_geographic_movements(c09_01, c09_02, reporting_evidence)
            except (ValueError, pl.exceptions.PolarsError) as exc:
                errors.append(f"OF 09: invalid geographic movement ledger: {exc}")
                c09_01, c09_02 = {}, {}
            if reporting_evidence.movements is None:
                errors.append("OF 09: applicable quarterly geographic movement ledger unavailable")

        # C 34.01 / 02 / 04 / 08 — Counterparty Credit Risk (CCR)
        missing: list[str] = []
        ccr_returns: CCRReturns
        if framework == "BASEL_3_1":
            ccr_returns = generate_ccr_returns(results, cols, errors, ccr_reporting_inputs, missing)
            if ccr_reporting_inputs is not None:
                ccr_returns["c34_01"] = ccr_reporting_inputs.monthly_size()
                ccr_returns["c34_08"] = ccr_reporting_inputs.margin_composition()
            approaches = ccr_returns.get("c34_02", {})
            has_derivatives = "all" in approaches and "0030" in approaches["all"]["row_ref"]
            if has_derivatives and not (
                ccr_reporting_inputs is not None and ccr_reporting_inputs.monthly is not None
            ):
                missing.append(
                    "C 34.01: three month-end derivative-size and accounting asset controls"
                )
            if ccr_returns.get("c34_02") and not (
                ccr_reporting_inputs is not None and ccr_reporting_inputs.collateral is not None
            ):
                missing.append(
                    "C 34.08: collateral fair values by regulatory category, direction and segregation, or an evidenced nil book"
                )
        else:
            ccr_returns = {
                "c34_01": self._generate_c34_01(results, cols),
                "c34_02": self._generate_c34_02(results, cols),
                "c34_04": self._generate_c34_04(results, cols, framework),
                "c34_08": self._generate_c34_08(results, cols),
            }

        # Extract reporting_basis / institution_type for bundle metadata
        _rb = None
        _it = None
        if output_floor_config is not None:
            _rb = (
                output_floor_config.reporting_basis.value
                if output_floor_config.reporting_basis is not None
                else None
            )
            _it = (
                output_floor_config.institution_type.value
                if output_floor_config.institution_type is not None
                else None
            )

        cva_returns = generate_cva(results, cols, framework, ccr_reporting_inputs)
        if (
            "reporting_cva_coverage_complete" in cols
            and results.select((~pl.col("reporting_cva_coverage_complete")).any()).collect().item()
        ):
            missing.append(
                "OF 02.00/25: unresolved BA-CVA population or valuation inputs; reconcile the run's named CVA errors"
                if framework == "BASEL_3_1"
                else "C 02.00 row 0640: the CRR Art. 384 CVA requirement is not calculated; add your own figure"
            )
        if "of25_summary" in cva_returns and "of25_methods" not in cva_returns:
            missing.append(
                "OF 25.01/02: legacy ledger lacks BA-CVA method and components; rerun the calculation"
            )
        if (
            "cva_sft_covered" in cols
            and "of25_summary" in cva_returns
            and (ccr_reporting_inputs is None or ccr_reporting_inputs.sft_cva is None)
            and results.select(pl.col("cva_sft_covered").any()).collect().item()
        ):
            missing.append(
                "OF 25.01: covered SFTs require a separate SFT-only CVA risk and capital reconciliation"
            )
        return COREPTemplateBundle(
            c07_00=c07_00,
            c08_01=c08_01,
            c08_02=c08_02,
            c08_03=c08_03,
            c08_04=c08_04,
            c08_05=c08_05,
            reporting_evidence=reporting_evidence,
            ccr_reporting_inputs=ccr_reporting_inputs,
            c08_05_ranges=graded,
            c08_05_agencies=agencies,
            c08_06=c08_06,
            c08_07=c08_07,
            of_02_01=of_02_01,
            c_02_00=c_02_00,
            c09_01=c09_01,
            c09_02=c09_02,
            of25_summary=cva_returns.get("of25_summary"),
            of25_methods=cva_returns.get("of25_methods"),
            of25_full=cva_returns.get("of25_full"),
            of25_reduced=cva_returns.get("of25_reduced"),
            of25_notional=cva_returns.get("of25_notional"),
            **ccr_returns,
            missing_reporting_inputs=missing,
            framework=framework,
            reporting_basis=_rb,
            institution_type=_it,
            errors=errors,
        )

    def export_to_excel(
        self,
        bundle: COREPTemplateBundle,
        output_path: Path,
        *,
        metadata: FilingMetadata | None = None,
    ) -> ExportResult:
        """Write COREP templates to a multi-sheet Excel workbook.

        Creates one sheet per exposure class per template type:
        - "C 07.00 - Corporate", "C 07.00 - Institution", etc.
        - "C 08.01 - Corporate", etc.
        - "C 08.02 - Corporate", etc.

        When *metadata* is supplied, an additional "metadata" sheet carries
        the run's filing context (reporting date, framework, entity
        identifier, run id, generator version) — see
        ``reporting/facts.py::FilingMetadata``.
        """
        from rwa_calc.contracts.results import ExportResult

        try:
            import xlsxwriter  # noqa: F401
        except ModuleNotFoundError:
            msg = "COREP Excel export requires 'xlsxwriter'. Install with: uv add xlsxwriter"
            raise ModuleNotFoundError(msg) from None

        output_path.parent.mkdir(parents=True, exist_ok=True)
        total_rows = 0

        import xlsxwriter as xw

        workbook = xw.Workbook(str(output_path))
        try:
            total_rows += self._export_all_template_sheets(workbook, bundle)
            if metadata is not None:
                write_metadata_sheet(workbook, metadata.as_sheet_fields())
        finally:
            workbook.close()

        logger.info("COREP templates written to %s (%d rows)", output_path, total_rows)

        return ExportResult(
            format="corep_excel",
            files=[output_path],
            row_count=total_rows,
        )

    def _export_all_template_sheets(self, workbook: Workbook, bundle: COREPTemplateBundle) -> int:
        """Dispatch all per-template writers for ``bundle`` to ``workbook``.

        Returns the total row count written. Encapsulates the 8 per-class
        templates + 4 single-sheet templates + 2 geographical templates so
        the public ``export_to_excel`` stays focused on workbook lifecycle.
        """
        framework = bundle.framework
        is_b31 = framework == "BASEL_3_1"
        # Readable tab names. The C 07.00 axis is the Art. 112(1) class and its
        # labels are regime-dependent (PS1/26 renames four of them), so they are
        # resolved per framework. The C 08.01 / 02 / 03 / 05 axis is too: the
        # Art. 147(2) class under CRR, the published class-and-approach sheets
        # under Basel 3.1, whose own labels differ only past the 31 characters a
        # tab name keeps — hence the short names. C 08.04 keeps the raw class.
        irb_tabs = get_irb_sheet_tabs(framework)
        total = 0
        total += self._write_template_sheets(
            workbook,
            bundle.c07_00,
            "C 07.00",
            get_c07_sheet_labels(framework),
            column_name_map(get_c07_columns(framework)),
        )
        total += self._write_template_sheets(
            workbook,
            bundle.c08_01,
            "C 08.01",
            irb_tabs,
            column_name_map(get_c08_columns(framework)),
        )
        total += self._write_template_sheets(
            workbook,
            bundle.c08_02,
            "C 08.02",
            irb_tabs,
            column_name_map(get_c08_02_columns(framework)),
        )
        total += self._write_template_sheets(
            workbook,
            bundle.c08_03,
            "C 08.03",
            irb_tabs,
            column_name_map(get_c08_03_columns(framework)),
        )
        total += self._write_template_sheets(
            workbook,
            bundle.c08_04,
            "OF 08.04" if is_b31 else "C 08.04",
            IRB_EXPOSURE_CLASS_LABELS,
            column_name_map(get_c08_04_columns(framework)),
        )
        total += self._write_template_sheets(
            workbook,
            bundle.c08_05,
            "OF 08.05" if is_b31 else "C 08.05",
            irb_tabs,
            column_name_map(get_c08_05_columns(framework)),
        )
        for frames, label, headers in (
            (
                bundle.c08_05_ranges,
                "OF08.05.1 PD",
                {"0005": "Internal PD range", **column_name_map(get_c08_05_columns(framework))},
            ),
            (
                bundle.c08_05_agencies,
                "OF08.05.1 ECAI",
                {"0005": "Internal PD range", "0006": "External rating equivalent"},
            ),
        ):
            names = {
                key: f"{index} {key.rpartition('|')[2][:9]}"
                for index, key in enumerate(sorted(frames), 1)
            }
            total += self._write_template_sheets(workbook, frames, label, names, headers)
        total += self._write_template_sheets(
            workbook,
            bundle.c08_06,
            "C 08.06",
            get_c08_06_sl_types(framework),
            column_name_map(get_c08_06_columns(framework)),
        )

        if bundle.c08_07 is not None:
            total += self._write_single_template_sheet(
                workbook,
                bundle.c08_07,
                "OF 08.07" if is_b31 else "C 08.07",
                column_name_map(get_c08_07_columns(framework)),
            )
        if bundle.of_02_01 is not None:
            total += self._write_single_template_sheet(
                workbook, bundle.of_02_01, "OF 02.01", column_name_map(OF_02_01_COLUMNS)
            )
        if bundle.c_02_00 is not None:
            total += self._write_single_template_sheet(
                workbook,
                bundle.c_02_00,
                "OF 02.00" if is_b31 else "C 02.00",
                column_name_map(get_c02_00_columns(framework)),
            )
        if bundle.c09_01:
            total += self._write_geo_template_sheets(
                workbook,
                bundle.c09_01,
                "OF 09.01" if is_b31 else "C 09.01",
                column_name_map(get_c09_01_columns(framework)),
            )
        if bundle.c09_02:
            total += self._write_geo_template_sheets(
                workbook,
                bundle.c09_02,
                "OF 09.02" if is_b31 else "C 09.02",
                column_name_map(get_c09_02_columns(framework)),
            )
        if is_b31:
            for frames, label, headers in (
                ({"": bundle.c34_01}, "C 34.01", ccr_layouts.C34_01_COLUMNS),
                (bundle.c34_02, "C 34.02", ccr_layouts.C34_02_COLUMNS),
                (bundle.c34_03, "C 34.03", ccr_layouts.C34_03_COLUMNS),
                ({"": bundle.c34_08}, "C 34.08", ccr_layouts.C34_08_COLUMNS),
                ({"": bundle.c34_10}, "C 34.10", ccr_layouts.C34_10_COLUMNS),
                (bundle.of34_07, "OF 34.07", ccr_layouts.OF34_07_COLUMNS),
                ({"notional": bundle.of25_notional}, "OF 25.01", {"0010": "Amount"}),
                ({"methods": bundle.of25_methods}, "OF 25.01", ccr_layouts.OF25_METHODS_COLUMNS),
                ({"summary": bundle.of25_summary}, "OF 25.01", ccr_layouts.OF25_SUMMARY_COLUMNS),
                (
                    {"full": bundle.of25_full, "reduced": bundle.of25_reduced},
                    "OF 25.02",
                    ccr_layouts.OF25_BA_COLUMNS,
                ),
            ):
                for key, frame in frames.items():
                    if frame is not None:
                        name = f"{label} {key}".strip()
                        if label == "OF 34.07":
                            name = f"{label} {irb_tabs.get(key, key)}"
                        total += write_template_sheet(workbook, frame, name, headers)
            if bundle.missing_reporting_inputs:
                worksheet = workbook.add_worksheet("Reporting input gaps")
                worksheet.set_column(0, 0, 110)
                for i, message in enumerate(bundle.missing_reporting_inputs):
                    worksheet.write(i, 0, message)
        return total

    @staticmethod
    def _write_template_sheets(
        workbook: Workbook,
        templates: dict[str, pl.DataFrame],
        prefix: str,
        labels: Mapping[str, str],
        name_by_ref: Mapping[str, str],
    ) -> int:
        """Write per-sheet DataFrames as Excel sheets. Returns total rows written.

        Each sheet carries a readable column-name banner above the COREP ref
        codes (see ``kernel.write_template_sheet``).

        ``labels`` names each sheet key for the tab; an unlabelled key falls
        back to the key itself, so a class this map has not caught up with is
        still exported rather than dropped or mislabelled.
        """
        total = 0
        for ec, df in sorted(templates.items()):
            if len(df) > 0:
                display = labels.get(ec, ec)
                total += write_template_sheet(workbook, df, f"{prefix} - {display}", name_by_ref)
        return total

    @staticmethod
    def _write_single_template_sheet(
        workbook: Workbook,
        df: pl.DataFrame,
        sheet_name: str,
        name_by_ref: Mapping[str, str],
    ) -> int:
        """Write a single DataFrame as an Excel sheet. Returns rows written."""
        if len(df) == 0:
            return 0
        return write_template_sheet(workbook, df, sheet_name, name_by_ref)

    @staticmethod
    def _write_geo_template_sheets(
        workbook: Workbook,
        templates: dict[str, pl.DataFrame],
        prefix: str,
        name_by_ref: Mapping[str, str],
    ) -> int:
        """Write per-country geographical templates as Excel sheets.

        Used by both C 09.01 (SA) and C 09.02 (IRB) — they share the same
        ``{prefix} - {country}`` sheet-naming convention.
        Returns total rows written.
        """
        total = 0
        for country, df in sorted(templates.items()):
            if len(df) > 0:
                total += write_template_sheet(workbook, df, f"{prefix} - {country}", name_by_ref)
        return total

    # =========================================================================
    # C 34.01 / 02 / 04 / 08 — Counterparty Credit Risk (CCR)
    # =========================================================================
    # C 34.01 / 04 / 08 are declarative (Phase 7 S8; R27a) — the cell semantics
    # live in ``corep/c34.py`` and run through the one ``cellspec.execute``
    # executor — C 34.01/04/08 since R27a, C 34.02 (per netting set) since
    # R27b. These dispatch-router methods keep their signatures (the R5 unit
    # suite calls ``_generate_c34_08`` directly).

    def _generate_c34_01(
        self,
        results: pl.LazyFrame,
        cols: set[str],
    ) -> pl.DataFrame | None:
        """Generate C 34.01 — SA-CCR analysis by approach (EAD + RWEA total).

        Dispatch-router entry (R27a): declarative in
        ``corep/c34.py::generate_c34_01``.
        """
        return generate_c34_01(results, cols)

    def _generate_c34_02(
        self,
        results: pl.LazyFrame,
        cols: set[str],
    ) -> dict[str, pl.DataFrame]:
        """Generate C 34.02 — SA-CCR EAD per netting set.

        Dispatch-router entry (R27b): declarative in
        ``corep/c34.py::generate_c34_02`` — one sheet per netting set, keyed by
        the ``netting_set_id`` stripped from the ``ccr__`` reference prefix, each
        summing that netting set's ``ead_final`` (col 0010). Empty dict when the
        portfolio has no SA-CCR rows.
        """
        return generate_c34_02(results, cols)

    def _generate_c34_04(
        self,
        results: pl.LazyFrame,
        cols: set[str],
        framework: str,
    ) -> pl.DataFrame | None:
        """C 34.04 is the Original Exposure Method. The supported methods have no OEM business.

        Dispatch-router entry (R27a): declarative in
        ``corep/c34.py::generate_c34_04``.
        """
        return generate_c34_04(results, cols, framework)

    def _generate_c34_08(
        self,
        results: pl.LazyFrame,
        cols: set[str],
    ) -> pl.DataFrame | None:
        """Generate C 34.08 — CCP exposures (QCCP trade, non-QCCP, default fund).

        Dispatch-router entry (R27a): declarative in
        ``corep/c34.py::generate_c34_08`` (the R5 CCP restriction + emission gate
        preserved exactly).
        """
        return generate_c34_08(results, cols)

    # =========================================================================
    # C 02.00 / OF 02.00 — Own Funds Requirements (CA2)
    # =========================================================================

    def _generate_all_c07(
        self,
        results: pl.LazyFrame,
        cols: set[str],
        framework: str,
        errors: list[str],
    ) -> dict[str, pl.DataFrame]:
        """Generate the C 07.00 SA template: the Total sheet, then one per class.

        Dispatch-router entry (Phase 7 S8): C 07.00 is declarative — the
        cell semantics live in ``corep/c07.py::generate_c07`` (obligor-class
        sheets, substitution outflow/inflow, Annex II sign convention) and
        run through the one ``cellspec.execute`` executor.

        The Total sheet (Annex II ¶47, published z-code 0001) is added HERE and
        not by ``generate_c07``: it is the sum of the class sheets and has no
        execution plan of its own, and the lineage drill-down requires
        ``c07_plans`` and ``generate_c07`` to key identically. It is summed
        before the memorandum rows' sheet scope is applied
        (``corep/c07_sheet_scope.py``), so it carries every exposure in default
        once. A reader that adds the sheets up must add the CLASS sheets —
        ``c07_class_sheets``.

        References:
            CRR Art. 111-113; COREP Annex II C 07.00; PRA PS1/26 App. 17.
        """
        sheets, total = generate_c07_with_total(results, cols, framework, errors)
        return sheets if total is None else {C07_00_TOTAL_SHEET_KEY: total, **sheets}

    def _generate_all_c08_01(
        self,
        results: pl.LazyFrame,
        cols: set[str],
        framework: str,
        errors: list[str],
    ) -> dict[str, pl.DataFrame]:
        """Generate the C 08.01 IRB template: the Total sheets, then one per class sheet.

        Dispatch-router entry (Phase 7 S8): C 08.01 is declarative — the
        cell semantics live in ``corep/c08.py::generate_c08_01`` and run
        through the one ``cellspec.execute`` executor.

        The Basel 3.1 Total sheets (published codes 0001 / 0002) are asked for
        HERE and not by the lineage path: they are built from the class sheets
        and have no execution plan of their own, and the drill-down requires
        ``c08_01_plans`` and ``generate_c08_01`` to key identically. The same
        holds for C 08.02, C 08.03 and C 08.05 below. A reader that adds the
        sheets up must add the CLASS sheets — ``c08_sheets.c08_class_sheets``.

        References:
            CRR Art. 142-191; Reg (EU) 2021/451 Annex I/II; PS1/26 Annex II.
        """
        return generate_c08_01(results, cols, framework, errors, totals=True)

    def _generate_all_c08_02(
        self,
        results: pl.LazyFrame,
        cols: set[str],
        framework: str,
        errors: list[str],
    ) -> dict[str, pl.DataFrame]:
        """Generate the per-class C 08.02 IRB grade/PD-band templates.

        Dispatch-router entry (Phase 7 S8): C 08.02 is declarative — the
        data-driven grade/PD-band rows and the String 0005 column live in
        ``corep/c08.py::generate_c08_02`` (the CR9.1 pattern).
        """
        return generate_c08_02(results, cols, framework, errors, totals=True)

    def _generate_all_c08_03(
        self,
        results: pl.LazyFrame,
        cols: set[str],
        framework: str,
        errors: list[str],
    ) -> dict[str, pl.DataFrame]:
        """Generate the per-class C 08.03 PD-range templates.

        Dispatch-router entry (Phase 7 S8): declarative in
        ``corep/c08.py::generate_c08_03`` (sparse PD-range rows).
        """
        return generate_c08_03(results, cols, framework, errors, totals=True)

    def _generate_all_c08_04(
        self,
        results: pl.LazyFrame,
        cols: set[str],
        framework: str,
        errors: list[str],
        prior_results: pl.LazyFrame | None = None,
        movement_bridge: IRBMovementBridge | None = None,
    ) -> dict[str, pl.DataFrame]:
        """Generate the per-class C 08.04 RWEA flow templates.

        Dispatch-router entry (Phase 7 S8): declarative in
        ``corep/c08.py::generate_c08_04``. The closing row (0090) always
        populates; the opening (0010) and Other (0080) rows populate only
        when ``prior_results`` (a prior-period frame) is supplied.
        """
        return generate_c08_04(results, cols, framework, errors, prior_results, movement_bridge)

    def _generate_all_c08_05(
        self,
        results: pl.LazyFrame,
        cols: set[str],
        framework: str,
        errors: list[str],
    ) -> dict[str, pl.DataFrame]:
        """Generate the per-class C 08.05 PD back-testing templates.

        Dispatch-router entry (Phase 7 S8): declarative in
        ``corep/c08.py::generate_c08_05`` (sparse ranges, point-in-time
        proxies for the prior-year/historical carriers).
        """
        return generate_c08_05(results, cols, framework, errors, totals=True)


# =============================================================================
# C 07.00 SECTION-LEVEL FILTER CONFIGURATION
# =============================================================================


# =============================================================================
# RE ROW FILTER CONFIGURATION (Basel 3.1 OF 07.00 rows 0330-0360)
# =============================================================================


# =============================================================================
# EQUITY TRANSITIONAL ROW CONFIGURATION (Basel 3.1 OF 07.00 rows 0371-0374)
# =============================================================================


# =============================================================================
# PRIVATE HELPERS
# =============================================================================


# =============================================================================
# C 09.01 / OF 09.01 — GEOGRAPHICAL BREAKDOWN SA HELPERS
# =============================================================================


# =============================================================================
# C 09.02 / OF 09.02 — GEOGRAPHICAL BREAKDOWN IRB HELPERS
# =============================================================================


# =============================================================================
# CROSS-CUTTING LEAF HELPERS
# =============================================================================
# Helpers below are used by multiple ``_compute_*`` / ``_filter_*`` functions
# to remove verbatim-duplicated logic that drove up SonarQube cyclomatic
# complexity warnings (S3776).


# =============================================================================
# C 02.00 ROW-POPULATION HELPERS
# =============================================================================
# Helpers below split the monolithic ``_generate_c_02_00`` into per-section
# row-population steps. Each mutates ``row_values`` in place so the caller can
# continue to assemble the final DataFrame from one shared dict.
