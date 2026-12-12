"""Keep fixed on-balance-sheet cash netting pools intact for detailed repricing.

Only single-borrower agreements enter this path. Borrower connectivity
already selects all the siblings. The ordinary CRM stage remains the only
implementation of pooling, allocation, maturity mismatch and haircuts.
The unified loan schema carries the agreement column on unrelated borrowers
too, so CRM still builds its synthetic collateral frame on those partitions,
with zero matching rows.
"""

from __future__ import annotations

from dataclasses import dataclass

import polars as pl

_AGREEMENT = "netting_agreement_reference"
_OWNER = "counterparty_reference"
_AMOUNT = "drawn_amount"


def _roles(loans: pl.DataFrame) -> pl.DataFrame:
    """Keep the fixed agreement perimeter and distinguish deposit and drawn legs."""
    return (
        loans.select(
            _AGREEMENT, _OWNER, "loan_reference", "currency", "maturity_date", _AMOUNT, "interest"
        )
        .filter(pl.col(_AGREEMENT).is_not_null())
        .with_columns(
            is_deposit=pl.when(
                pl.col(_AMOUNT).is_finite()
                & (pl.col(_AMOUNT) != 0.0)
                & (pl.col("interest").fill_null(0.0) == 0.0)
            ).then(pl.col(_AMOUNT) < 0)
        )
        .drop(_AMOUNT, "interest")
    )


@dataclass(frozen=True)
class NettingIndex:
    """Active borrowers with a fixed set of drawn and deposit legs."""

    roles: pl.DataFrame | None = None

    @property
    def active(self) -> bool:
        """Whether the full portfolio contains synthetic netting collateral."""
        return self.roles is not None

    def accepts(self, loans: pl.DataFrame) -> bool:
        """Rebuild on an agreement, leg identity, or deposit/drawn role change."""
        if self.roles is None:
            return loans[_AGREEMENT].null_count() == loans.height
        return self.roles.equals(_roles(loans))


def index_netting(loans: pl.DataFrame) -> NettingIndex | None:
    """Admit dated, single-currency pools with both deposits and positive loans."""
    if loans[_AGREEMENT].null_count() == loans.height:
        return NettingIndex()
    roles = _roles(loans)
    if (
        roles.drop_nulls().height != roles.height
        or (roles[_AGREEMENT].str.strip_chars() == "").any()
    ):
        return None
    valid = roles.group_by(_AGREEMENT).agg(
        valid=(pl.col(_OWNER).n_unique() == 1)
        & (pl.col("currency").n_unique() == 1)
        & (pl.col("is_deposit").n_unique() == 2)
    )
    if not valid["valid"].all():
        return None
    return NettingIndex(roles)
