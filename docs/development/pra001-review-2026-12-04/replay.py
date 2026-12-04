"""Reproduce the 2026-12-04 PRA001 monetary review against the reviewed calculator changes.

Run from a checkout containing all four fixes listed in the companion report,
with the repository root, src and packages/rwa-filer/src on PYTHONPATH. Pass the destination CSV path.
"""

import csv
import math
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path

import polars as pl
from tests.conformance import test_pra001_complex_airb_facilities as airb
from tests.conformance import test_pra001_complex_facility as facility
from tests.conformance import test_pra001_complex_groups as groups
from tests.conformance import test_pra001_complex_guarantees as bond

from rwa_filer.model import CanonicalReturn, ReturnHeader
from rwa_filer.validate.returns import validate_return


def fact(facts, table, axis, member, row, col):
    amount = facts.filter(
        (pl.col("table") == table)
        & (pl.col(axis) == member)
        & (pl.col("row") == row)
        & (pl.col("column") == col)
    )["value"]
    assert len(amount) == 1, (table, axis, member, row, col, amount)
    return amount.item()


def portfolios():
    for connected in (False, True):
        for second in (479999.99, 480000.0, 480000.01, 650000.0):
            ledger, facts = groups._run(second, connected=connected)
            ead = 400000 + second + 100000 * 0.40
            corporate = connected and 400000 + second > 880000
            rwa = ead * (0.85 if corporate else 0.75)
            assert set(ledger["reporting_class"]) == {
                "corporate_sme" if corporate else "retail_other"
            }
            yield (
                f"group_connected={connected}_borrower_B={second:.2f}",
                groups.REPORTING_DATE,
                ead,
                rwa,
                facts,
                "OF07.00.01.01",
                "sheet",
                "0008" if corporate else "0009",
                "0010",
                "0200",
                "0220",
            )
    for rate in (0.65, 0.80, 1.20):
        for drawn, estimate in (
            (1200.0, 1250.0),
            (1200.0, 1500.0),
            (2000.0, 1900.0),
            (2000.0, 2500.0),
        ):
            case = airb.FacilityCase(
                flat_drawn=drawn, own_ead=estimate, root_currency="EUR", fx=rate
            )
            ledger, facts = airb._run(case)
            ead = max(estimate, drawn + 0.5 * 0.4 * (2000 - drawn)) * rate
            rwa, el = airb._amounts(ead, 0.015)
            airb._facility_totals(facts, ead, rwa, el)
            yield (
                f"EUR_fx={rate:.2f}_drawn={drawn:g}_estimate={estimate:g}",
                airb.DATE,
                ead,
                rwa,
                facts,
                airb.OF08,
                "sheet",
                airb.AIRB,
                "0010",
                "0110",
                "0260",
            )
    for days in (-1, 0, 1):
        for shorter, cancel in ((False, False), (True, False), (False, True)):
            ledger, facts = bond._run(
                bank_inception=bond._DATE + timedelta(days=days),
                shorter=shorter,
                cancellable=cancel,
            )
            bank = 0.0 if days > 0 or cancel else 184000.0 * (3 / 7 if shorter else 1.0)
            rwa = (200000 - bank) * 0.20 * 1.50 + bank * 0.20 * 0.50
            yield (
                f"bond_inception_day={days}_shorter={shorter}_cancel={cancel}",
                bond._DATE,
                200000.0,
                rwa,
                facts,
                bond._OF07,
                "sheet",
                "0001",
                "0080",
                "0200",
                "0220",
            )
    for irb in (True, False):
        for linked in (True, False):
            ledger, facts = facility._run(irb=irb, inside_limit=linked)
            legs = facility._expected(linked)
            ead, rwa = sum(x.ead for x in legs), sum(x.rwa(irb) for x in legs)
            (facility._assert_firb if irb else facility._assert_sa)(facts, legs)
            yield (
                f"shared_LC_irb={irb}_linked={linked}",
                facility.DATE,
                ead,
                rwa,
                facts,
                airb.OF08 if irb else bond._OF07,
                "sheet",
                "0012" if irb else "0008",
                "0010",
                "0110" if irb else "0200",
                "0260" if irb else "0220",
            )


def main(destination):
    with Path(destination).open("w", newline="") as out:
        evidence = csv.writer(out, lineterminator="\n")
        evidence.writerow(
            (
                "scenario",
                "as_of",
                "table",
                "axis",
                "member",
                "row",
                "ead_column",
                "rwea_column",
                "expected_ead_gbp",
                "reported_ead_gbp",
                "expected_rwea_gbp",
                "reported_rwea_gbp",
                "amount_check",
                "taxonomy_rule_status",
                "passed_rules",
                "failed_rules",
                "not_evaluated_rules",
                "blocking_findings",
                "warning_findings",
            )
        )
        for name, day, ead, rwa, facts, table, axis, member, row, ead_col, rwa_col in portfolios():
            actual = (
                fact(facts, table, axis, member, row, ead_col),
                fact(facts, table, axis, member, row, rwa_col),
            )
            assert all(
                math.isclose(x, y, rel_tol=3e-10, abs_tol=1e-7)
                for x, y in zip(actual, (ead, rwa), strict=True)
            ), (name, actual, ead, rwa)
            validation = validate_return(
                CanonicalReturn(ReturnHeader("5493001KJTIIGC8Y1R12", day, "PRA001"), facts),
                taxonomy="4.1.1",
                today=day,
            )
            counts = Counter(r.status for r in validation.report.results)
            blocking = sorted({f"{f.code} {f.subject}" for f in validation.blocking})
            warnings = sorted(
                {f"{f.code} {f.subject}" for f in validation.findings if not f.is_blocking}
            )
            evidence.writerow(
                (
                    name,
                    day,
                    table,
                    axis,
                    member,
                    row,
                    ead_col,
                    rwa_col,
                    ead,
                    actual[0],
                    rwa,
                    actual[1],
                    "PASS",
                    validation.status,
                    counts["PASS"],
                    counts["FAIL"],
                    counts["NOT_EVALUATED"],
                    " | ".join(blocking),
                    " | ".join(warnings),
                )
            )
            out.flush()


if __name__ == "__main__":
    main(sys.argv[1])
