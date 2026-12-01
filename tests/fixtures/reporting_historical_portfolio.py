"""Independent, dated PD observations for the registered IRB-shapes model backtest.

The five source years carry five distinct one-year rates, with the current
year's defaulted obligors including one that exited before the closing book.
No closing-period loan, grade or default flag supplies this history.
"""

from datetime import date, timedelta

import polars as pl

from rwa_calc.reporting.evidence import ReportingEvidence, anniversary


def reporting_scope(config, *, with_history=False):
    if not config.is_basel_3_1:
        return None
    day = config.reporting_date
    approved = config.permission_mode.value == "irb"
    cohorts = []
    defaults = []
    if with_history:
        for i in range(1, 6):
            opened = anniversary(day, i)
            for obligor in range(5):
                key = f"opening-{obligor}"
                cohorts.append(
                    {
                        "opening_date": opened,
                        "obligor": key,
                        "sheet": "corporate_non_sme_firb",
                        "model": "UK general corporates v3",
                        "grade": "G4",
                        "pd_pre": 0.018,
                        "pd_post": 0.019,
                        "opening_default": False,
                    }
                )
                if obligor < 5 - i:
                    defaults.append({"obligor": key, "event_date": opened + timedelta(days=120)})
    ratings = (
        pl.DataFrame(
            {
                "model": ["UK general corporates v3"] * 2,
                "grade": ["G4"] * 2,
                "range_id": ["1.25–2.75"] * 2,
                "pd_lower": [0.0125] * 2,
                "pd_upper": [0.0275] * 2,
                "agency": ["x267", "x268"],
                "rating": ["Aa1", "AA+"],
                "effective_from": [date(2018, 1, 1)] * 2,
                "effective_to": [day] * 2,
            }
        )
        if with_history
        else None
    )
    return ReportingEvidence(
        reference_date=day,
        previous_submission=day - timedelta(days=90),
        entity="Gate fixture firm",
        basis="solo",
        effective_from=date(2018, 1, 1),
        effective_to=day,
        source="Registered synthetic reporting scope",
        approved_by="Fixture controller",
        irb_permission=approved or with_history,
        geography_required=True,
        annual_backtest_due=with_history,
        ecai_mapping=with_history,
        cohorts=pl.from_dicts(cohorts) if with_history else None,
        defaults=pl.from_dicts(defaults) if with_history else None,
        observations=pl.from_dicts(
            [
                {
                    "period_start": anniversary(day, i),
                    "period_end": anniversary(day, i - 1),
                    "complete": True,
                    "source": "Year-end default audit",
                    "approved_by": "Fixture model validation",
                }
                for i in range(1, 6)
            ]
        )
        if with_history
        else None,
        ratings=ratings,
    )


def permitted_reporting_scope():
    """Signed permission for tests constructed specifically to exercise OF 08.07."""
    from rwa_calc.contracts.config import CalculationConfig
    from rwa_calc.domain.enums import PermissionMode

    return reporting_scope(
        CalculationConfig.basel_3_1(
            reporting_date=date(2027, 12, 31), permission_mode=PermissionMode.IRB
        )
    )
