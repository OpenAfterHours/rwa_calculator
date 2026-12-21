"""
Returns that tell apart two readings of a cell that is not reported.

1. **A join is a filter on ONE of the two cells it names.** The Bank's rule
   ``join(dim(A, [D]) = dim(B, [D]))`` compiles to a match filter on ``A``: of
   A's facts, keep those whose member on ``D`` is that of the fact ``B`` found.
   Where ``B`` finds none, ``A`` finds none either, and a formula none of whose
   cells is found is not evaluated. So each check is published twice, once from
   either side: ``boe_b0919_1`` .. ``_6`` fail a desk whose daily figures have
   no line of their own, ``_7`` .. ``_12`` a desk whose line has no daily
   figures. The engine read the join as the same both ways, and failed each such
   desk under both.
2. **A default can be of the wrong type for what the rule does with it.**
   ``boe_b0198`` asks ``{the SA-CVA box, default 0} = true()``, and
   ``boe_b0917`` asks a dimension of ``{the desk's first date, default a
   name}``. Where the cell is not reported each is an error in XPath
   (``err:XPTY0004``), not a "no": Arelle says so and counts no evaluation. The
   engine counted one, and passed ``boe_b0198`` where the gateway cannot answer.

Both were found on the Bank's PRA001 sample with a third of its cells kept at
random; every sample and every return the other oracles hold reports the cell on
both sides of each.

- ``desks``: one desk in both tables, one in each alone. The controls are the
  desk in both and ``boe_b0917`` on dates inside and outside the period.
- ``no_first_date``: the desk has a line, and no first date on it.
- ``cva_box`` / ``no_cva_box``: SA-CVA figures, one of them negative, with the
  box that says the firm uses SA-CVA ticked, and with it not reported.

Arelle's counts on these returns are pinned in
``tests/releases/4.1.1/oracles/joined_oracle.json``; regenerate with the
referee, never by hand::

    uv run python packages/rwa-filer/tests/joined_returns.py \\
        --taxonomy-package .taxonomy/boe-banking-v411.zip \\
        --arelle-python <python with arelle-release>

References:
- XBRL Match Filters 1.0 (``mf:matchDimension``)
- XBRL Variables 1.0 — fallback values; when a variable set is evaluated
- XPath 2.0, 3.5.2 general comparisons; ``err:XPTY0004``
- docs/development/escape-log.md, 2026-12-21
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Final

from rwa_filer.model import CanonicalReturn
from rwa_filer.taxonomy.pack import load_packaged
from summed_returns import RELEASE, arelle_version, canonical_return

MODULE: Final = "PRA001"
PACK: Final = "pra001-4.1.1"
#: The rules the returns exist for.
RULES: Final = r"^boe_b(0919_\d+|0917|0198)$"

_LINES: Final = "OF24.03.01.03"
_DAILY: Final = "OF24.03.01.06"
_PERIOD: Final = "OF700.00.01.01"
#: The cell of a desk's line the rules read, and the one beside it: (column, value, text).
_FIRST_DATED: Final = ("0030", None, "boe_eba_MC:x10054")
_OTHER: Final = ("0040", None, "boe_eba_MC:x10049")


def build_returns() -> dict[str, CanonicalReturn]:
    """The returns, by name."""
    return {
        "desks": canonical_return(
            MODULE,
            [
                *_period(),
                *_line("1", "Rates", "2026-08-03", first_date=True),
                *_line("2", "Credit", "2026-01-02", first_date=True),
                *_daily("1", "Rates"),
                *_daily("2", "Equity"),
            ],
        ),
        "no_first_date": canonical_return(
            MODULE,
            [
                *_period(),
                *_line("1", "Rates", "2026-08-03", first_date=False),
                *_daily("1", "Rates"),
            ],
        ),
        "cva_box": canonical_return(MODULE, _cva(box=True)),
        "no_cva_box": canonical_return(MODULE, _cva(box=False)),
    }


def oracle_path() -> Path:
    """Where Arelle's counts on these returns are kept."""
    return Path(__file__).parent / "releases" / RELEASE / "oracles" / "joined_oracle.json"


# =============================================================================
# The returns
# =============================================================================


def _period() -> list[tuple[Any, ...]]:
    """The reporting period: ``boe_b0917`` holds each desk's first date to it."""
    return [
        (_PERIOD, None, None, "0040", "0010", None, "2026-07-01", None),
        (_PERIOD, None, None, "0050", "0010", None, "2026-09-30", None),
    ]


def _line(row: str, desk: str, day: str, *, first_date: bool) -> list[tuple[Any, ...]]:
    """A desk's line, keyed by desk and date, with the figure ``boe_b0917`` starts from or not."""
    return [
        (_LINES, None, None, row, "0010", None, desk, None),
        (_LINES, None, None, row, "0002", None, day, None),
        (_LINES, None, None, row, *(_FIRST_DATED if first_date else _OTHER), None),
    ]


def _daily(row: str, desk: str) -> list[tuple[Any, ...]]:
    return [
        (_DAILY, None, None, row, "0001", None, desk, None),
        (_DAILY, None, None, row, "0020", 125.0, None, 0),
    ]


def _cva(*, box: bool) -> list[tuple[Any, ...]]:
    ticked = [("OF25.01.01.01", None, None, "0030", "0010", None, "true", None)] if box else []
    return [
        ("OF25.01.01.01", None, None, "0010", "0010", None, "false", None),
        *ticked,
        ("OF25.03.01.01", None, None, "0010", "0020", 500.0, None, 0),
        ("OF25.03.01.01", None, None, "0020", "0020", -40.0, None, 0),
    ]


# =============================================================================
# Regenerating the oracle — needs Arelle and the Bank's taxonomy package
# =============================================================================


def _measure(taxonomy_package: Path, arelle_python: Path | None) -> dict[str, Any]:
    from rwa_filer.referee.runner import run_referee
    from rwa_filer.xbrl.writer import write_instance

    measured: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as scratch:
        for name, ret in build_returns().items():
            instance = write_instance(ret, load_packaged(PACK))
            path = Path(scratch) / f"{name}.xbrl"
            path.write_bytes(instance.content)
            result = run_referee(
                path, taxonomy_package, python=arelle_python, rules=RULES, filing_rules=False
            )
            if not result.complete:
                raise SystemExit(f"{name}: Arelle did not finish: {result.errors}")
            measured[name] = {
                "facts": instance.facts,
                "errors": sorted({message.code for message in result.errors}),
                "rules": {
                    rule_id: [verdict.satisfied, verdict.unsatisfied]
                    for rule_id, verdict in sorted(result.rules.items())
                },
            }
    return measured


def main(argv: list[str] | None = None) -> int:
    """Re-measure the oracle with Arelle and write it."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--taxonomy-package", type=Path, required=True)
    parser.add_argument("--arelle-python", type=Path)
    args = parser.parse_args(argv)
    oracle = {
        "_comment": (
            "Arelle's verdict, as [satisfied, unsatisfied] evaluation counts, and the codes of "
            "the errors it raised, on the returns tests/joined_returns.py builds: joined cells "
            "reported on one side alone, and defaults of the wrong type. Regenerate with that "
            "module's main, never by hand."
        ),
        "processor": arelle_version(args.arelle_python),
        "taxonomy": f"Bank of England Banking Taxonomy v{RELEASE}",
        "returns": _measure(args.taxonomy_package, args.arelle_python),
    }
    path = oracle_path()
    path.write_text(json.dumps(oracle, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    sys.stdout.write(f"wrote {path}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
