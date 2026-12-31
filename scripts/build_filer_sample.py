"""
Build the sample return ``rwa-filer`` ships, from the ``crm-substitution`` golden portfolio.

Pipeline position:
    golden portfolio  ->  PipelineOrchestrator  ->  COREPGenerator  ->  canonical return
        ->  build_sample  ->  packages/rwa-filer/src/rwa_filer/sample/sample-return.csv

Key responsibilities:
- Give the dashboard a return anyone can open: made-up exposures, so nothing in
  it is a firm's.
- Put two typing errors in it on purpose, one figure with a digit dropped and
  one with two digits swapped, so there is something to find.
- Give each amount to three reporting units, whose rows add up to the group's,
  the errors in one unit each: a break can then be traced to where it was made.

Run it when the taxonomy or the portfolio changes enough that the sample no
longer opens as ``tests/dash/test_sample.py`` in the package says it does. The
sample does not have to follow every change to the calculator, so nothing
compares the two.

References:
- docs/rwa-filer/dash.md
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

import polars as pl

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.filing_mapping_report import (  # noqa: E402
    ENTITY_IDENTIFIER,
    REFERENCE_DATE,
    filed_runs,
)

from rwa_calc.engine.pipeline import PipelineOrchestrator  # noqa: E402
from rwa_calc.reporting.corep.generator import COREPGenerator  # noqa: E402
from rwa_calc.reporting.filing.canonical import FILING_MODULE, build_canonical_return  # noqa: E402
from rwa_filer.model import ReturnHeader  # noqa: E402
from rwa_filer.readers.detail import cell_data_types  # noqa: E402
from rwa_filer.release import resolve_release  # noqa: E402
from rwa_filer.sample import SAMPLE_PATH  # noqa: E402

PORTFOLIO: Final = "crm-substitution"
CELL: Final = ("table", "sheet", "open_key", "row", "column")
GROUP: Final = "Group"
#: Each reporting unit and its part of every amount.
UNITS: Final = (("Commercial Banking", 0.5), ("Asset Finance", 0.3), ("Private Banking", 0.2))
#: The figures typed wrong: the cell, the figure it should be, the one typed, and the unit
#: that typed it.
MISTYPED: Final = (
    (("OF07.00.01.01", "0007", None, "0010", "0010"), 1_500_000, 1_050_000, "Commercial Banking"),
    (("OF07.00.01.01", "0008", None, "0010", "0220"), 6_760_000, 6_670_000, "Asset Finance"),
)


def main() -> int:
    """Write the sample where the package keeps it."""
    sample = build_sample(golden_facts())
    SAMPLE_PATH.write_text(sample.write_csv(), encoding="utf-8")
    sys.stdout.write(f"wrote {SAMPLE_PATH.relative_to(_REPO_ROOT)}: {sample.height:,} rows\n")
    return 0


def golden_facts() -> pl.DataFrame:
    """The portfolio's Basel 3.1 return, as it would be filed."""
    run = next(run for run in filed_runs() if run.portfolio == PORTFOLIO)
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    corep = COREPGenerator().generate_from_lazyframe(
        result.results, framework=run.framework, output_floor_summary=result.output_floor_summary
    )
    header = ReturnHeader(
        entity_identifier=ENTITY_IDENTIFIER, reference_date=REFERENCE_DATE, module=FILING_MODULE
    )
    pack = resolve_release(FILING_MODULE, None).pack
    return build_canonical_return(corep, header, pack=pack).canonical.facts


def build_sample(facts: pl.DataFrame) -> pl.DataFrame:
    """``facts`` as the group's rows, with each unit's part of every amount after them.

    Raises:
        ValueError: a figure to mistype is not in ``facts``, or is another figure.
    """
    pack = resolve_release(FILING_MODULE, None).pack
    types = cell_data_types(pack, facts.select(CELL).iter_rows())
    amounts = pl.Series([types.get(cell) == "monetary" for cell in facts.select(CELL).iter_rows()])
    facts = facts.with_columns(
        pl.when(amounts).then(pl.col("value").round(2)).otherwise("value").alias("value")
    )
    parts = facts.filter(amounts & facts["value"].fill_null(0).ne(0))
    rows = [facts.with_columns(pl.lit(GROUP).alias("reporting_unit"))]
    rest = parts["value"]
    for unit, share in UNITS:
        # The last unit takes what the others' rounding left, so the parts add up exactly.
        part = rest if unit == UNITS[-1][0] else (parts["value"] * share).round(2)
        rest = (rest - part).round(2)
        rows.append(parts.with_columns(part.alias("value"), pl.lit(unit).alias("reporting_unit")))
    sample = pl.concat(rows)
    for cell, right, typed, unit in MISTYPED:
        here = pl.all_horizontal(
            pl.col(name).eq_missing(pl.lit(code)) for name, code in zip(CELL, cell, strict=True)
        )
        held = sample.filter(here, pl.col("reporting_unit") == GROUP)["value"].to_list()
        if held != [right]:
            raise ValueError(f"{cell} holds {held}, not {right}: choose another figure to mistype")
        sample = sample.with_columns(
            pl.when(here & pl.col("reporting_unit").is_in([GROUP, unit]))
            .then(pl.col("value") + typed - right)
            .otherwise("value")
            .alias("value")
        )
    return sample.select(*CELL, "value", "text_value", "reporting_unit")


if __name__ == "__main__":
    raise SystemExit(main())
