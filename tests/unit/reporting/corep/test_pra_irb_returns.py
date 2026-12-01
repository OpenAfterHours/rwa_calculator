"""Published PRA001 positions on mixed IRB portfolios (Annex II §§3.3–3.4)."""

from __future__ import annotations

import polars as pl
import pytest

from tests.fixtures.recon_ledger import LedgerShimCorepGenerator


def test_geographical_parameters_use_their_own_eligible_exposure() -> None:
    data = pl.LazyFrame(
        {
            "exposure_reference": ["F", "A", "S", "N"],
            "approach_applied": ["foundation_irb", "advanced_irb", "slotting", "foundation_irb"],
            "exposure_class": ["corporate", "corporate", "specialised_lending", "corporate"],
            "cp_country_code": ["GB"] * 4,
            "ead_final": [50.0, 22.0, 75.0, 10.0],
            "rwa_final": [25.0, 11.0, 70.0, 5.0],
            "pd_floored": [0.0075, 0.01, 0.09, None],
            "lgd_post_crm": [0.4, 0.3, 0.45, 0.5],
        }
    )
    sheets = LedgerShimCorepGenerator().generate_from_lazyframe(data, framework="BASEL_3_1").c09_02
    for sheet in ("GB", "TOTAL"):
        row = sheets[sheet].filter(pl.col("row_ref") == "0150").row(0, named=True)
        assert row["0080"] == pytest.approx((50 * 0.0075 + 22 * 0.01) / 72)
        assert row["0090"] == pytest.approx((50 * 0.4 + 22 * 0.3 + 10 * 0.5) / 82)
        assert row["0105"] == 157


def test_slotting_exposures_file_under_published_rows_and_members() -> None:
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.filing.test_canonical import header
    from tests.unit.test_corep_c08_06 import _slotting_results

    source = _slotting_results().with_columns(
        (pl.col("exposure_reference") == "SL001").alias("slotting_stronger_treatment")
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(source, framework="BASEL_3_1")
    mapped = build_canonical_return(bundle, header())
    assert mapped.unplaced_figures.filter(pl.col("template") == "c08_06").is_empty()
    facts = mapped.canonical.facts.filter(pl.col("table") == "OF08.06.01.01")
    amounts = {
        (k, r): v
        for k, r, v in facts.filter(pl.col("column") == "0040")
        .select("open_key", "row", "value")
        .iter_rows()
    }
    for row in ("0005", "0015", "0025"):
        assert amounts["x129", row] == 1_000_000
    assert amounts["x129", "0095"] == 3_000_000
    assert amounts["x10001", "0085"] == 100_000
    assert amounts["x131", "0035"] == 1_500_000
    assert "0070" not in facts["column"]


def test_obligor_keys_follow_the_assigned_pd_before_input_floors() -> None:
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame
    from tests.unit.reporting.filing.test_canonical import header

    data = _graded_frame().with_columns(
        pl.Series("cp_internal_rating_grade", ["Z", "A", "A"]),
        pl.Series("pd", [0.0001, 0.0002, 1.0]),
        pl.Series("pd_floored", [0.0005, 0.0005, 1.0]),
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(data, framework="BASEL_3_1")
    mapped = build_canonical_return(bundle, header())
    facts = mapped.canonical.facts.filter(
        (pl.col("table") == "OF08.02.01.01") & (pl.col("sheet") == "0012")
    )
    assert facts.filter(pl.col("column") == "0005")["value"].sort().to_list() == [1, 2, 3]
    assert facts.filter(pl.col("column") == "0110").sort("row")["value"].to_list() == [
        2000,
        1000,
        500,
    ]


def test_dated_irb_movements_use_one_filed_grid_and_exclude_ccr() -> None:
    from datetime import date
    from decimal import Decimal

    from rwa_calc.reporting.corep.irb_movements import IRBMovement, IRBMovementBridge
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame
    from tests.unit.reporting.filing.test_canonical import header

    current = _graded_frame().with_columns(
        pl.Series("risk_type", ["LOAN", "LOAN", "CCR_DERIVATIVE"]),
        pl.Series("rwa_final", [100.0, 30.0, 900.0]),
    )
    prior = current.with_columns(pl.Series("rwa_final", [70.0, 50.0, 800.0]))
    bridge = IRBMovementBridge(
        date(2026, 12, 31),
        date(2027, 3, 31),
        "UK_BANK",
        "individual",
        Decimal(120),
        Decimal(130),
        (
            IRBMovement("asset_size", Decimal(20), "Lending ledger A"),
            IRBMovement("model_updates", Decimal(-14), "Approval B"),
            IRBMovement("foreign_exchange", Decimal(4), "FX ledger C"),
        ),
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(
        current, framework="BASEL_3_1", previous_period_results=prior, movement_bridge=bridge
    )
    facts = build_canonical_return(bundle, header()).canonical.facts.filter(
        pl.col("table") == "C08.04.01.01"
    )
    assert facts["sheet"].null_count() == facts.height
    assert dict(facts.select("row", "value").iter_rows()) == {
        "0010": 120.0,
        "0020": 20.0,
        "0030": 0.0,
        "0040": -14.0,
        "0050": 0.0,
        "0060": 0.0,
        "0070": 4.0,
        "0080": 0.0,
        "0090": 130.0,
    }


def test_sourced_grade_and_provider_survive_the_pipeline_and_xbrl_filing() -> None:
    from xml.etree import ElementTree

    from rwa_calc.engine.pipeline import PipelineOrchestrator
    from rwa_calc.reporting.corep.generator import COREPGenerator
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from rwa_filer.model import CanonicalReturn
    from rwa_filer.xbrl.writer import write_instance
    from tests.acceptance.reporting.test_supervisory_validations import RUNS
    from tests.unit.reporting.filing.test_canonical import header

    run = next(r for r in RUNS if r.portfolio == "crm-substitution" and r.regime == "b31")
    result = PipelineOrchestrator().run_with_data(run.build_bundle(), run.build_config())
    bundle = COREPGenerator().generate_from_lazyframe(result.results, framework=run.framework)
    rating = bundle.c08_02["institution_firb"]
    # S1's borrower has 0.5% PD; its provider's own G05 grade is at 0.3%.
    provider = rating.filter(pl.col("row_ref").str.contains('"grade":"G05"', literal=True)).row(
        0, named=True
    )
    assert (provider["0080"], provider["0110"]) == (2_000_000.0, 6_000_000.0)
    # S5 transfers within the corporate class, across grades. Its G08 provider receives 5.4m.
    provider = (
        bundle.c08_02["corporate_non_sme_firb"]
        .filter(pl.col("row_ref").str.contains('"grade":"G08"', literal=True))
        .row(0, named=True)
    )
    assert provider["0080"] == 5_400_000.0
    mapping = build_canonical_return(bundle, header())
    assert mapping.unplaced_figures.filter(pl.col("template") == "c08_02").is_empty()
    facts = mapping.canonical.facts.filter(pl.col("table") == "OF08.02.01.01")
    subset = CanonicalReturn.from_frame(header(), facts)
    xml = ElementTree.fromstring(write_instance(subset, taxonomy="4.1.1").content)
    ns = "{http://xbrl.org/2006/xbrldi}typedMember"
    keys = [
        list(member)[0].text for member in xml.iter(ns) if member.get("dimension") == "eba_dim:OGR"
    ]
    assert {str(i) for i in range(1, 4)} <= set(keys)
    assert all(value is not None and value.isdecimal() for value in keys)


def test_missing_assigned_grade_stays_unplaced_without_an_invented_pool() -> None:
    from rwa_calc.reporting.filing.canonical import build_canonical_return
    from tests.unit.reporting.corep.test_c08_02_default_grade import _graded_frame
    from tests.unit.reporting.filing.test_canonical import header

    frame = _graded_frame().with_columns(
        pl.lit(None, dtype=pl.String).alias("cp_internal_rating_grade")
    )
    bundle = LedgerShimCorepGenerator().generate_from_lazyframe(frame, framework="BASEL_3_1")
    missing = build_canonical_return(bundle, header()).unplaced_figures
    rows = missing.filter((pl.col("template") == "c08_02") & (pl.col("column") == "0110"))
    assert "missing_internal_grade_or_pd" in rows["reason"]
    assert 3000.0 in rows["value"]
