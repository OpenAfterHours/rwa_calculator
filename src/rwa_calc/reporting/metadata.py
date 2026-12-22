"""
Reporting metadata context — the typed side-car for out-of-frame inputs.

Pipeline position:
    resolve(regime, date).reporting() + RunConfig elections -> ReportingContext
        -> {COREPGenerator, Pillar3Generator} (declarative executor, Phase 7 S7+)

Key responsibilities:
- Carry the regime's resolved ``ReportingTemplateSet`` (which templates apply,
  which ``TemplateSpec`` variant to select) so the declarative reporting layer
  is pack-driven instead of testing ``framework == "BASEL_3_1"`` strings.
- Carry the out-of-frame side inputs the templates need beyond the sealed
  aggregator-exit ledger: the portfolio output-floor summary (OF 02.01 / OV1
  floor rows), the prior-period results frame (CR8 / C 08.04 opening-RWEA
  carry-forward), the Pillar 3 capital-ratio overrides (CMS1/KM1-style rows),
  and the firm's reporting-basis / institution-type elections.

"Reporting input = the sealed aggregator exit" is completed by this context:
the ledger carries every per-exposure fact; everything else a template cell
needs travels here, typed — never smuggled as frame columns and never read
from ``api/`` (import direction: reporting sits below api).

References:
- docs/plans/phase7-declarative-reporting.md §3.1/§3.2 (S6)
- PRA PS1/26 Art. 92(2A) (output floor summary); Reg (EU) 2021/451 Annex I
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_calc.contracts.bundles import OutputFloorSummary
    from rwa_calc.rulebook.model import ReportingTemplateSet

# ``SideContext`` key prefix for the per-risk-weight-band substitution inflow.
# The registry below stays explicit — this is a documented NAMESPACE, not an open
# door: the suffix is a risk-weight band label from the template's own row axis
# (C 07.00 rows 0140-0280), and a band the sheet did not receive resolves to 0.0
# rather than raising, because every band row is bound on every sheet.
SUBSTITUTION_INFLOW_RW_PREFIX = "substitution_inflow_rw::"
# The same namespace for the off-balance-sheet inflow split by conversion-factor
# row (OF 08.01 rows 0031, 0032, 0001, 0033, 0034, 0035 — ``corep/ccf_buckets.py``):
# the suffix is a row ref, and a row the sheet did not receive resolves to 0.0.
SUBSTITUTION_INFLOW_CCF_PREFIX = "substitution_inflow_ccf::"

# "Value adjustments and provisions", as CRR / PS1/26 Art. 159 counts them against
# expected loss: specific and general credit risk adjustments, then additional value
# adjustments and other own funds reductions (C 08.01/02 col 0290, C 08.03 col 0110,
# C 08.06 col 0100, Pillar 3 CR6 col m).
VALUE_ADJUSTMENT_COLS: tuple[str, ...] = ("provision_allocated", "reporting_own_funds_reductions")


def model_reporting_scope(results: pl.LazyFrame, cols: set[str], carrier: str) -> bool:
    """Read the firm-level permission recorded with the run; for older ledgers
    a modelled exposure is affirmative evidence of model use."""
    if carrier in cols:
        return bool(results.select(pl.col(carrier).any()).collect().item())
    approach = next(
        (name for name in ("reporting_approach_origin", "approach_applied") if name in cols), None
    )
    if approach is None:
        return False
    return bool(
        results.select(pl.col(approach).is_in(["foundation_irb", "advanced_irb", "slotting"]).any())
        .collect()
        .item()
    )


def with_ba_cva_risk_row(
    ledger: pl.LazyFrame, cols: set[str], *, own: str, modelled: str
) -> pl.LazyFrame:
    """Add the separately calculated BA-CVA amount once for comparison templates.

    The synthetic reporting row has no credit exposure or CCR discriminator.
    BA-CVA contributes equally to standardised portfolios and the full-SA basis.
    """
    if "cva_rwa" not in cols:
        return ledger.with_columns(pl.lit(False).alias("is_ba_cva_risk"))
    row = (
        ledger.select(pl.col("cva_rwa").first())
        .filter(pl.col("cva_rwa").is_not_null())
        .select(
            pl.lit("BA-CVA").alias("exposure_reference"),
            pl.lit(True).alias("is_ba_cva_risk"),
            pl.lit(False).alias(modelled),
            pl.col("cva_rwa").alias(own),
            pl.col("cva_rwa").alias("sa_rwa"),
        )
    )
    return pl.concat(
        [ledger.with_columns(pl.lit(False).alias("is_ba_cva_risk")), row], how="diagonal_relaxed"
    )


class ResultsSource(Protocol):
    """What the template generators need from a calculation response.

    Structural stand-in for ``api.models.CalculationResponse`` so the
    reporting layer never imports upward (Phase 7 Sn — retires the two
    "Retired by Phase 7" import-direction inversions).
    """

    @property
    def framework(self) -> str: ...

    def scan_results(self) -> pl.LazyFrame: ...


@dataclass(frozen=True)
class ReportingContext:
    """Typed out-of-frame inputs for one reporting run.

    Attributes:
        template_set: The regime's cited reporting template inventory,
            resolved from the rulepack (``resolve(...).reporting()``).
            ``None`` while the generators remain pack-blind (the S8 strangler
            slices thread the resolved set; the executor itself never needs
            it — variant selection happens at spec-choice time).
        output_floor_summary: Portfolio-level output-floor summary
            (Basel 3.1 only; ``None`` under CRR or when the floor did not run).
        previous_period_results: Prior-run results LazyFrame for flow
            templates (CR8, C 08.04 opening RWEA). ``None`` = no prior period.
        reporting_basis: Reporting-basis election (consolidated / solo …)
            from the run config; ``None`` when not elected.
        institution_type: Institution-type election from the run config;
            ``None`` when not elected.
        substitution_inflow: The CRM substitution inflow into the sheet's
            exposure class (COREP C 07.00 col 0100 / C 08.01 col 0080 — a
            cross-sheet number: guaranteed portions migrating INTO this class
            from other obligor classes, precomputed over the whole population
            and threaded per sheet execution). ``None`` when not applicable.
        substitution_inflow_on_bs / _off_bs: That same inflow split by the
            balance-sheet side of the legs it came from, for C 08.01 rows 0020
            and 0030.
        substitution_inflow_graded / _slotting / _dilution: That same inflow
            split by IRB treatment, for C 08.01 rows 0070, 0080 and 0180.
        substitution_inflow_by_ccf: The off-balance-sheet part split by the
            conversion-factor row of the legs it came from, for OF 08.01's
            breakdown of row 0030 (rows 0031-0035 and 0001), so ``boe_b0742``
            (row 0030 = the sum of those rows) holds on columns 0080 / 0090.

    WHY THE INFLOW NEEDS SPLITS AS WELL AS A TOTAL. C 08.01 decomposes its
    total row TWICE over the same columns, and both decompositions were published
    as ERROR-severity rules in BoE taxonomy v4.0.0 (withdrawn in v4.1.1; EBA
    ``v0338_m`` still states the second): ``boe_b0744`` is
    ``{r0010} = sum({r: 0020; 0030; 0040; 0050; 0060})`` (the balance-sheet axis)
    and ``boe_b0745`` is ``{r0010} = sum({r: 0070; 0080; 0170; 0180})`` (the IRB
    treatment axis); the EBA twin ``v0338_m`` restates the second. Landing the
    inflow on the total row alone breaches BOTH by exactly the inflow, on cols
    0080/0090/0104 — measured, not inferred. A native exposure appears in one row
    of each decomposition, so a substituted-in amount must too; the two splits are
    the same money counted along two different axes, not two different amounts.
    """

    template_set: ReportingTemplateSet | None = None
    output_floor_summary: OutputFloorSummary | None = None
    previous_period_results: pl.LazyFrame | None = None
    reporting_basis: str | None = None
    institution_type: str | None = None
    substitution_inflow: float | None = None
    substitution_inflow_on_bs: float | None = None
    substitution_inflow_off_bs: float | None = None
    substitution_inflow_graded: float | None = None
    substitution_inflow_slotting: float | None = None
    substitution_inflow_dilution: float | None = None
    substitution_inflow_by_rw: Mapping[str, float] | None = None
    substitution_inflow_by_ccf: Mapping[str, float] | None = None
    off_bs_memo_inflows: Mapping[str, float] | None = None
    substitution_inflow_revolving: float | None = None

    def side_value(self, key: str) -> float | None:
        """Resolve a named out-of-frame scalar for a ``SideContext`` binding.

        Explicit key registry — a spec naming an unknown key is a programming
        error and raises. ``of_adj`` reads the output-floor summary (None when
        the floor did not run); the ``substitution_inflow*`` family is the
        C 07.00 col 0100 / C 08.01 col 0080 cross-sheet scalar and its two
        published row decompositions.
        """
        if key == "of_adj":
            return float(self.output_floor_summary.of_adj) if self.output_floor_summary else None
        if key == "substitution_inflow":
            return self.substitution_inflow
        if key == "substitution_inflow_on_bs":
            return self.substitution_inflow_on_bs
        if key == "substitution_inflow_off_bs":
            return self.substitution_inflow_off_bs
        if key == "substitution_inflow_graded":
            return self.substitution_inflow_graded
        if key == "substitution_inflow_slotting":
            return self.substitution_inflow_slotting
        if key == "substitution_inflow_revolving":
            return self.substitution_inflow_revolving
        if key == "substitution_inflow_dilution":
            return self.substitution_inflow_dilution
        if key.startswith(SUBSTITUTION_INFLOW_RW_PREFIX):
            band = key[len(SUBSTITUTION_INFLOW_RW_PREFIX) :]
            return (self.substitution_inflow_by_rw or {}).get(band, 0.0)
        if key.startswith(SUBSTITUTION_INFLOW_CCF_PREFIX):
            row = key[len(SUBSTITUTION_INFLOW_CCF_PREFIX) :]
            return (self.substitution_inflow_by_ccf or {}).get(row, 0.0)
        raise KeyError(f"unknown ReportingContext side value: {key!r}")
