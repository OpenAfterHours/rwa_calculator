"""
Integration test: server-rendered UI app (the rwa-ui surface).

Pipeline position:
    TestClient -> FastAPI page routes -> CreditRiskCalc / ui.views -> Jinja + SVG

Key responsibilities tested:
- The landing / calculator / comparison pages render.
- POST /calculate dispatches a background job and redirects to the stage
  stepper; once the job finishes, the results page shows the headline cards,
  an inline SVG chart, and the exposure table.
- The progress stream (SSE) replays stage events and reports completion.
- POST /comparison runs both frameworks and renders the executive summary.
- Invalid data paths re-render the form with an error; unknown run ids 404.
- The REST API and the shared tokens.css are served from the same app.

Cost model: the app and the dataset are built once per module, and the tests
whose act only READS a finished run share one module-scoped calculation
(``warm_run_id``). A test whose act is the dispatch itself, or that asserts what
the run index holds afterwards, still runs its own — the latter over a fresh app
and an empty index (``cold_client``). See the fixture docstrings.
"""

from __future__ import annotations

import io
import re
import time
import zipfile
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from html import unescape
from pathlib import Path

import polars as pl
import pytest
from fastapi.testclient import TestClient

from rwa_calc.api import run_index
from rwa_calc.api.models import CalculationResponse, SummaryStatistics
from rwa_calc.api.rest import get_run, register_run_with_id
from rwa_calc.ui.app.calculator_state import STATE_DIR_ENV_VAR
from rwa_calc.ui.app.main import create_app
from tests.fixtures.api_validation.build_mandatory_only import write_mandatory_minimum
from tests.fixtures.recon_ledger import with_reporting_ledger

# =============================================================================
# Helpers
# =============================================================================


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 60.0) -> dict:
    """Poll the job-status endpoint until the run leaves the 'running' state."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = client.get(f"/jobs/{job_id}").json()
        if status["status"] != "running":
            return status
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish within {timeout}s")


def _run_to_completion(client: TestClient, data_dir: str) -> str:
    """Dispatch a calculation and return its run_id once the job finishes."""
    resp = client.post(
        "/calculate",
        data={"data_path": data_dir, "reporting_date": "2025-01-01"},
        follow_redirects=False,
    )
    run_id = resp.headers["location"].rsplit("/", 1)[1]
    _wait_for_job(client, run_id)
    return run_id


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture(autouse=True)
def _isolated_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect the calculator last-run state file into tmp so ~/.rwa_calc is untouched.

    Per test even though the app is module-scoped: ``calculator_state`` resolves
    the env var on every read and write, so each test's form pre-fill starts
    from an absent state file. The run-index persistence home is the one thing
    bound at ``create_app`` time — see ``_module_state_home``.
    """
    monkeypatch.setenv(STATE_DIR_ENV_VAR, str(tmp_path / "state"))


@pytest.fixture(scope="module")
def _module_state_home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """The state home the module-scoped app binds its run-index persistence to.

    Its own mktemp directory, never inside ``data_dir``: a run cache landing in
    the data path would change the data's run-index signature. The index is
    emptied when the module finishes so the next module starts cold.
    """
    env = pytest.MonkeyPatch()
    env.setenv(STATE_DIR_ENV_VAR, str(tmp_path_factory.mktemp("ui_state")))
    yield
    env.undo()
    run_index.clear()


@pytest.fixture(scope="module")
def client(_module_state_home: None) -> TestClient:
    """The UI app, built once per module.

    ``create_app`` holds no per-test state: the run / job / template-bundle /
    export-outcome registries are module-level in ``rwa_calc.api.rest``,
    ``ui.app.progress`` and ``ui.app.main``, ``attach_progress_handler`` is
    idempotent, and the only thing bound at construction is the run-index
    persistence home. base_url uses a loopback host so the app's
    TrustedHostMiddleware (which only answers to localhost / 127.0.0.1) accepts
    the default test requests.
    """
    return TestClient(create_app(), base_url="http://localhost")


@pytest.fixture
def cold_client(
    _isolated_state_dir: None, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[TestClient]:
    """A fresh app over an EMPTY run index — the per-test setup every test once
    had, kept for the tests that assert what the index holds after their own run.

    ``create_app`` binds persistence to this test's own state dir (the autouse
    env). ``run_index.clear()`` also switches persistence off, so on the way out
    the module app is handed a NEW, empty persistence home: an empty index with
    persistence on, the state every test started from before. (Re-binding the
    module's original home would instead reload its persisted entries and sweep
    any run cache they no longer reference — the shared ``warm_run_id``'s, once
    the index cap had evicted it.)
    """
    run_index.clear()
    yield TestClient(create_app(), base_url="http://localhost")
    run_index.clear()
    run_index.configure_persistence(tmp_path_factory.mktemp("ui_state"))


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Mandatory-minimum SA dataset written once per module; returns the path string.

    Read-only by contract: no test writes into it (the on-disk data every later
    test reads, and its run-index signature, would both move). Its own mktemp
    directory, a sibling of every state home, so no run cache can land inside it.
    """
    root = tmp_path_factory.mktemp("ui_data")
    write_mandatory_minimum(root)
    return str(root)


@pytest.fixture(scope="module")
def warm_run_id(client: TestClient, data_dir: str) -> str:
    """One standardised calculation over ``data_dir``, dispatched through the
    form and run to completion once per module.

    Shared by every test whose ACT only reads a finished run: the results page,
    the template viewer and its lineage drill-down, the download buttons, the
    save-to-folder re-export and the SSE replay. The run lives in the process
    registries (``rest._RUNS`` / ``progress._JOBS``) and its template bundles
    are cached per run_id, so the pipeline and the COREP / Pillar 3 generation
    run once for the module. A save-to-folder writes only to the test's own
    output folder and records nothing against the run. Tests whose act IS the
    dispatch, or that assert what the run index holds afterwards, run their own.
    """
    return _run_to_completion(client, data_dir)


# =============================================================================
# Tests
# =============================================================================


def test_static_pages_render(client: TestClient) -> None:
    for path in ("/", "/calculator", "/comparison"):
        assert client.get(path).status_code == 200, path


def test_calculate_dispatches_job_then_results_become_available(
    client: TestClient, data_dir: str
) -> None:
    # Act — POST dispatches a background job and redirects to the stepper page
    resp = client.post(
        "/calculate",
        data={
            "data_path": data_dir,
            "framework": "CRR",
            "reporting_date": "2025-01-01",
            "permission_mode": "standardised",
            "data_format": "parquet",
        },
        follow_redirects=False,
    )

    # Assert — 303 to /calculating/{job_id}, and the stepper page renders
    assert resp.status_code == 303
    location = resp.headers["location"]
    assert location.startswith("/calculating/")
    job_id = location.rsplit("/", 1)[1]

    pending = client.get(location)
    assert pending.status_code == 200
    assert "Calculating" in pending.text
    assert 'data-stage="calculators"' in pending.text
    assert "/static/calculating.js" in pending.text
    # No output folder was given, so there is no trailing "Create exports" step.
    assert 'data-stage="write_exports"' not in pending.text

    # The job finishes in the background; results are served under the job_id
    status = _wait_for_job(client, job_id)
    assert status["status"] == "done"
    assert status["total_stages"] == 11

    results = client.get(f"/results/{job_id}")
    assert results.status_code == 200
    assert "Total RWA" in results.text
    assert '<svg class="chart"' in results.text
    assert "exposure_reference" in results.text


def test_results_page_splits_rwa_by_class_by_method(client: TestClient, warm_run_id: str) -> None:
    # Arrange — the module's completed standardised calculation
    job_id = warm_run_id

    # Act
    page = client.get(f"/results/{job_id}").text

    # Assert — BOTH the RWA-by-class and EAD-by-class panels are split into
    # methodology subsections; the mandatory-minimum dataset is standardised, so
    # each renders a STD subsection (>=2 method-subtitles: one per panel).
    assert "RWA by exposure class" in page
    assert "EAD by exposure class" in page
    assert page.count('class="method-subtitle"') >= 2
    assert ">STD<" in page


def test_results_page_links_the_template_viewer(client: TestClient, warm_run_id: str) -> None:
    # Arrange — the module's completed calculation
    job_id = warm_run_id

    # Act
    page = client.get(f"/results/{job_id}").text

    # Assert — the viewer is reachable from the run, not just by URL surgery.
    assert f"/results/{job_id}/templates" in page


def test_template_viewer_renders_cells_keyed_for_drilldown(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange — the module's completed calculation
    job_id = warm_run_id

    # Act — C 07.00, corporate sheet (the SA corporate loan's sheet)
    page = client.get(
        f"/results/{job_id}/templates",
        params={"template": "c07_00", "sheet": "corporate"},
    )

    # Assert — every value cell carries its full cell key (template, sheet, row,
    # col). This is the address the lineage drill-down attaches to; it must not
    # regress into an anonymous grid.
    assert page.status_code == 200
    html = page.text
    assert "C 07.00" in html
    cell = re.search(
        r'data-template="c07_00"\s+data-sheet="corporate"\s+'
        r'data-row="0010"\s+data-col="0220">(.*?)</td>',
        html,
        re.S,
    )
    assert cell is not None, "C 07.00 row 0010 / col 0220 is not addressable by its cell key"
    assert re.sub(r"<[^>]+>", "", cell.group(1)).strip(), "the keyed RWEA cell rendered empty"


def test_template_viewer_uses_the_full_width_with_frozen_row_labels(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange — the module's completed calculation
    job_id = warm_run_id

    # Act
    html = client.get(
        f"/results/{job_id}/templates",
        params={"template": "c07_00", "sheet": "corporate"},
    ).text

    # Assert — a 28-column return is unreadable in a 1100px reading measure, and
    # unusable if scrolling right loses the row labels. Both must hold together.
    assert 'class="container container--wide"' in html
    assert 'class="grid-wrap"' in html
    assert html.count("rowhead-ref") > 30  # every row's label cell is frozen
    assert html.count("rowhead-name") > 30
    assert "28 columns" in html  # the width is stated, so it is not a surprise


def test_template_viewer_distinguishes_null_from_reported_zero(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange — the module's completed calculation
    job_id = warm_run_id

    # Act
    html = client.get(
        f"/results/{job_id}/templates",
        params={"template": "c07_00", "sheet": "corporate"},
    ).text

    # Assert — an empty/not-reported cell is marked null and rendered with the
    # null glyph; a reported 0.0 is not. Conflating the two misstates the return.
    assert "is-null" in html
    assert "—" in html
    assert ">0<" in html


def test_clicking_a_template_cell_opens_its_lineage(client: TestClient, warm_run_id: str) -> None:
    # Arrange — the module's completed calculation
    job_id = warm_run_id

    # Act — follow the C 07.00 RWEA cell's own link, exactly as a user would
    grid = client.get(
        f"/results/{job_id}/templates",
        params={"template": "c07_00", "sheet": "corporate"},
    ).text
    assert "Click any cell" in grid
    match = re.search(r'data-row="0010"\s+data-col="0220">.*?href="([^"]+)"', grid, re.S)
    assert match is not None, "the RWEA cell is not a drill-down link"
    page = client.get(unescape(match.group(1)))

    # Assert — the journey lands on the cell's lineage: what it means, and the
    # exposure legs that produced it.
    assert page.status_code == 200
    html = page.text
    assert "Cell lineage" in html
    assert "Sum of rwa_final" in html  # the metric
    assert "aggregator_exit" in html  # the basis
    assert "Contributing exposure legs" in html
    assert "reporting_leg_role" in html  # a contributor is a LEG
    assert "reconcile" in html  # legs tie back to the reported figure


def test_uninstrumented_templates_offer_no_dead_drilldown_links(
    client: TestClient, warm_run_id: str
) -> None:
    # Arrange
    job_id = warm_run_id

    # Act — C 02.00 has no lineage (its cells are not spec-backed): the pre-pass
    # kernel-plus-thin-shell hybrid exposes no TemplateSpec. (R27a instrumented
    # the prior example C 34.01.)
    grid = client.get(f"/results/{job_id}/templates", params={"template": "c_02_00"}).text
    dead = client.get(
        f"/results/{job_id}/lineage",
        params={"template": "c_02_00", "row": "0010", "col": "0010"},
    )

    # Assert — a cell is only offered as a link where there is a truthful answer;
    # asking anyway is a clean 404, never a re-derived guess.
    assert "cell-link" not in grid
    assert dead.status_code == 404


def test_results_page_links_the_filing_page(client: TestClient, warm_run_id: str) -> None:
    # Act
    page = client.get(f"/results/{warm_run_id}").text

    # Assert
    assert f"/results/{warm_run_id}/filing" in page


def test_filing_page_asks_for_the_entity_before_it_checks_anything(
    client: TestClient, warm_run_id: str
) -> None:
    # Act
    resp = client.get(f"/results/{warm_run_id}/filing")

    # Assert — the form, and no verdict.
    assert resp.status_code == 200
    assert 'name="entity_identifier"' in resp.text
    assert 'id="filing-verdict"' not in resp.text


def test_filing_page_asks_a_crr_run_for_its_consolidation_basis(
    client: TestClient, tmp_path: Path
) -> None:
    """The basis chooses COREP_OF_IND or COREP_OF_CON: the form offers it, and the page
    explains — it does not error — when the request carries none."""
    # Arrange
    _seed_irb_run(
        "ui-filing-crr", date(2026, 3, 31), firb_rwa=1.0, airb_rwa=1.0, results_dir=tmp_path
    )

    # Act
    resp = client.get("/results/ui-filing-crr/filing?entity_identifier=5493001KJTIIGC8Y1R12")

    # Assert
    assert resp.status_code == 200
    assert 'name="consolidation_basis"' in resp.text
    assert 'id="filing-problem"' in resp.text and "individual or consolidated" in resp.text
    assert "/api/filing/package" not in resp.text


def test_filing_page_checks_a_crr_run_on_the_eba_module_of_the_chosen_basis(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange
    _seed_irb_run(
        "ui-filing-crr-ind", date(2026, 3, 31), firb_rwa=1.0, airb_rwa=1.0, results_dir=tmp_path
    )

    # Act
    resp = client.get(
        "/results/ui-filing-crr-ind/filing?entity_identifier=5493001KJTIIGC8Y1R12"
        "&consolidation_basis=individual"
    )

    # Assert — the verdict is the EBA module's, and the basis is kept on the form.
    assert resp.status_code == 200
    assert 'id="filing-verdict"' in resp.text and "COREP_OF_IND" in resp.text
    assert '<option value="individual" selected>' in resp.text


def test_filing_page_shows_the_verdict_and_only_the_downloads_it_allows(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — a Basel 3.1 run; whatever stands in its way is the page's to say.
    _seed_irb_run(
        "ui-filing-b31",
        date(2027, 3, 31),
        firb_rwa=400_000.0,
        airb_rwa=300_000.0,
        results_dir=tmp_path,
        framework="BASEL_3_1",
    )
    lei = "5493001KJTIIGC8Y1R12"

    # Act
    resp = client.get(f"/results/ui-filing-b31/filing?entity_identifier={lei}")
    status = client.get(f"/api/filing/status?run_id=ui-filing-b31&entity_identifier={lei}").json()

    # Assert — the page states the API's own verdict.
    assert resp.status_code == 200
    blocked_by = status["blocked_by"] or ""
    assert f'id="filing-verdict" data-blocked-by="{blocked_by}"' in resp.text
    assert f'id="filing-unplaced">{status["unplaced_figures"]}<' in resp.text
    # A plain package link exists only for a return nothing blocks.
    plain = f'/api/filing/package?run_id=ui-filing-b31&amp;entity_identifier={lei}"'
    assert (plain in resp.text) is (status["blocked_by"] is None)
    if status["blocked_by"] is not None:
        assert "allow_incomplete=true" in resp.text or 'id="filing-no-download"' in resp.text


#: The FCA register scheme, as the BoE XBRL Filing Manual v1.0.1 rule 2.8(a)
#: spells it, and the same URL-encoded for a query string.
FRN_URI = "http://www.fca.org.uk/register"
FRN_QUERY = "http%3A%2F%2Fwww.fca.org.uk%2Fregister"


def _seed_b31_filing_run(run_id: str, results_dir: Path) -> None:
    _seed_irb_run(
        run_id,
        date(2027, 3, 31),
        firb_rwa=400_000.0,
        airb_rwa=300_000.0,
        results_dir=results_dir,
        framework="BASEL_3_1",
    )


def _header_findings(payload: dict) -> list[tuple[str, str]]:
    """The STR008 findings of a ``/filing/status`` payload, as (code, subject)."""
    findings = (payload["validation"] or {}).get("findings", ())
    return [(f["code"], f["subject"]) for f in findings if f["code"] == "STR008"]


def test_filing_page_offers_the_frn_scheme_and_keeps_the_one_chosen(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange
    _seed_b31_filing_run("ui-filing-frn-form", tmp_path)

    # Act
    resp = client.get(
        f"/results/ui-filing-frn-form/filing?entity_identifier=123456&entity_scheme={FRN_QUERY}"
    )

    # Assert — offered, kept on the form, and the verdict reached.
    assert resp.status_code == 200
    assert 'name="entity_scheme"' in resp.text
    assert f'<option value="{FRN_URI}" selected>' in resp.text
    assert 'id="filing-verdict"' in resp.text


def test_an_frn_is_checked_under_the_fca_register_scheme_not_as_an_lei(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — asked with every override, so the return is validated whatever
    # else stands in its way.
    _seed_b31_filing_run("ui-filing-frn-status", tmp_path)
    base = (
        "/api/filing/status?run_id=ui-filing-frn-status&entity_identifier=123456"
        "&allow_incomplete=true&allow_rule_breaks=true"
    )

    # Act
    as_lei = client.get(base).json()
    as_frn = client.get(f"{base}&entity_scheme={FRN_QUERY}").json()

    # Assert — the scheme reached the check: an LEI that is not one, an FRN that is.
    assert as_lei["validation"] is not None and as_frn["validation"] is not None
    assert _header_findings(as_lei) == [("STR008", "entity_identifier")]
    assert _header_findings(as_frn) == []


def test_the_filing_package_names_the_entity_under_the_scheme_asked_for(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange
    _seed_b31_filing_run("ui-filing-frn-package", tmp_path)

    # Act
    resp = client.get(
        "/api/filing/package?run_id=ui-filing-frn-package&entity_identifier=123456"
        f"&entity_scheme={FRN_QUERY}&allow_incomplete=true&allow_rule_breaks=true"
    )

    # Assert
    assert resp.status_code == 200, resp.text
    with zipfile.ZipFile(io.BytesIO(resp.content)) as package:
        (instance,) = [name for name in package.namelist() if name.endswith(".xbrl")]
        text = package.read(instance).decode()
    identifiers = set(re.findall(r"<xbrli:identifier [^>]*>[^<]*<", text))
    assert identifiers == {f'<xbrli:identifier scheme="{FRN_URI}">123456<'}


def test_filing_page_refuses_a_scheme_it_does_not_offer(client: TestClient, tmp_path: Path) -> None:
    # Arrange
    _seed_b31_filing_run("ui-filing-bad-scheme", tmp_path)

    # Act — the register with https, which the gateway rejects.
    resp = client.get(
        "/results/ui-filing-bad-scheme/filing?entity_identifier=123456"
        "&entity_scheme=https%3A%2F%2Fwww.fca.org.uk%2Fregister"
    )

    # Assert
    assert resp.status_code == 200
    assert 'id="filing-problem"' in resp.text
    assert "is not an identifier scheme" in unescape(resp.text)
    assert 'id="filing-verdict"' not in resp.text


def test_filing_page_unknown_run_is_not_found(client: TestClient) -> None:
    # Act
    resp = client.get("/results/does-not-exist/filing?entity_identifier=X")

    # Assert
    assert resp.status_code == 404


def test_template_viewer_unknown_run_is_not_found(client: TestClient) -> None:
    # Act
    resp = client.get("/results/does-not-exist/templates")

    # Assert
    assert resp.status_code == 404


# =============================================================================
# Templates page — prior_run_id (CR8 comparative period)
# =============================================================================


def _seed_irb_run(
    run_id: str,
    reporting_date: date,
    *,
    firb_rwa: float,
    airb_rwa: float,
    results_dir: Path,
    framework: str = "CRR",
) -> None:
    """Register a synthetic IRB-only run so CR8's opening/closing sum has data.

    Bypasses the pipeline: a hand-written results parquet plus a directly
    constructed CalculationResponse, registered straight into the shared REST
    run registry the UI reads through ``get_run`` / ``get_template_bundles``
    (mirrors the twin helper in test_rest_api.py). ``with_reporting_ledger``
    seals the frame to the shape the other Pillar 3 templates (OV1 etc.)
    require, matching the production aggregator-exit contract.
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    results_path = results_dir / "results.parquet"
    with_reporting_ledger(
        pl.LazyFrame(
            {
                "exposure_reference": ["EXP-FIRB", "EXP-AIRB"],
                "approach_applied": ["foundation_irb", "advanced_irb"],
                "ead_final": [1_000_000.0, 1_000_000.0],
                "rwa_final": [firb_rwa, airb_rwa],
            }
        )
    ).collect().write_parquet(results_path)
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


def _cr8_opening_cell(html: str) -> str:
    """Strip-tag text of the CR8 row-1 / col-a cell from a rendered templates page."""
    match = re.search(
        r'data-template="cr8"\s+data-sheet=""\s+data-row="1"\s+data-col="a">(.*?)</td>',
        html,
        re.S,
    )
    assert match is not None, "CR8 row 1 / col a is not on the rendered page"
    return re.sub(r"<[^>]+>", "", match.group(1)).strip()


def test_templates_page_prior_run_id_populates_cr8_opening_cell(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — prior period IRB RWA sums to 1,000,000.
    _seed_irb_run(
        "ui-prior-cr8",
        date(2024, 12, 31),
        firb_rwa=600_000.0,
        airb_rwa=400_000.0,
        results_dir=tmp_path / "prior",
    )
    _seed_irb_run(
        "ui-current-cr8",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "current",
    )

    # Act
    resp = client.get(
        "/results/ui-current-cr8/templates",
        params={"template": "cr8", "prior_run_id": "ui-prior-cr8"},
    )

    # Assert
    assert resp.status_code == 200
    assert _cr8_opening_cell(resp.text) == "1,000,000"


def test_templates_page_without_prior_run_id_cr8_opening_cell_is_null(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange
    _seed_irb_run(
        "ui-current-cr8-solo",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "solo",
    )

    # Act — no prior_run_id at all
    resp = client.get("/results/ui-current-cr8-solo/templates", params={"template": "cr8"})

    # Assert — unchanged behaviour: CR8's opening row stays null.
    assert resp.status_code == 200
    assert _cr8_opening_cell(resp.text) == "—"


def test_cr8_prior_period_cell_refuses_lineage_instead_of_contradicting_the_report(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — a comparative-period report: prior IRB RWA sums to 1,000,000.
    _seed_irb_run(
        "ui-prior-cr8-lin",
        date(2024, 12, 31),
        firb_rwa=600_000.0,
        airb_rwa=400_000.0,
        results_dir=tmp_path / "prior",
    )
    _seed_irb_run(
        "ui-current-cr8-lin",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "current",
    )

    # The templates page (WITH the prior period) shows a real opening figure...
    page = client.get(
        "/results/ui-current-cr8-lin/templates",
        params={"template": "cr8", "prior_run_id": "ui-prior-cr8-lin"},
    )
    assert page.status_code == 200
    assert _cr8_opening_cell(page.text) == "1,000,000"

    # ...but the drill-down runs on the current-period ledger only. Rather than a
    # panel showing a null that contradicts the 1,000,000 on screen, the opening
    # (row 1, PriorPeriod) and residual (row 8) cells get a DISTINCT refusal.
    for prior_row in ("1", "8"):
        refused = client.get(
            "/results/ui-current-cr8-lin/lineage",
            params={"template": "cr8", "row": prior_row, "col": "a"},
        )
        assert refused.status_code == 404, f"row {prior_row}"
        assert "prior period" in refused.text.lower(), f"row {prior_row}"

    # The closing row (9, current period) still drills down normally.
    closing = client.get(
        "/results/ui-current-cr8-lin/lineage",
        params={"template": "cr8", "row": "9", "col": "a"},
    )
    assert closing.status_code == 200
    assert "Cell lineage" in closing.text


def test_templates_page_cache_key_separates_prior_run_id(
    client: TestClient, tmp_path: Path
) -> None:
    """A bundle generated WITH a prior period must not be served for a request
    without one, and vice versa — the bundle cache is keyed on both ids."""
    # Arrange
    _seed_irb_run(
        "ui-prior-cache",
        date(2024, 12, 31),
        firb_rwa=600_000.0,
        airb_rwa=400_000.0,
        results_dir=tmp_path / "prior_cache",
    )
    _seed_irb_run(
        "ui-current-cache",
        date(2025, 1, 1),
        firb_rwa=720_000.0,
        airb_rwa=430_000.0,
        results_dir=tmp_path / "current_cache",
    )

    # Act — request WITHOUT a prior period first, so a run_id-only cache key
    # would poison the second (with-prior) request with the null bundle.
    without_prior = client.get("/results/ui-current-cache/templates", params={"template": "cr8"})
    with_prior = client.get(
        "/results/ui-current-cache/templates",
        params={"template": "cr8", "prior_run_id": "ui-prior-cache"},
    )

    # Assert — each request gets its own correctly-generated bundle.
    assert _cr8_opening_cell(without_prior.text) == "—"
    assert _cr8_opening_cell(with_prior.text) == "1,000,000"


def test_templates_page_unknown_prior_run_id_is_404(client: TestClient, tmp_path: Path) -> None:
    # Arrange
    _seed_irb_run(
        "ui-current-404",
        date(2025, 1, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "ui404",
    )

    # Act
    resp = client.get(
        "/results/ui-current-404/templates", params={"prior_run_id": "does-not-exist"}
    )

    # Assert
    assert resp.status_code == 404


def test_templates_page_prior_run_id_mismatched_framework_is_422(
    client: TestClient, tmp_path: Path
) -> None:
    # Arrange — the prior run targets a different framework than the current run.
    _seed_irb_run(
        "ui-prior-fw",
        date(2024, 1, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "ui_prior_fw",
        framework="BASEL_3_1",
    )
    _seed_irb_run(
        "ui-current-fw",
        date(2025, 1, 1),
        firb_rwa=1.0,
        airb_rwa=1.0,
        results_dir=tmp_path / "ui_current_fw",
        framework="CRR",
    )

    # Act
    resp = client.get("/results/ui-current-fw/templates", params={"prior_run_id": "ui-prior-fw"})

    # Assert
    assert resp.status_code == 422
    assert "framework" in resp.json()["detail"]


def test_results_page_offers_download_buttons(client: TestClient, warm_run_id: str) -> None:
    # Arrange — the module's completed calculation
    job_id = warm_run_id

    # Act
    page = client.get(f"/results/{job_id}").text

    # Assert — the dependency-free formats are offered as real download links to
    # the existing export endpoint (not just inert REST-API text).
    assert f"/api/export/parquet?run_id={job_id}" in page
    assert f"/api/export/csv?run_id={job_id}" in page
    # The Pillar III disclosure export is offered alongside COREP (label always
    # present; the link itself is gated on xlsxwriter being installed).
    assert "Pillar III" in page


def test_save_to_folder_writes_both_parquet_and_csv_with_data(
    client: TestClient, warm_run_id: str, tmp_path: Path
) -> None:
    # Arrange
    run_id = warm_run_id
    out = tmp_path / "exports"
    out.mkdir()

    # Act — request BOTH formats; the full result set has nested columns.
    resp = client.post(
        f"/results/{run_id}/save",
        data={"output_folder": str(out), "output_formats": ["parquet", "csv"]},
    )

    # Assert — both formats land in the run-stamped subfolder, and the CSV is not
    # the old blank file: nested columns are JSON-encoded so it carries data.
    assert resp.status_code == 200
    subdir = out / f"rwa_export_{run_id}"
    assert (subdir / "results.parquet").exists()
    csv_path = subdir / "results.csv"
    assert csv_path.exists()
    assert csv_path.stat().st_size > 0
    assert (subdir / "summary_by_class.csv").exists()


def test_calculate_with_output_folder_writes_files(
    client: TestClient, data_dir: str, tmp_path: Path
) -> None:
    # Arrange
    out = tmp_path / "calc_out"
    out.mkdir()

    # Act — request an output folder up front; the worker writes after the run.
    resp = client.post(
        "/calculate",
        data={
            "data_path": data_dir,
            "reporting_date": "2025-01-01",
            "output_folder": str(out),
            "output_formats": ["parquet"],
        },
        follow_redirects=False,
    )
    location = resp.headers["location"]
    run_id = location.rsplit("/", 1)[1]
    # The stepper shows a trailing "Create exports" step for an export-writing run.
    stepper = client.get(location).text
    assert 'data-stage="write_exports"' in stepper
    assert "Create exports" in stepper
    status = _wait_for_job(client, run_id)

    # Assert — file on disk, stage count unchanged (the export write is a synthetic
    # tail step, not a registry stage), and the results page reports what was written.
    assert status["status"] == "done"
    assert status["total_stages"] == 11
    # The trailing export step is ticked off once the files are written.
    assert "write_exports" in status["completed"]
    assert (out / f"rwa_export_{run_id}" / "results.parquet").exists()
    assert "Wrote" in client.get(f"/results/{run_id}").text


def test_calculator_prefills_last_output_folder(
    client: TestClient, data_dir: str, tmp_path: Path
) -> None:
    out = tmp_path / "remember_out"
    out.mkdir()
    resp = client.post(
        "/calculate",
        data={
            "data_path": data_dir,
            "reporting_date": "2025-01-01",
            "output_folder": str(out),
            "output_formats": ["parquet"],
        },
        follow_redirects=False,
    )
    _wait_for_job(client, resp.headers["location"].rsplit("/", 1)[1])

    # The next calculator render remembers the chosen folder.
    assert str(out) in client.get("/calculator").text


def test_calculate_invalid_output_folder_rerenders_form(client: TestClient, data_dir: str) -> None:
    resp = client.post(
        "/calculate",
        data={
            "data_path": data_dir,
            "reporting_date": "2025-01-01",
            "permission_mode": "irb",
            "output_folder": "relative/out",
            "output_formats": ["parquet"],
        },
    )

    assert resp.status_code == 400
    assert "absolute" in resp.text.lower()
    assert 'value="irb" selected' in resp.text  # the chosen mode survives the bounce
    assert 'value="relative/out"' in resp.text  # the typed folder is echoed back


def test_save_to_folder_csv_carries_data_despite_nested_columns(
    client: TestClient, warm_run_id: str, tmp_path: Path
) -> None:
    # The full result set has nested columns CSV cannot natively hold; they are
    # JSON-encoded so the CSV carries data instead of being written blank.
    run_id = warm_run_id
    out = tmp_path / "exports_csv"
    out.mkdir()

    resp = client.post(
        f"/results/{run_id}/save",
        data={"output_folder": str(out), "output_formats": ["csv"]},
    )

    assert resp.status_code == 200
    csv_path = out / f"rwa_export_{run_id}" / "results.csv"
    assert csv_path.exists()
    assert csv_path.stat().st_size > 0
    assert "could not export" not in resp.text


def test_save_to_folder_unknown_run_is_404(client: TestClient, tmp_path: Path) -> None:
    resp = client.post(
        "/results/does-not-exist/save",
        data={"output_folder": str(tmp_path), "output_formats": ["parquet"]},
    )
    assert resp.status_code == 404


def test_save_to_folder_refuses_a_run_id_that_is_not_a_minted_uuid(
    client: TestClient, warm_run_id: str, tmp_path: Path
) -> None:
    """The URL's run id never becomes part of an export path, even for a registered run.

    Every id the app mints is ``uuid4().hex``; the export subfolder is stamped
    from that value re-rendered, never from the URL text (SonarCloud
    pythonsecurity:S6549). So a run held under any other id — which no code path
    mints — is refused rather than given a folder named after the request.
    """
    # Arrange — the warm run's response, registered under an id the app never mints.
    response = get_run(warm_run_id)
    assert response is not None
    register_run_with_id("registered-but-not-a-uuid", response)

    # Act
    resp = client.post(
        "/results/registered-but-not-a-uuid/save",
        data={"output_folder": str(tmp_path), "output_formats": ["parquet"]},
    )

    # Assert
    assert resp.status_code == 404
    assert list(tmp_path.iterdir()) == []


def test_save_to_folder_invalid_folder_is_400(client: TestClient, warm_run_id: str) -> None:
    run_id = warm_run_id
    resp = client.post(
        f"/results/{run_id}/save",
        data={"output_folder": "relative/out", "output_formats": ["parquet"]},
    )
    assert resp.status_code == 400


def test_progress_stream_replays_stages_and_completes(client: TestClient, warm_run_id: str) -> None:
    # Arrange — the module's finished job
    job_id = warm_run_id

    # Act — connecting after completion replays every stage, sends the terminal
    # event, and closes the stream (so the read does not hang)
    stream = client.get(f"/jobs/{job_id}/events")

    # Assert
    assert stream.status_code == 200
    assert "text/event-stream" in stream.headers["content-type"]
    assert "event: stage" in stream.text
    assert "event: done" in stream.text
    assert "calculators" in stream.text


def test_unknown_job_status_is_404(client: TestClient) -> None:
    assert client.get("/jobs/does-not-exist").status_code == 404


def test_unknown_calculating_page_is_404(client: TestClient) -> None:
    assert client.get("/calculating/does-not-exist").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/public-files-sw.js?v=2",
        "/results/public-files-sw.js?v=2",
        "/calculator/public-files-sw.js?v=2",
        "/a/b/public-files-sw.js",
    ],
)
def test_stale_marimo_service_worker_is_tombstoned(client: TestClient, path: str) -> None:
    # The old Marimo UI registered "./public-files-sw.js" relative to the open
    # page, leaving stale registrations at the root AND nested scopes that
    # re-fetch the worker on every navigation. We serve a self-unregistering
    # worker at every such path instead of 404ing (nested paths must not be
    # swallowed by the /results/{run_id}, /calculating/{job_id}, … routes).
    resp = client.get(path)

    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]
    assert "self.registration.unregister()" in resp.text


def test_comparison_renders_executive_summary(client: TestClient, data_dir: str) -> None:
    # Act
    resp = client.post(
        "/comparison",
        data={
            "data_path": data_dir,
            "reporting_date": "2027-06-30",
            "permission_mode": "standardised",
            "data_format": "parquet",
        },
    )

    # Assert
    assert resp.status_code == 200
    assert "Executive summary" in resp.text
    assert "Comparison failed" not in resp.text
    # The by-class delta is also split by methodology (CRR vs B31); the all-SA
    # dataset renders the STD subsection under the class×method panel.
    assert "RWA by exposure class &amp; methodology" in resp.text
    assert 'class="method-subtitle"' in resp.text
    # The comparison is cached and its download buttons are wired to the export API.
    assert "Download comparison" in resp.text
    assert "/api/comparison/export/csv?comparison_id=" in resp.text
    assert "/api/comparison/export/parquet?comparison_id=" in resp.text


def test_invalid_path_rerenders_form_with_error(client: TestClient) -> None:
    # Act
    resp = client.post(
        "/calculate",
        data={"data_path": "/no/such/dir", "reporting_date": "2025-01-01"},
    )

    # Assert
    assert resp.status_code == 400
    assert "invalid" in resp.text.lower()


def test_unknown_run_id_is_404(client: TestClient) -> None:
    assert client.get("/results/does-not-exist").status_code == 404


def test_invalid_host_header_is_rejected(client: TestClient) -> None:
    # A rebound DNS name (evil.com -> 127.0.0.1) must not pass the host allowlist.
    resp = client.get("/", headers={"host": "evil.example.com"})
    assert resp.status_code == 400


def test_cross_origin_calculate_is_rejected(client: TestClient, data_dir: str) -> None:
    # A form POST is a CORS "simple request"; a page on another origin must not be
    # able to silently drive the disk-writing calculate route.
    resp = client.post(
        "/calculate",
        data={"data_path": data_dir, "reporting_date": "2025-01-01"},
        headers={"Origin": "http://evil.example.com"},
        follow_redirects=False,
    )
    assert resp.status_code == 400


def test_rest_api_and_tokens_served_from_same_app(client: TestClient) -> None:
    assert client.get("/api/frameworks").status_code == 200
    css = client.get("/static/tokens.css")
    assert css.status_code == 200
    assert "--oah-orange" in css.text


def test_landing_hosts_bear_constellation(client: TestClient) -> None:
    # Arrange / Act
    page = client.get("/").text
    js = client.get("/static/bear-constellation.js")

    # Assert — the landing page wires up the animated background and the
    # vendored script is served from the same app.
    assert 'class="constellation-bg"' in page
    assert "/static/bear-constellation.js" in page
    assert js.status_code == 200
    assert "URSA POLARIS" in js.text


# =============================================================================
# Calculation reuse — calculator banner + comparison seeding
# =============================================================================


def test_calculator_offers_results_link_when_identical_run_exists(
    cold_client: TestClient, data_dir: str
) -> None:
    # A fresh form (fresh app, empty run index) offers nothing.
    assert "already ran at" not in cold_client.get("/calculator").text

    # Arrange — run a calculation via the form (the worker saves the form state
    # and seeds the run index).
    posted = cold_client.post(
        "/calculate",
        data={
            "data_path": data_dir,
            "framework": "CRR",
            "reporting_date": "2025-01-01",
            "permission_mode": "standardised",
            "data_format": "parquet",
        },
        follow_redirects=False,
    )
    assert posted.status_code == 303
    job_id = posted.headers["location"].rsplit("/", 1)[1]
    assert _wait_for_job(cold_client, job_id)["status"] == "done"

    # Act — reopen the calculator (pre-filled with the same values).
    form = cold_client.get("/calculator")

    # Assert — a non-blocking banner links straight to the existing results.
    assert "already ran at" in form.text
    assert f"/results/{job_id}" in form.text


def test_comparison_seeds_run_index_for_both_frameworks(
    cold_client: TestClient, data_dir: str
) -> None:
    # Act — a comparison runs both frameworks over one dataset (empty index first,
    # so a hit below can only be the comparison's own seeding).
    resp = cold_client.post(
        "/comparison",
        data={
            "data_path": data_dir,
            "reporting_date": "2025-01-01",
            "permission_mode": "standardised",
            "data_format": "parquet",
        },
    )
    assert resp.status_code == 200

    # Assert — both embedded runs are reusable (e.g. by a reconciliation) and
    # registered for the results endpoints.
    for framework in ("CRR", "BASEL_3_1"):
        fingerprint = run_index.compute_fingerprint(
            data_path=data_dir,
            framework=framework,
            reporting_date=date(2025, 1, 1),
            permission_mode="standardised",
            data_format="parquet",
        )
        hit = run_index.find_reusable(fingerprint)
        assert hit is not None, framework
        assert get_run(hit.run_id) is not None, framework
