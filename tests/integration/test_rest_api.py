"""
Integration test: REST API (library-first HTTP contract).

Pipeline position:
    HTTP client (TestClient) -> rest.router -> CreditRiskCalc -> CalculationResponse

Key responsibilities tested:
- GET  /api/frameworks lists CRR and BASEL_3_1.
- POST /api/validate accepts the mandatory-minimum dataset in standardised mode.
- POST /api/calculate runs a real SA calculation, returns success=True, a
  positive total_rwa, and a run_id.
- GET  /api/results pages the registered run's cached results.
- The OpenAPI schema documents the calculate endpoint.

Uses the mandatory-minimum on-disk fixture (one SA-eligible corporate loan) so
the calculation reaches the engine and produces a non-zero RWA.

Cost model: the app and the datasets are built once per module, and the tests
whose act only READS a registered run share one module-scoped calculation
(``warm_run_id``) / reconciliation (``warm_recon_id``). A test whose act is the
calculation, or that asserts what the run index holds afterwards, still runs its
own — see the fixture docstrings for what is and is not shared.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest
from fastapi.testclient import TestClient

from rwa_calc.api import create_api_app, run_index
from rwa_calc.api.models import CalculationResponse, SummaryStatistics
from rwa_calc.api.rest import get_run, register_run_with_id
from rwa_calc.api.service import CreditRiskCalc
from rwa_calc.reporting.corep.templates import C07_00_TOTAL_SHEET_KEY
from rwa_calc.ui.views.reconciliation import DEFAULT_MAPPING_TOML
from tests.fixtures.api_validation.build_mandatory_only import write_mandatory_minimum
from tests.fixtures.recon_ledger import with_reporting_ledger

# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture(autouse=True)
def _clean_run_index() -> None:
    """Each test starts with an empty calculation run index (module-level state).

    Cost-free, and it only matters to the two ``*_seeds_run_index`` tests: no
    REST endpoint READS the index. ``/api/calculate`` and ``/api/comparison``
    write to it after running the pipeline; ``/api/reconcile`` neither reads nor
    writes it — its reuse path is an explicit caller-supplied ``run_id``,
    resolved against ``rest._RUNS``. The module-scoped runs below are therefore
    shared through ``rest._RUNS`` (by run_id), which nothing here clears, not
    through the index.
    """
    run_index.clear()


@pytest.fixture(scope="module")
def client() -> TestClient:
    """A TestClient over a standalone API app, built once per module.

    ``create_api_app`` is a stateless shell: every registry the router reads
    (``_RUNS``, ``_RECON_RUNS``, ``_COMPARISONS``, ``_TEMPLATE_BUNDLES``) is
    module-level in ``rwa_calc.api.rest``, so a fresh app per test never gave a
    fresh registry — only a fresh binding of the same router.
    """
    return TestClient(create_api_app())


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Mandatory-minimum SA dataset written once per module; returns the path string.

    Read-only by contract: no test writes into it. A write would move the
    on-disk data every later test reads, and change its run-index signature.
    """
    root = tmp_path_factory.mktemp("rest_data")
    write_mandatory_minimum(root)
    return str(root)


@pytest.fixture(scope="module")
def recon_data_dir(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Mandatory-minimum dataset plus a legacy_output.csv derived from our results.

    Module-scoped for the same read-only reason as ``data_dir``; the one direct
    ``CreditRiskCalc.calculate()`` here only derives the nudged legacy file.
    """
    tmp_path = tmp_path_factory.mktemp("rest_recon_data")
    write_mandatory_minimum(tmp_path)
    ours = (
        CreditRiskCalc(
            data_path=str(tmp_path),
            framework="CRR",
            reporting_date=date(2025, 1, 1),
            permission_mode="standardised",
            data_format="parquet",
        )
        .calculate()
        .scan_results()
        .select("exposure_reference", "ead_final", "rwa_final")
        .collect()
    )
    legacy = (
        ours.rename({"ead_final": "EAD", "rwa_final": "RWA"})
        .with_row_index("_i")
        .with_columns(
            pl.when(pl.col("_i") == 0)
            .then(pl.col("RWA") * 1.5)
            .otherwise(pl.col("RWA"))
            .alias("RWA")
        )
        .drop("_i")
    )
    legacy.write_csv(tmp_path / "legacy_output.csv")
    return str(tmp_path)


def _reconcile_body(data_dir: str) -> dict:
    return {
        "data_path": data_dir,
        "reporting_date": "2025-01-01",
        "framework": "CRR",
        "permission_mode": "standardised",
        "data_format": "parquet",
        "mapping_toml": DEFAULT_MAPPING_TOML,
    }


def _calculate_run_id(client: TestClient, data_dir: str, framework: str = "CRR") -> str:
    """Run /api/calculate and return the registered run_id."""
    resp = client.post(
        "/api/calculate",
        json={
            "data_path": data_dir,
            "framework": framework,
            "reporting_date": "2025-01-01",
            "permission_mode": "standardised",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    return body["run_id"]


@pytest.fixture(scope="module")
def warm_run_id(client: TestClient, data_dir: str) -> str:
    """One CRR calculation over ``data_dir``, registered once per module.

    Shared by every test whose ACT only reads an already-registered run
    (results paging, templates, lineage, exports). The run lives in
    ``rest._RUNS`` and its COREP / Pillar 3 bundles are cached per run_id, so
    the pipeline and the template generation run once for the module instead
    of once per test. Every consumer is a GET — nothing mutates the run. Tests
    whose act IS the calculation post ``/api/calculate`` themselves.
    """
    return _calculate_run_id(client, data_dir)


@pytest.fixture(scope="module")
def recon_run_id(client: TestClient, recon_data_dir: str) -> str:
    """A CRR run over ``recon_data_dir``, registered once per module.

    The run the explicit-``run_id`` reconcile tests hand to ``/api/reconcile``;
    they only read it (one of them patches the pipeline to prove it is not
    re-run, and restores the patch on exit).
    """
    return _calculate_run_id(client, recon_data_dir)


@pytest.fixture(scope="module")
def warm_recon_id(client: TestClient, recon_data_dir: str) -> str:
    """One registered reconciliation over ``recon_data_dir`` (a full pipeline run
    plus the legacy join), shared by the reconcile-export tests whose act is
    only the download. The test whose act is the reconciliation posts its own.
    """
    recon_id: str = client.post("/api/reconcile", json=_reconcile_body(recon_data_dir)).json()[
        "recon_id"
    ]
    return recon_id


# =============================================================================
# Tests
# =============================================================================


def test_frameworks_lists_both(client: TestClient) -> None:
    # Act
    resp = client.get("/api/frameworks")

    # Assert
    assert resp.status_code == 200
    ids = {f["id"] for f in resp.json()}
    assert ids == {"CRR", "BASEL_3_1"}


def test_validate_standardised_is_valid(client: TestClient, data_dir: str) -> None:
    # Act
    resp = client.post(
        "/api/validate",
        json={"data_path": data_dir, "data_format": "parquet", "permission_mode": "standardised"},
    )

    # Assert
    assert resp.status_code == 200
    assert resp.json()["valid"] is True


def test_calculate_returns_run_id_and_positive_rwa(client: TestClient, data_dir: str) -> None:
    # Act
    resp = client.post(
        "/api/calculate",
        json={
            "data_path": data_dir,
            "framework": "CRR",
            "reporting_date": date(2025, 1, 1).isoformat(),
            "permission_mode": "standardised",
        },
    )

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["run_id"]
    assert body["summary"]["total_rwa"] > 0


def test_results_pages_registered_run(client: TestClient, warm_run_id: str) -> None:
    # Arrange — the module's registered run
    run_id = warm_run_id

    # Act
    resp = client.get("/api/results", params={"run_id": run_id, "limit": 50})

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 1
    assert len(body["rows"]) >= 1
    assert body["columns"]


def test_results_unknown_run_id_is_404(client: TestClient) -> None:
    # Act
    resp = client.get("/api/results", params={"run_id": "does-not-exist"})

    # Assert
    assert resp.status_code == 404


# =============================================================================
# Report templates (GET /api/templates, GET /api/templates/{template_id})
# =============================================================================


def test_templates_index_lists_the_generated_templates(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange
    run_id = warm_run_id

    # Act
    resp = client.get("/api/templates", params={"run_id": run_id})

    # Assert — the SA corporate loan produces C 07.00, keyed by exposure class,
    # plus the Total sheet (the sum of the class sheets). The index lists the
    # sheet keys in alphabetical order.
    assert resp.status_code == 200
    body = resp.json()
    assert body["framework"] == "CRR"
    c07 = next(t for t in body["templates"] if t["id"] == "c07_00")
    assert c07["title"].startswith("C 07.00")
    assert c07["family"] == "corep"
    assert c07["sheets"] == ["corporate", C07_00_TOTAL_SHEET_KEY]


def test_template_sheet_returns_headers_and_the_generated_cells(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange
    run_id = warm_run_id

    # Act
    resp = client.get("/api/templates/c07_00", params={"run_id": run_id, "sheet": "corporate"})

    # Assert — col 0220 (RWEA) on row 0010 (total) carries the run's RWA.
    assert resp.status_code == 200
    body = resp.json()
    assert body["sheet"] == "corporate"
    headers = {col["ref"]: col for col in body["columns"]}
    assert headers["0220"]["group"] == "RWEA"
    assert headers["0220"]["name"] != "0220"  # a readable name, not the bare ref
    total = next(row for row in body["rows"] if row["row_ref"] == "0010")
    assert total["0220"] > 0


def test_template_sheet_defaults_to_the_first_sheet(client: TestClient, warm_run_id: str) -> None:
    # Arrange
    run_id = warm_run_id

    # Act — no sheet named
    resp = client.get("/api/templates/c07_00", params={"run_id": run_id})

    # Assert
    assert resp.status_code == 200
    assert resp.json()["sheet"] == "corporate"


def test_lineage_says_a_total_sheet_cell_is_a_sum_of_the_class_sheets(
    client: TestClient, warm_run_id: str
) -> None:
    """The C 07.00 Total sheet is the sum of the class sheets and has no population
    of its own. Asking for the exposures behind one of its cells is answered with
    where they are — not with "unknown cell", which the sheet plainly is not."""
    # Arrange
    cell = {"template": "c07_00", "sheet": C07_00_TOTAL_SHEET_KEY, "row": "0010", "col": "0220"}

    # Act
    total = client.get("/api/lineage", params={"run_id": warm_run_id, **cell})
    same_cell_on_a_class = client.get(
        "/api/lineage", params={"run_id": warm_run_id, **cell, "sheet": "corporate"}
    )

    # Assert
    assert total.status_code == 404
    assert "sum of the exposure-class sheets" in total.json()["detail"]
    assert same_cell_on_a_class.status_code == 200


def test_lineage_explains_a_reported_cell_and_lists_its_contributors(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange
    run_id = warm_run_id

    # Act — C 07.00 / corporate / row 0010 (total) / col 0220 (RWEA)
    resp = client.get(
        "/api/lineage",
        params={
            "run_id": run_id,
            "template": "c07_00",
            "sheet": "corporate",
            "row": "0010",
            "col": "0220",
        },
    )

    # Assert — the cell is self-describing (metric + scope + basis), its value is
    # the REPORTED figure, and the legs shown sum back to it.
    assert resp.status_code == 200
    body = resp.json()
    assert body["cell"]["row_ref"] == "0010"
    assert body["kind"] == "rows"
    assert body["metric"] == "sum"
    assert body["metric_columns"] == ["rwa_final"]
    assert body["basis"] == "aggregator_exit"
    assert body["sign"] == "positive"
    assert body["scope"]
    assert body["cell_value"] > 0
    assert body["contribution_total"] == pytest.approx(body["cell_value"])
    assert body["total_rows"] >= 1
    assert "exposure_reference" in body["columns"]
    assert "reporting_leg_role" in body["columns"]  # a contributor is a LEG
    assert len(body["rows"]) >= 1


def test_lineage_reports_a_cell_whose_sources_are_never_produced(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange
    run_id = warm_run_id

    # Act — col 0020 sums own_funds_deduction_amount, which the engine does not
    # put on the ledger (col 0030 used to be the showcase here, but R9 rebound
    # it to the sealed provision carrier — mirrors test_lineage_tieout.py).
    resp = client.get(
        "/api/lineage",
        params={
            "run_id": run_id,
            "template": "c07_00",
            "sheet": "corporate",
            "row": "0010",
            "col": "0020",
        },
    )

    # Assert — the reported 0.0 is flagged as NOT source-backed, so a reviewer can
    # tell "we computed zero" from "we cannot compute this".
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_source_backed"] is False
    assert body["missing_columns"] == body["metric_columns"]
    assert body["sign"] == "positive"
    assert body["contribution_total"] is None


def test_lineage_serves_a_single_frame_pillar3_template(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange — R20 instrumented four single-frame Pillar 3 templates. CR4 (SA
    # exposure-and-CRM-effects) is populated by this SA-only run.
    run_id = warm_run_id

    # Act — CR4 total row (17) / RWEAs (col e). No sheet param: a single-frame
    # template has no sheet axis, so its cells report sheet = None.
    resp = client.get(
        "/api/lineage",
        params={"run_id": run_id, "template": "cr4", "row": "17", "col": "e"},
    )

    # Assert — the cell is self-describing, its sheet axis is None, and the legs
    # shown sum back to the reported RWEA.
    assert resp.status_code == 200
    body = resp.json()
    assert body["cell"]["sheet"] is None
    assert body["kind"] == "rows"
    assert body["metric"] == "sum"
    assert body["metric_columns"] == ["rwa_final"]
    assert body["basis"] == "aggregator_exit"
    assert body["cell_value"] > 0
    assert body["contribution_total"] == pytest.approx(body["cell_value"])
    assert body["total_rows"] >= 1


def test_lineage_refuses_cr8_prior_period_derived_cells(client: TestClient, tmp_path: Path) -> None:
    # Arrange — a current-period IRB run so CR8's closing row (9) has real data.
    _seed_irb_run(
        "current-cr8-lineage",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "cur",
    )

    # Act / Assert — row 9 (closing, CURRENT period) drills down to a real figure.
    closing = client.get(
        "/api/lineage",
        params={"run_id": "current-cr8-lineage", "template": "cr8", "row": "9", "col": "a"},
    )
    assert closing.status_code == 200
    assert closing.json()["cell_value"] == pytest.approx(1_150_000.0)

    # Rows 1 (opening, PriorPeriod) and 8 (residual formula over it) derive from
    # the PRIOR period. On a comparative-period report those cells show real
    # figures, but this drill-down runs on the current-period ledger only — so it
    # returns a DISTINCT 404 (its cell_value would otherwise be a null that
    # contradicts the screen), never a 200-with-null.
    for prior_row in ("1", "8"):
        resp = client.get(
            "/api/lineage",
            params={
                "run_id": "current-cr8-lineage",
                "template": "cr8",
                "row": prior_row,
                "col": "a",
            },
        )
        assert resp.status_code == 404, f"row {prior_row}"
        assert "prior period" in resp.json()["detail"].lower(), f"row {prior_row}"


def test_lineage_unknown_run_template_and_cell_are_404(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange
    run_id = warm_run_id
    cell = {"template": "c07_00", "sheet": "corporate", "row": "0010", "col": "0220"}

    # Act / Assert — an unknown run, an uninstrumented template (C 02.00 is the
    # kernel-plus-thin-shell hybrid with no TemplateSpec; R27a instrumented the
    # prior example C 34.01) and an unknown cell are three DISTINCT 404s: the reason
    # is carried in the detail so a client can tell them apart, never a re-derived guess.
    unknown_run = client.get("/api/lineage", params={**cell, "run_id": "nope"})
    assert unknown_run.status_code == 404
    assert "unknown run" in unknown_run.json()["detail"].lower()

    uninstrumented = client.get(
        "/api/lineage", params={**cell, "run_id": run_id, "template": "c_02_00"}
    )
    assert uninstrumented.status_code == 404
    assert "not instrumented" in uninstrumented.json()["detail"].lower()

    unknown_cell = client.get("/api/lineage", params={**cell, "run_id": run_id, "row": "9999"})
    assert unknown_cell.status_code == 404
    assert "unknown cell" in unknown_cell.json()["detail"].lower()


def test_templates_unknown_run_and_unknown_template_are_404(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange
    run_id = warm_run_id

    # Act / Assert — an uninstrumented cell address is a clean 404, never a guess.
    assert client.get("/api/templates", params={"run_id": "nope"}).status_code == 404
    assert client.get("/api/templates/not_a_template", params={"run_id": run_id}).status_code == 404
    assert (
        client.get(
            "/api/templates/c07_00", params={"run_id": run_id, "sheet": "retail"}
        ).status_code
        == 404
    )


def test_openapi_documents_calculate(client: TestClient) -> None:
    # Act
    schema = client.get("/openapi.json").json()

    # Assert
    assert "/api/calculate" in schema["paths"]
    assert "post" in schema["paths"]["/api/calculate"]


def test_openapi_documents_results_404(client: TestClient) -> None:
    # Assert — the 404 is documented in the OpenAPI schema (SonarQube fix)
    schema = client.get("/openapi.json").json()
    assert "404" in schema["paths"]["/api/results"]["get"]["responses"]


@pytest.mark.parametrize(
    ("fmt", "media"),
    [("parquet", "zip"), ("csv", "zip"), ("excel", "xlsx"), ("pillar3", "xlsx")],
)
def test_export_downloads_with_fixed_filename(
    client: TestClient, warm_run_id: str, fmt: str, media: str
) -> None:
    # Arrange
    run_id = warm_run_id

    # Act
    resp = client.get(f"/api/export/{fmt}", params={"run_id": run_id})

    # Assert — download succeeds; the served filename is a fixed literal (no run_id)
    assert resp.status_code == 200
    assert resp.content
    disposition = resp.headers.get("content-disposition", "")
    assert run_id not in disposition
    assert media in disposition


@pytest.mark.parametrize(
    ("fmt", "media"),
    [
        ("corep_facts_parquet", "parquet"),
        ("corep_facts_ndjson", "ndjson"),
        ("pillar3_facts_parquet", "parquet"),
        ("pillar3_facts_ndjson", "ndjson"),
    ],
)
def test_export_cell_facts_downloads(
    client: TestClient, warm_run_id: str, fmt: str, media: str
) -> None:
    """The flat, keyed cell-fact feed (reporting/facts.py) downloads the same
    way as the other export formats, with the same run_id-in-filename guard."""
    # Arrange
    run_id = warm_run_id

    # Act
    resp = client.get(f"/api/export/{fmt}", params={"run_id": run_id})

    # Assert
    assert resp.status_code == 200
    assert resp.content
    disposition = resp.headers.get("content-disposition", "")
    assert run_id not in disposition
    assert media in disposition


def test_export_filenames_are_stamped_with_framework_and_reporting_date(
    client: TestClient, warm_run_id: str
) -> None:
    """Filenames now carry server-validated run data (framework, reporting
    date) instead of a bare fixed literal — still never the opaque run_id."""
    # Arrange
    run_id = warm_run_id

    # Act
    resp = client.get("/api/export/corep", params={"run_id": run_id})

    # Assert
    disposition = resp.headers.get("content-disposition", "")
    assert "CRR" in disposition
    assert "2025-01-01" in disposition
    assert run_id not in disposition


def test_export_entity_identifier_is_stamped_into_corep_facts(
    client: TestClient, warm_run_id: str
) -> None:
    """The optional entity_identifier query param reaches every fact row."""
    # Arrange
    run_id = warm_run_id

    # Act
    resp = client.get(
        "/api/export/corep_facts_ndjson",
        params={"run_id": run_id, "entity_identifier": "LEI999"},
    )

    # Assert — every fact row carries the caller-supplied entity id and the run id.
    assert resp.status_code == 200
    records = [json.loads(line) for line in resp.content.decode().splitlines() if line]
    assert records
    assert all(r["entity_identifier"] == "LEI999" for r in records)
    assert all(r["run_id"] == run_id for r in records)


# =============================================================================
# Pillar 3 export — prior_run_id (CR8 comparative period)
# =============================================================================


def _seed_irb_run(
    run_id: str,
    reporting_date: date,
    *,
    firb_rwa: float,
    airb_rwa: float,
    results_dir: Path,
    framework: str = "CRR",
    exposure_class: str | None = None,
) -> None:
    """Register a synthetic IRB-only run so CR8's opening/closing sum has data.

    Bypasses the pipeline: a hand-written results parquet plus a directly
    constructed CalculationResponse, registered straight into the REST run
    registry (mirrors ``_seed_reusable_calculation`` in
    test_ui_reconciliation.py). Only ``approach_applied`` + ``rwa_final``
    matter to CR8 (see tests/fixtures/p2_48/p2_48.py for the same minimal
    shape used by the generator's own unit tests); ``with_reporting_ledger``
    seals the frame to the shape the other Pillar 3 templates (OV1 etc.)
    require, matching the production aggregator-exit contract.

    ``exposure_class``, when supplied, adds an ``exposure_class`` column (so
    ``with_reporting_ledger`` derives a real ``reporting_class_origin`` value)
    — COREP C 08.04 is a per-class sheet keyed on that column, unlike Pillar 3
    CR8 which doesn't split by class and doesn't need it.
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    results_path = results_dir / "results.parquet"
    columns: dict[str, list[object]] = {
        "exposure_reference": ["EXP-FIRB", "EXP-AIRB"],
        "approach_applied": ["foundation_irb", "advanced_irb"],
        "ead_final": [1_000_000.0, 1_000_000.0],
        "rwa_final": [firb_rwa, airb_rwa],
    }
    if exposure_class is not None:
        columns["exposure_class"] = [exposure_class, exposure_class]
    with_reporting_ledger(pl.LazyFrame(columns)).collect().write_parquet(results_path)
    response = CalculationResponse(
        success=True,
        framework=framework,
        reporting_date=reporting_date,
        summary=SummaryStatistics(
            total_ead=Decimal("2000000"),
            total_rwa=Decimal(str(firb_rwa + airb_rwa)),
            exposure_count=2,
            average_risk_weight=Decimal("0.5"),
        ),
        results_path=results_path,
    )
    register_run_with_id(run_id, response)


def _cr8_opening_value(records: list[dict]) -> object:
    """The CR8 row-1 ("a") cell value from a pillar3_facts_ndjson payload."""
    opening = next(
        r
        for r in records
        if r["template_id"] == "cr8" and r["row_ref"] == "1" and r["col_ref"] == "a"
    )
    return opening["value"]


def test_export_pillar3_with_prior_run_id_populates_cr8_opening_row(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — prior period IRB RWA sums to 1,000,000; current to 1,150,000.
    _seed_irb_run(
        "prior-cr8",
        date(2024, 12, 31),
        firb_rwa=600_000.0,
        airb_rwa=400_000.0,
        results_dir=tmp_path / "prior",
    )
    _seed_irb_run(
        "current-cr8",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "current",
    )

    # Act
    resp = client.get(
        "/api/export/pillar3_facts_ndjson",
        params={"run_id": "current-cr8", "prior_run_id": "prior-cr8"},
    )

    # Assert — CR8 row 1 (opening) is the prior period's IRB rwa_final sum.
    assert resp.status_code == 200
    records = [json.loads(line) for line in resp.content.decode().splitlines() if line]
    assert _cr8_opening_value(records) == pytest.approx(1_000_000.0)


def test_export_pillar3_without_prior_run_id_cr8_opening_is_null(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange
    _seed_irb_run(
        "current-cr8-solo",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "solo",
    )

    # Act — no prior_run_id at all
    resp = client.get("/api/export/pillar3_facts_ndjson", params={"run_id": "current-cr8-solo"})

    # Assert — unchanged behaviour: CR8's opening row stays null.
    assert resp.status_code == 200
    records = [json.loads(line) for line in resp.content.decode().splitlines() if line]
    assert _cr8_opening_value(records) is None


def test_export_pillar3_unknown_prior_run_id_is_404(client: TestClient, tmp_path: Path) -> None:
    # Arrange
    _seed_irb_run(
        "current-cr8-404",
        date(2025, 1, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "c404",
    )

    # Act
    resp = client.get(
        "/api/export/pillar3",
        params={"run_id": "current-cr8-404", "prior_run_id": "does-not-exist"},
    )

    # Assert
    assert resp.status_code == 404


def test_export_pillar3_prior_run_id_mismatched_framework_is_422(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — the prior run targets a different framework than the current run.
    _seed_irb_run(
        "prior-cr8-fw",
        date(2024, 1, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "prior_fw",
        framework="BASEL_3_1",
    )
    _seed_irb_run(
        "current-cr8-fw",
        date(2025, 1, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "current_fw",
        framework="CRR",
    )

    # Act
    resp = client.get(
        "/api/export/pillar3",
        params={"run_id": "current-cr8-fw", "prior_run_id": "prior-cr8-fw"},
    )

    # Assert — an explicit but incompatible prior run must not be silently ignored.
    assert resp.status_code == 422
    assert "framework" in resp.json()["detail"]


def test_export_pillar3_prior_run_id_not_earlier_is_422(client: TestClient, tmp_path: Path) -> None:
    # Arrange — the "prior" run's reporting_date is not earlier than the current run's.
    _seed_irb_run(
        "prior-cr8-late",
        date(2025, 6, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "prior_late",
    )
    _seed_irb_run(
        "current-cr8-early",
        date(2025, 1, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "current_early",
    )

    # Act
    resp = client.get(
        "/api/export/pillar3",
        params={"run_id": "current-cr8-early", "prior_run_id": "prior-cr8-late"},
    )

    # Assert
    assert resp.status_code == 422
    assert "reporting_date" in resp.json()["detail"]


# =============================================================================
# COREP export — prior_run_id (C 08.04 comparative period)
# =============================================================================


def _c08_04_opening_value(records: list[dict]) -> object:
    """The C 08.04 row-0010 / col-0010 cell value from a corep_facts_ndjson payload."""
    opening = next(
        r
        for r in records
        if r["template_id"] == "c08_04" and r["row_ref"] == "0010" and r["col_ref"] == "0010"
    )
    return opening["value"]


def test_export_corep_with_prior_run_id_populates_c08_04_opening_row(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — prior period IRB RWA sums to 1,000,000; current to 1,150,000.
    # C 08.04 is a per-class sheet (unlike CR8), so both runs need the same
    # exposure_class so the current+prior populations key onto one sheet.
    _seed_irb_run(
        "prior-c0804",
        date(2024, 12, 31),
        firb_rwa=600_000.0,
        airb_rwa=400_000.0,
        results_dir=tmp_path / "prior",
        exposure_class="corporate",
    )
    _seed_irb_run(
        "current-c0804",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "current",
        exposure_class="corporate",
    )

    # Act
    resp = client.get(
        "/api/export/corep_facts_ndjson",
        params={"run_id": "current-c0804", "prior_run_id": "prior-c0804"},
    )

    # Assert — C 08.04 row 0010 (opening) is the prior period's IRB rwa_final sum.
    assert resp.status_code == 200
    records = [json.loads(line) for line in resp.content.decode().splitlines() if line]
    assert _c08_04_opening_value(records) == pytest.approx(1_000_000.0)


def test_export_corep_without_prior_run_id_c08_04_opening_is_null(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange
    _seed_irb_run(
        "current-c0804-solo",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "solo",
        exposure_class="corporate",
    )

    # Act — no prior_run_id at all
    resp = client.get("/api/export/corep_facts_ndjson", params={"run_id": "current-c0804-solo"})

    # Assert — unchanged behaviour: C 08.04's opening row stays null.
    assert resp.status_code == 200
    records = [json.loads(line) for line in resp.content.decode().splitlines() if line]
    assert _c08_04_opening_value(records) is None


# =============================================================================
# Reconciliation
# =============================================================================


def test_reconcile_returns_id_and_tiers(client: TestClient, recon_data_dir: str) -> None:
    # Act
    resp = client.post("/api/reconcile", json=_reconcile_body(recon_data_dir))

    # Assert
    assert resp.status_code == 200
    body = resp.json()
    assert body["recon_id"]
    assert body["success"] is True
    assert body["has_breaks"] is True  # the nudged RWA breaks
    assert body["totals_tie_out"]["columns"]
    assert body["summary_by_component"]["rows"]
    assert "breaks_detail" in body


def test_reconcile_invalid_config_is_422(client: TestClient, recon_data_dir: str) -> None:
    # Arrange — invalid TOML in the mapping
    body = _reconcile_body(recon_data_dir)
    body["mapping_toml"] = "not valid ["

    # Act
    resp = client.post("/api/reconcile", json=body)

    # Assert
    assert resp.status_code == 422


@pytest.mark.parametrize(("fmt", "media"), [("csv", "zip"), ("excel", "xlsx")])
def test_reconcile_export_downloads(
    client: TestClient, warm_recon_id: str, fmt: str, media: str
) -> None:
    # Arrange
    recon_id = warm_recon_id

    # Act
    resp = client.get(f"/api/reconcile/export/{fmt}", params={"recon_id": recon_id})

    # Assert — download succeeds; the served filename is a fixed literal (no recon_id)
    assert resp.status_code == 200
    assert resp.content
    disposition = resp.headers.get("content-disposition", "")
    assert recon_id not in disposition
    assert media in disposition


def test_reconcile_export_unknown_id_is_404(client: TestClient) -> None:
    assert client.get("/api/reconcile/export/csv", params={"recon_id": "nope"}).status_code == 404


# =============================================================================
# Comparison export
# =============================================================================


def _register_small_comparison(comparison_id: str = "test-comparison-id") -> str:
    """Register a small comparison-export result in the shared registry; return its id."""
    from rwa_calc.api.models import ComparisonExportResponse
    from rwa_calc.api.rest import register_comparison_with_id
    from rwa_calc.contracts.bundles import CapitalImpactBundle, ComparisonBundle
    from tests.fixtures.resolved_bundle import make_aggregated_bundle

    agg = make_aggregated_bundle(results=pl.LazyFrame())
    comparison = ComparisonBundle(
        baseline_results=agg,
        variant_results=agg,
        exposure_deltas=pl.LazyFrame({"exposure_reference": ["E1"], "delta_rwa": [100.0]}),
        summary_by_class=pl.LazyFrame(
            {"exposure_class": ["corporate"], "total_delta_rwa": [100.0]}
        ),
        summary_by_approach=pl.LazyFrame(
            {"approach_applied": ["standardised"], "total_delta_rwa": [100.0]}
        ),
        baseline_label="crr",
        variant_label="b31",
    )
    impact = CapitalImpactBundle(
        exposure_attribution=pl.LazyFrame(
            {"exposure_reference": ["E1"], "methodology_impact": [100.0]}
        ),
        portfolio_waterfall=pl.LazyFrame(
            {
                "step": [1],
                "driver": ["Methodology & parameter changes"],
                "impact_rwa": [100.0],
                "cumulative_rwa": [100.0],
            }
        ),
        summary_by_class=pl.LazyFrame({"exposure_class": ["corporate"]}),
        summary_by_approach=pl.LazyFrame({"approach_applied": ["standardised"]}),
    )
    register_comparison_with_id(
        comparison_id,
        ComparisonExportResponse.from_bundles(
            comparison, impact, summary={"crr_rwa": 1.0, "b31_rwa": 2.0}
        ),
    )
    return comparison_id


@pytest.mark.parametrize(("fmt", "media"), [("csv", "zip"), ("parquet", "zip"), ("excel", "xlsx")])
def test_comparison_export_downloads(client: TestClient, fmt: str, media: str) -> None:
    # Arrange
    comparison_id = _register_small_comparison()

    # Act
    resp = client.get(f"/api/comparison/export/{fmt}", params={"comparison_id": comparison_id})

    # Assert — download succeeds; the served filename is a fixed literal (no id)
    assert resp.status_code == 200
    assert resp.content
    disposition = resp.headers.get("content-disposition", "")
    assert comparison_id not in disposition
    assert media in disposition


def test_comparison_export_unknown_id_is_404(client: TestClient) -> None:
    resp = client.get("/api/comparison/export/csv", params={"comparison_id": "nope"})
    assert resp.status_code == 404


def test_openapi_documents_reconcile(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "/api/reconcile" in schema["paths"]
    assert "post" in schema["paths"]["/api/reconcile"]


# =============================================================================
# Reconcile — explicit run_id reuse
# =============================================================================


def test_reconcile_with_run_id_reuses_registered_run(
    client: TestClient,
    recon_data_dir: str,
    recon_run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange — a registered run; any pipeline re-run would raise.
    run_id = recon_run_id
    monkeypatch.setattr(
        CreditRiskCalc,
        "calculate",
        lambda self: (_ for _ in ()).throw(AssertionError("pipeline re-run")),
    )
    body = _reconcile_body(recon_data_dir)
    body["run_id"] = run_id

    # Act
    resp = client.post("/api/reconcile", json=body)

    # Assert — reconciled off the cached run (the nudged RWA still breaks).
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["success"] is True
    assert payload["has_breaks"] is True


def test_reconcile_with_unknown_run_id_is_404(client: TestClient, recon_data_dir: str) -> None:
    body = _reconcile_body(recon_data_dir)
    body["run_id"] = "not-a-run"

    resp = client.post("/api/reconcile", json=body)

    assert resp.status_code == 404


def test_reconcile_with_mismatched_run_is_422(
    client: TestClient, recon_data_dir: str, recon_run_id: str
) -> None:
    # An explicit run_id whose framework does not match the request must not be
    # silently recomputed — the caller asked for THAT run (a CRR one).
    run_id = recon_run_id
    body = _reconcile_body(recon_data_dir)
    body["framework"] = "BASEL_3_1"
    body["run_id"] = run_id

    resp = client.post("/api/reconcile", json=body)

    assert resp.status_code == 422
    assert "framework" in resp.json()["detail"]


def test_reconcile_with_a_run_another_version_calculated_is_422(
    client: TestClient, recon_data_dir: str, recon_run_id: str
) -> None:
    # A run reloaded after an upgrade can carry figures this release calculates
    # differently: naming it must not reconcile them as today's.
    current = get_run(recon_run_id)
    assert current is not None
    register_run_with_id("run-old", dataclasses.replace(current, calculator_version="0.4.0"))
    body = _reconcile_body(recon_data_dir)
    body["run_id"] = "run-old"

    resp = client.post("/api/reconcile", json=body)

    assert resp.status_code == 422
    assert "rwa-calc 0.4.0" in resp.json()["detail"]


def test_reconcile_with_failed_run_id_is_422(client: TestClient, tmp_path: Path) -> None:
    # A failed calculation is registered too; explicitly reusing it is an error.
    empty = tmp_path / "empty"
    empty.mkdir()
    resp = client.post(
        "/api/calculate",
        json={
            "data_path": str(empty),
            "framework": "CRR",
            "reporting_date": "2025-01-01",
            "permission_mode": "standardised",
        },
    )
    run_id = resp.json()["run_id"]
    assert resp.json()["success"] is False

    body = _reconcile_body(str(empty))
    body["run_id"] = run_id

    assert client.post("/api/reconcile", json=body).status_code == 422


def test_api_calculate_seeds_run_index(client: TestClient, data_dir: str) -> None:
    run_id = _calculate_run_id(client, data_dir)

    fingerprint = run_index.compute_fingerprint(
        data_path=data_dir,
        framework="CRR",
        reporting_date=date(2025, 1, 1),
        permission_mode="standardised",
        data_format="parquet",
    )
    hit = run_index.find_reusable(fingerprint)

    assert hit is not None
    assert hit.run_id == run_id


def test_api_comparison_seeds_run_index_for_both_frameworks(
    client: TestClient, data_dir: str
) -> None:
    resp = client.post(
        "/api/comparison",
        json={
            "data_path": data_dir,
            "reporting_date": "2025-01-01",
            "permission_mode": "standardised",
        },
    )
    assert resp.status_code == 200

    for framework in ("CRR", "BASEL_3_1"):
        fingerprint = run_index.compute_fingerprint(
            data_path=data_dir,
            framework=framework,
            reporting_date=date(2025, 1, 1),
            permission_mode="standardised",
            data_format="parquet",
        )
        assert run_index.find_reusable(fingerprint) is not None, framework
