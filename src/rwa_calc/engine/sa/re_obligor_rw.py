"""
The obligor's own unsecured risk weight on a re-classed real-estate leg (Basel 3.1).

Pipeline position:
    RealEstateSplitter -> SACalculator (``engine/sa/risk_weights.py::apply_risk_weights``,
    Basel 3.1 only) -> Art. 124J weight (``b31_risk_weight_tables.py::b31_other_re_rw_expr``)

Key responsibilities:
- Find the legs the RE splitter re-classed: the ``commercial_mortgage`` whole
  loan (Art. 124H(3) shape) and the ``residential_mortgage`` / ``commercial_mortgage``
  secured legs of a split, whose obligor was classed otherwise at the CRM stage.
- Price each such leg that takes Art. 124J a second time as what PS1/26
  Art. 124L(1)(e) names - "an unsecured exposure to that counterparty" - by
  running the SA risk-weight pipeline itself on the leg with its obligor's
  pre-CRM class and no property, and carry that weight onto the leg as
  ``RE_OBLIGOR_UNSECURED_RW_COL``.

Why the weight has to be carried: a re-classed leg's class is a real-estate
class with no credit-quality table, so the CQS join that supplies the
counterparty weight everywhere else comes back empty on it, and the Art. 124J
weight took the 100% default whatever the obligor was (P5.13). The class the
obligor had before the split is still on the leg as ``pre_crm_exposure_class``
(the CRM stage records it and the splitter rewrites only ``exposure_class``), so
the weight is the one the same pipeline gives the obligor's own unsecured loan:
the Art. 122 table and the Art. 122(6) election for a corporate, ECRA or SCRA for
an institution (Art. 120 / 121, with the Art. 121(6) sovereign floor), Art. 114
for a sovereign, and so on. A corporate-table approximation would get the
institutions wrong (SCRA grade A 40% would read 100%).

Scope: only re-classed legs on the Art. 124J route (the carrier's one reader)
are priced, and the splitter re-classes SA-bound rows only, so IRB rows - whose
Art. 124J SA-equivalent for the output floor is weighted in their own class -
carry null and are unmoved. The carrier is null on every other row too, and the
Art. 124J weight then reads the row's own CQS weight as before.

Not covered here (filed from the P5.13 review): the ``_res`` leg of a split is
weighted in the obligor's own class, not at the Art. 124L weight, so Art. 124L
limbs (b)-(d) are short on it (``docs/specifications/basel31/sa-risk-weights.md``,
Other Real Estate, "Known residuals").

References:
- PS1/26 Art. 124J(2)/(3): the counterparty weight "in accordance with Article 124L"
- PS1/26 Art. 124L(1)(d)(ii) and (e): "the risk weight that would be assigned to
  an unsecured exposure to that counterparty under this Part and Chapter 2 of
  Title II of Part Three of CRR"
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import polars as pl
import polars.selectors as cs
from watchfire import cites

from rwa_calc.domain.enums import ExposureClass

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

#: The obligor's Art. 124L(1)(e) unsecured weight; null on a row not re-classed.
RE_OBLIGOR_UNSECURED_RW_COL = "re_obligor_unsecured_rw"

_ROW = "_re_obligor_row"


@cites("PS1/26, paragraph 124L")
def with_re_obligor_unsecured_rw(
    exposures: pl.LazyFrame,
    *,
    priced: pl.Expr,
    weigh: Callable[[pl.LazyFrame], pl.LazyFrame],
) -> pl.LazyFrame:
    """Carry the obligor's unsecured SA weight onto the re-classed RE legs that read it.

    ``weigh`` is the SA risk-weight pipeline (the caller's own, so the shadow is
    priced exactly as an unsecured loan to the obligor would be); it must add a
    ``risk_weight`` column and keep the rows it is given. The shadow rows take
    the obligor's pre-CRM class and lose ``property_type`` and ``is_adc``, the
    two columns that would route a non-real-estate class to a real-estate
    branch (``b31_real_estate_route``). Rows are matched back by position, so the
    result has exactly the input's rows in the input's order.

    Args:
        exposures: The SA input frame, after the RE splitter.
        priced: The rows whose weight reads the carrier - the caller's Art. 124J
            route. Only re-classed legs among them are priced a second time, so
            the cost scales with those legs, not with the frame.
        weigh: The risk-weight pipeline to price the unsecured shadow with. It is
            called once, on those legs only, and must not itself call this
            function.

    Returns:
        ``exposures`` with ``RE_OBLIGOR_UNSECURED_RW_COL`` added (Float64), null
        on every row not priced.
    """
    indexed = exposures.with_row_index(_ROW)
    obligor_class = _obligor_class()
    shadow = (
        indexed.filter(_is_reclassed_re_leg(obligor_class) & priced)
        .with_columns(
            obligor_class.alias("exposure_class"),
            pl.lit(None, dtype=pl.String).alias("property_type"),
            pl.lit(value=False).alias("is_adc"),
        )
        .pipe(weigh)
        .select(_ROW, pl.col("risk_weight").cast(pl.Float64).alias(RE_OBLIGOR_UNSECURED_RW_COL))
    )
    return indexed.join(shadow, on=_ROW, how="left", maintain_order="left").drop(_ROW)


def _obligor_class() -> pl.Expr:
    """The class the CRM stage recorded before the splitter re-classed the leg.

    Absent on a hand-built frame that skipped the CRM stage; that frame then has
    no re-classed leg to price.
    """
    return pl.coalesce(
        cs.by_name("pre_crm_exposure_class", require_all=False),
        pl.lit(None, dtype=pl.String),
    )


def _is_reclassed_re_leg(obligor_class: pl.Expr) -> pl.Expr:
    """A leg in a splitter target class whose obligor was classed otherwise."""
    targets = [ExposureClass.COMMERCIAL_MORTGAGE.value, ExposureClass.RESIDENTIAL_MORTGAGE.value]
    return (
        pl.col("exposure_class").is_in(targets)
        & obligor_class.is_not_null()
        & ~obligor_class.is_in(targets)
    )
