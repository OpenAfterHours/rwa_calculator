"""
Currencies: which codes are one, and which currency each monetary fact is in.

Pipeline position:
    CanonicalReturn + TaxonomyPack
        ->  validate.structure  (a reporting currency that is no currency; an
            amount whose currency the return does not give)
        ->  xbrl.writer         (the unit of each monetary fact)
        ->  xbrl.reader         (the reporting currency; each unit checked)

Key responsibilities:
- Hold the ISO 4217 codes a unit may name.
- Say which data points are amounts in their CURRENCY OF DENOMINATION. A return
  is in one reporting currency, with one exception the taxonomy marks: a data
  point carrying the member ``CA:x1`` of the currency conversion approach
  dimension is stated in the instrument's own currency and not converted.
- Find that currency for each row that reports such an amount: the row names it
  in the column that takes a currency from a list (MRL003's *Original
  currency*). Where the row names none there is no currency to give, and the
  answer is none: never the reporting currency, which would file USD 100m as
  GBP 100m.

References:
- BoE XBRL Filing Manual v1.0.1, rule 3.1 (a) ``multipleReportingCurrencies``,
  (b) ``currencyOfDenomination``
- ISO 4217:2015, currency codes (list one, with the codes withdrawn since 2022)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import polars as pl

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_filer.taxonomy.pack import TaxonomyPack

# =============================================================================
# Constants
# =============================================================================

#: The ISO 4217 codes that name money a return may be stated in: list one, less
#: the codes for testing (XTS), for no currency (XXX), for metals and for bond
#: units of account; and with those a recent return may still hold (HRK, SLL,
#: ZWL, ANG, CUC, BGN).
ISO_4217_CODES: Final[frozenset[str]] = frozenset(
    """
    AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD
    BTN BWP BYN BZD CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUC CUP CVE CZK DJF DKK DOP
    DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HRK HTG HUF IDR ILS
    INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD
    MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR NZD OMR
    PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS
    SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW
    UZS VED VES VND VUV WST XAD XAF XCD XCG XDR XOF XPF XSU XUA YER ZAR ZMW ZWG ZWL
    """.split()  # noqa: SIM905 - 180 codes read better as a block than as a list
)

#: The dimension and member that mark an amount as stated in its currency of
#: denomination (Filing Manual rule 3.1(b)), in the publisher's own prefixes.
CONVERSION_DIMENSION: Final = "eba_dim:CCA"
MEMBER_DENOMINATED: Final = "eba_CA:x1"

#: The domains whose members are currencies: the EBA's, and the Bank's additions
#: to it (``boe_eba_CU``).
_CURRENCY_DOMAINS: Final[frozenset[str]] = frozenset({"eba_CU", "boe_eba_CU"})

#: One row of one worksheet: table, sheet, open-axis key, row.
type RowId = tuple[str, str | None, str | None, str]

ROW_ID_COLUMNS: Final[tuple[str, ...]] = ("table", "sheet", "open_key", "row")


# =============================================================================
# Public functions
# =============================================================================


@dataclass(frozen=True)
class DenominatedCells:
    """What a pack says about amounts in their currency of denomination.

    Attributes:
        datapoints: The data points stated in one, by number.
        columns: For each table that shows such a data point, the column its
            rows name the currency in — or ``None`` where the table has no
            such column, or more than one.
    """

    datapoints: frozenset[int]
    columns: Mapping[str, str | None]


def denominated_cells(pack: TaxonomyPack) -> DenominatedCells:
    """``pack``'s amounts in their currency of denomination, worked out once per pack."""
    return pack.derived(_denominated_cells)


def row_currencies(resolved: pl.DataFrame, pack: TaxonomyPack) -> dict[RowId, str]:
    """The currency each row's denominated amounts are in, by row.

    Args:
        resolved: The return's facts (``structure.resolve_datapoints``).
        pack: The pack they were resolved against.

    Returns:
        A row that names no currency, or one that is not a currency at all
        (``eba_CU:x0``, *not applicable*), has no entry.
    """
    columns = {table: column for table, column in denominated_cells(pack).columns.items() if column}
    if not columns:
        return {}
    named = resolved.filter(
        pl.col("table").is_in(list(columns))
        & (pl.col("column") == pl.col("table").replace_strict(columns, default=None))
        & pl.col("text_value").is_not_null()
    )
    found: dict[RowId, str] = {}
    for table, sheet, open_key, row, text in named.select(
        *ROW_ID_COLUMNS, "text_value"
    ).iter_rows():
        currency = text.strip().rpartition(":")[2]
        if currency in ISO_4217_CODES:
            found[(table, sheet, open_key, row)] = currency
    return found


# =============================================================================
# Private helpers
# =============================================================================


def _denominated_cells(pack: TaxonomyPack) -> DenominatedCells:
    marked = frozenset(
        number
        for number, point in enumerate(pack.datapoints)
        if (CONVERSION_DIMENSION, MEMBER_DENOMINATED) in point.dimensions
    )
    if not marked:
        return DenominatedCells(marked, {})
    tables = pack.cells.filter(pl.col("datapoint").is_in(list(marked)))["table"].unique().to_list()
    columns: dict[str, str | None] = {}
    for table in sorted(tables):
        candidates = {
            column
            for column, point in pack.cells.filter(pl.col("table") == table)
            .select("column", "datapoint")
            .iter_rows()
            if _takes_a_currency(pack, point)
        }
        columns[table] = candidates.pop() if len(candidates) == 1 else None
    return DenominatedCells(marked, columns)


def _takes_a_currency(pack: TaxonomyPack, point: int) -> bool:
    """Whether the data point's value is chosen from a list of currencies."""
    metric = pack.metrics.get(pack.datapoints[point].metric)
    members = pack.enumerations.get(metric.enumeration or "", ()) if metric is not None else ()
    return bool(members) and all(
        member.partition(":")[0] in _CURRENCY_DOMAINS for member in members
    )
