"""
Golden gate: the IRB class-and-PD-band portfolio (the C 08.xx sheet and row axes).

Pipeline position:
    reporting_irb_classes_portfolio -> PipelineOrchestrator -> COREP + Pillar 3
        -> frozen goldens (structure-exact + float rtol)

Why this exists: the rich portfolio's IRB book is three exposures, so the C 08.xx
family emitted only the ``corporate`` and ``retail_other`` sheets and one PD band
each on C 08.03 / C 08.05. Every published rule scoped to the IRB
central-government, institution, retail-mortgage or QRRE sheet was
NOT_EVALUATED, and so was every PD-range sum-check — those are PARENT/CHILD
identities within one sheet (``{r0070} = {r0080} + {r0090}``), so they need the
whole band group populated on the same class, which a sparse ladder never is.

The assertions below the golden gate are the part that does not move: the sheet
each row lands on, the approach it resolves to per regime, and the PD-band row
groups the sum-checks address. If those go quiet the goldens keep passing while
the coverage they were built to create quietly disappears.

This portfolio surfaced the C 08.03 / C 08.05 row-taxonomy break: the published
rows are NESTED (parent band + child bands, e.g. Basel 3.1 ``r0010`` is the sum
of ``r0015``, ``r0025`` and ``r0030``) while this estate models 17 FLAT bands
with no 0015 / 0025 at all. So ``v09753_m``-``v09760_m`` and
``boe_b0768``-``boe_b0776`` now execute and FAIL rather than silently not
running, and ``boe_b0767`` / ``boe_b0773`` remain structurally unevaluable. That
is the portfolio doing its job — the failures are recorded in
``validation_known_breaks.json``, not tuned away here.

Regenerate with REGEN_REPORTING_GOLDENS=1 only alongside a recorded decision —
never to make a red suite green.

References:
- CRR Art. 147(2)-(5) / PS1/26 Art. 147: IRB exposure classes
- CRR Art. 160(1): the 0.03% PD floor, scoped to corporates and institutions
- PS1/26 Art. 147A(1)(a): the Basel 3.1 Standardised-only sovereign class
- COREP Annex II, C 08.03 / C 08.05: the PD-range row breakdowns
- tests/fixtures/reporting_irb_classes_portfolio.py: the oracle portfolio
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import polars as pl
import pytest
from tests.acceptance.reporting.test_reporting_golden import (
    _GOLDEN_ROOT,
    _REGEN,
    _capture_frames,
    _flatten_bundle,
    _frame_diffs,
    _read_golden,
)
from tests.fixtures.reporting_historical_portfolio import reporting_scope
from tests.fixtures.reporting_irb_classes_portfolio import (
    CORP_MASTERSCALE,
    DRAWN_RRE_DEF,
    DRAWN_RRE_FLOOR,
    DRAWN_RRE_NON_UK,
    IRB_CLASS_EXPECTED_APPROACH,
    IRB_CLASS_EXPECTED_SHEET_B31,
    IRB_CLASS_EXPECTED_SHEET_CRR,
    LN_RRE,
    LN_RRE_DEF,
    LN_RRE_FLOOR,
    LN_RRE_NON_UK,
    build_reporting_irb_classes_bundle,
)

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import PermissionMode
from rwa_calc.engine.pipeline import PipelineOrchestrator
from rwa_calc.reporting.corep.generator import COREPGenerator, COREPTemplateBundle
from rwa_calc.reporting.pillar3.generator import Pillar3Generator
from rwa_calc.rulebook.resolve import resolve

# regime key -> (golden subdir, framework string)
_REGIMES: dict[str, tuple[str, str]] = {
    "crr": ("irb_classes_crr", "CRR"),
    "b31": ("irb_classes_b31", "BASEL_3_1"),
}

_EXPECTED_SHEETS: dict[str, dict[str, str]] = {
    "crr": IRB_CLASS_EXPECTED_SHEET_CRR,
    "b31": IRB_CLASS_EXPECTED_SHEET_B31,
}

#: Index into ``IRB_CLASS_EXPECTED_APPROACH``'s (CRR, Basel 3.1) pairs.
_APPROACH_INDEX: dict[str, int] = {"crr": 0, "b31": 1}

#: The C 08.03 / C 08.05 band groups the published parent/child sum-checks
#: address, and which therefore have to be populated TOGETHER on one sheet for
#: the rule to reach a verdict at all. Keyed by the parent row.
#: ``v09754_m`` {r0070}={r0080}+{r0090}; ``v09755_m`` {r0100}={r0110}+{r0120};
#: ``v09756_m`` {r0130}={r0140}+{r0150}+{r0160}.
_BAND_GROUPS: dict[str, tuple[str, ...]] = {
    "0070": ("0080", "0090"),
    "0100": ("0110", "0120"),
    "0130": ("0140", "0150", "0160"),
}


def _config(regime_key: str) -> CalculationConfig:
    if regime_key == "crr":
        return CalculationConfig.crr(
            reporting_date=date(2025, 12, 31), permission_mode=PermissionMode.IRB
        )
    # enforce_retail_granularity=False, as the rich portfolio does (the production
    # default since RE-04): the optional 0.2%-of-portfolio test is unsatisfiable
    # for a compact oracle, and elected it fails every natural-person row as
    # regulatory retail and the QRRE sheet vanishes.
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 1),
        permission_mode=PermissionMode.IRB,
        enforce_retail_granularity=False,
    )


def _run(regime_key: str) -> tuple[pl.DataFrame, COREPTemplateBundle]:
    """Run the portfolio through one regime; return the results and COREP bundle."""
    framework = _REGIMES[regime_key][1]
    result = PipelineOrchestrator().run_with_data(
        build_reporting_irb_classes_bundle(), _config(regime_key)
    )
    corep = COREPGenerator().generate_from_lazyframe(
        result.results,
        framework=framework,
        reporting_evidence=reporting_scope(_config(regime_key)),
        # As production generates it: OF 02.00 takes OF-ADJ from the run's summary.
        output_floor_summary=result.output_floor_summary,
    )
    return result.results.collect(), corep


def _generate_frames(regime_key: str) -> tuple[dict[str, pl.DataFrame], dict]:
    """Run the portfolio through one regime, flatten both template bundles."""
    framework = _REGIMES[regime_key][1]
    result = PipelineOrchestrator().run_with_data(
        build_reporting_irb_classes_bundle(), _config(regime_key)
    )

    corep = COREPGenerator().generate_from_lazyframe(
        result.results,
        framework=framework,
        reporting_evidence=reporting_scope(_config(regime_key)),
        # As production generates it: OF 02.00 takes OF-ADJ from the run's summary.
        output_floor_summary=result.output_floor_summary,
    )
    pillar3 = Pillar3Generator().generate_from_lazyframe(
        result.results, framework=framework, reporting_evidence=reporting_scope(_config(regime_key))
    )

    corep_frames, corep_meta = _flatten_bundle("corep", corep)
    p3_frames, p3_meta = _flatten_bundle("pillar3", pillar3)
    return {**corep_frames, **p3_frames}, {"corep": corep_meta, "pillar3": p3_meta}


# =============================================================================
# The golden gate
# =============================================================================


@pytest.mark.parametrize("regime_key", list(_REGIMES))
def test_irb_classes_reporting_templates_match_golden(regime_key: str) -> None:
    """Generated templates match the frozen goldens (structure + float rtol).

    Arrange: the IRB class-and-PD-band portfolio + regime config.
    Act:     run pipeline -> generate both bundles -> flatten to per-template frames.
    Assert:  every golden frame is reproduced, the frame set matches exactly, and
             the None/scalar metadata matches.
    """
    subdir = _REGIMES[regime_key][0]
    golden_dir: Path = _GOLDEN_ROOT / subdir

    if _REGEN:
        _capture_frames(golden_dir, *_generate_frames(regime_key))
        pytest.skip(f"REGEN_REPORTING_GOLDENS=1 — captured IRB-class goldens for {regime_key!r}")

    manifest_path = golden_dir / "manifest.json"
    assert manifest_path.exists(), (
        f"No IRB-class reporting goldens for {regime_key!r} at {golden_dir}. Capture them first: "
        "REGEN_REPORTING_GOLDENS=1 uv run pytest "
        "tests/acceptance/reporting/test_reporting_irb_classes_golden.py"
    )

    manifest = json.loads(manifest_path.read_text())
    frames, meta = _generate_frames(regime_key)

    errors: list[str] = []
    expected_keys, actual_keys = set(manifest["frames"]), set(frames)
    if expected_keys != actual_keys:
        if added := sorted(actual_keys - expected_keys):
            errors.append(f"NEW template frames not in golden: {added}")
        if dropped := sorted(expected_keys - actual_keys):
            errors.append(f"MISSING template frames present in golden: {dropped}")
    if manifest["meta"] != meta:
        errors.append(
            f"bundle metadata changed:\n  expected: {manifest['meta']}\n  actual:   {meta}"
        )
    for key in sorted(expected_keys & actual_keys):
        expected_df = _read_golden(golden_dir / f"{key}.ndjson", manifest["frames"][key])
        errors.extend(_frame_diffs(expected_df, frames[key], key))

    assert not errors, "IRB-class reporting golden mismatch ({}):\n{}".format(
        regime_key, "\n".join(errors)
    )


# =============================================================================
# What does not move: the fixture's own contract
# =============================================================================


@pytest.mark.parametrize("regime_key", list(_REGIMES))
def test_every_irb_exposure_class_sheet_is_emitted(regime_key: str) -> None:
    """Every IRB row reaches the C 08.xx sheet its Art. 147 class names.

    Guards the fixture itself. This portfolio's whole purpose is the sheet
    (z-axis) coverage; if a row stopped reaching its class the goldens would
    still pass while the rules scoped to that sheet returned NOT_EVALUATED,
    which is indistinguishable from a pass.

    Arrange: the IRB portfolio under one regime.
    Act:     run the pipeline and generate the COREP bundle.
    Assert:  every intended sheet key is present on C 08.01 / C 08.03 / C 08.05.
    """
    # Arrange / Act
    _results, corep = _run(regime_key)

    # Assert
    expected_sheets = set(_EXPECTED_SHEETS[regime_key].values())
    for template, sheets in (
        ("C 08.01", corep.c08_01),
        ("C 08.03", corep.c08_03),
        *([("C 08.05", corep.c08_05)] if regime_key == "crr" else []),
    ):
        missing = sorted(expected_sheets - set(sheets))
        assert not missing, (
            f"{regime_key}: {template} is missing sheet(s) {missing} — the published "
            "rules scoped to them will report NOT_EVALUATED, not a break"
        )


@pytest.mark.parametrize("regime_key", list(_REGIMES))
def test_every_row_resolves_its_intended_approach(regime_key: str) -> None:
    """Each row routes F-IRB / A-IRB / SA as its class and inputs require.

    The sovereign trio is the regime signal: PS1/26 Art. 147A(1)(a) read with
    Art. 147(3) makes the class Standardised-only, so those rows leave the IRB
    book entirely under Basel 3.1. That is the change itself, not a tolerance.

    Arrange: the IRB portfolio under one regime.
    Act:     run the pipeline.
    Assert:  the sealed approach on each row matches the recorded expectation.
    """
    # Arrange / Act
    results, _corep = _run(regime_key)
    index = _APPROACH_INDEX[regime_key]

    # Assert
    actual = dict(
        results.select("exposure_reference", "reporting_approach_origin").iter_rows()  # type: ignore[arg-type]
    )
    expected = {ref: pair[index] for ref, pair in IRB_CLASS_EXPECTED_APPROACH.items()}
    assert actual == expected, f"{regime_key}: approach routing changed"


@pytest.mark.parametrize("regime_key", list(_REGIMES))
def test_the_pd_band_sum_check_groups_are_populated_together(regime_key: str) -> None:
    """Each parent band and all of its child bands land on ONE C 08.03 sheet.

    This is the property the masterscale exists to create. The published PD-range
    checks are parent/child sums within a single class sheet, and the evaluator
    skips a coordinate whose referenced row is absent — so a group that is only
    partly populated leaves its rule NOT_EVALUATED however many exposures the
    portfolio has. Asserting the groups, not just "some rows exist", is what
    keeps this portfolio's coverage from decaying silently.

    Arrange: the IRB portfolio under one regime.
    Act:     read the emitted C 08.03 row refs per sheet.
    Assert:  some sheet carries each parent band together with every child band.
    """
    # Arrange / Act
    _results, corep = _run(regime_key)
    rows_by_sheet = {
        sheet: set(frame["row_ref"].to_list())
        for sheet, frame in corep.c08_03.items()  # type: ignore[attr-defined]
    }

    # Assert
    for parent, children in _BAND_GROUPS.items():
        group = {parent, *children}
        assert any(group <= rows for rows in rows_by_sheet.values()), (
            f"{regime_key}: no C 08.03 sheet carries the whole band group {sorted(group)} — "
            "the parent/child sum-check written over it cannot be evaluated. "
            f"Emitted: { {k: sorted(v) for k, v in rows_by_sheet.items()} }"
        )


def test_the_masterscale_grades_are_distinct_and_ordered() -> None:
    """The masterscale is a monotonic ladder of distinct PDs.

    A duplicated or out-of-order grade would collapse two bands into one and
    silently break a band group above, which the group assertion would then
    report as an estate defect rather than a fixture one.

    Arrange: the recorded masterscale.
    Act:     read the PDs in declaration order.
    Assert:  they strictly increase, and the grade labels are unique.
    """
    # Arrange / Act
    grades = [grade for grade, _pd in CORP_MASTERSCALE]
    pds = [pd_value for _grade, pd_value in CORP_MASTERSCALE]

    # Assert
    assert len(set(grades)) == len(grades), "duplicate masterscale grade label"
    assert pds == sorted(pds) and len(set(pds)) == len(pds), (
        "the masterscale PDs must strictly increase — two grades in one band "
        "would empty a band the published sum-checks reference"
    )


# =============================================================================
# P1.319 — C 08.01 col 0253, the Art. 154(4A)(b) mortgage RWEA floor
# =============================================================================

#: C 08.01 col 0253 on the Basel 3.1 ``retail_mortgage`` sheet, MEASURED on the
#: pre-P1.319 engine with the ``LN_RRE_FLOOR`` / ``LN_RRE_DEF`` pair in place
#: (batch 20260808-1624, Wave 2, reproduced by two reviewers). Full precision on
#: purpose: the live-cell control's contribution is a model output and must not be
#: re-typed at reduced significance. Col 0260 is the sheet's total RWEA. Both
#: predate ``LN_RRE_NON_UK`` (P1.337), whose own RWEA the assertions add back.
_R0253_PRE_P1319: float = 33_931.09409992916
_R0260_PRE_P1319: float = 84_848.06124025502

#: The C 08.01 RWEA block: ``{c0260} = sum({c0251;0252;0253;0254})``
#: (``boe_b0751`` / ``boe_b0763``).
_C08_01_RWEA_COMPONENTS: tuple[str, ...] = ("0251", "0252", "0253", "0254")


def _b31_mortgage_rw_floor() -> float:
    """The Basel 3.1 ``mortgage_rw_floor`` pack scalar (PS1/26 Art. 154(4A)(b))."""
    return float(resolve("b31", date(2027, 6, 1)).scalar("mortgage_rw_floor"))


def _own_rwea(results: pl.DataFrame, reference: str) -> float:
    """One IRB leg's own-approach RWEA: the modelled base plus all three Art. 154(4A) limbs."""
    row = results.filter(pl.col("exposure_reference") == reference).row(0, named=True)
    return float(
        row["rwa_pre_adjustments"]
        + row["post_model_adjustment_rwa"]
        + row["mortgage_rw_floor_adjustment"]
        + row["unrecognised_exposure_adjustment"]
    )


def test_c08_01_r0253_drops_the_defaulted_retail_mortgage_but_keeps_the_live_leg() -> None:
    """PS1/26 Art. 154(4A)(b): C 08.01 col 0253 excludes DEFAULTED exposures.

    Why this is a reporting test and not only a unit one: col 0253 is
    ``CellSpec(Sum("mortgage_rw_floor_adjustment"))`` and, before the
    ``LN_RRE_FLOOR`` / ``LN_RRE_DEF`` pair existed, it was ``0.00`` in EVERY
    golden portfolio in this estate. A cell that is structurally always zero
    cannot distinguish a correctly-scoped floor from an absent one, and every
    published rule written over it reads NOT_EVALUATED — indistinguishable from
    a clean estate. The whole reporting tier was blind to this change.

    The two legs are what make the assertion two-sided:

    - ``LN_RRE_DEF`` is DEFAULTED and models to RW 0 (Art. 154(1)(a), LGD =
      BEEL), so its pre-fix contribution is exactly ``mortgage_rw_floor x EAD``
      and its correct contribution is ``0.00``. That is the ENTIRE movement.
    - ``LN_RRE_FLOOR`` is NON-defaulted and models below the floor, so its
      contribution is positive and must SURVIVE. If col 0253 went to zero the
      fix would have over-reached — and a one-legged test could not tell the two
      apart.

    Arrange: the IRB class portfolio under Basel 3.1.
    Act:     run the pipeline and generate COREP.
    Assert:  col 0253 is emitted, non-null and strictly positive; it moved by
             exactly ``-mortgage_rw_floor x DRAWN_RRE_DEF``; the defaulted row
             contributes nothing; and the RWEA block still foots into col 0260.
    """
    # Arrange / Act
    results, corep = _run("b31")
    sheets = corep.c08_01
    # RE-ANCHORED 2026-11-13 from the class sheet ``retail_mortgage``: Basel 3.1
    # OF 08.01 is published per class and approach, and all three mortgages are
    # A-IRB, non-SME and residential — published sheet 0021
    # (``IRB_CLASS_EXPECTED_SHEET_B31``).
    mortgages = IRB_CLASS_EXPECTED_SHEET_B31[LN_RRE_DEF]
    assert mortgages in sheets, (
        f"OF 08.01 has no {mortgages} sheet — every Art. 154(4A) rule scoped to "
        "it reports NOT_EVALUATED, which reads exactly like a pass"
    )
    sheet = sheets[mortgages]
    assert set(_C08_01_RWEA_COMPONENTS) | {"0260"} <= set(sheet.columns), (
        f"OF 08.01 {mortgages} is missing RWEA columns; emitted: {sorted(sheet.columns)}"
    )
    row = sheet.filter(pl.col("row_ref") == "0010")
    cells = {ref: row[ref][0] for ref in (*_C08_01_RWEA_COMPONENTS, "0260")}

    #: Exactly what the defaulted leg contributed while it was in scope. Derived
    #: from the pack scalar and the fixture's drawn amount, not typed as a value.
    defaulted_leg = _b31_mortgage_rw_floor() * DRAWN_RRE_DEF

    add_ons = dict(
        results.select("exposure_reference", "mortgage_rw_floor_adjustment").iter_rows()  # type: ignore[arg-type]
    )
    #: The RWEA ``LN_RRE_NON_UK`` (added after these constants were measured)
    #: brings to col 0260 — its own-approach amount, every Art. 154(4A) limb
    #: included. Its col 0253 contribution is asserted to be 0.00 below.
    non_uk_rwea = _own_rwea(results, LN_RRE_NON_UK)

    # Assert — the cell is published at all, and carries money rather than a null
    for ref, value in cells.items():
        assert value is not None, f"C 08.01 retail_mortgage col {ref} published a null"

    # Assert — the live-cell control survives: 0253 is positive on BOTH sides
    assert cells["0253"] > 0.0, (
        "C 08.01 col 0253 is zero on a sheet that provably carries a non-defaulted "
        f"IRB retail mortgage below the {_b31_mortgage_rw_floor():.0%} floor "
        f"({LN_RRE_FLOOR}) — the floor was not narrowed, it was switched off"
    )

    # Assert — the movement is exactly the defaulted leg, and nothing else
    assert defaulted_leg == pytest.approx(20_000.00)
    assert cells["0253"] == pytest.approx(_R0253_PRE_P1319 - defaulted_leg, rel=1e-9)
    assert cells["0260"] == pytest.approx(_R0260_PRE_P1319 - defaulted_leg + non_uk_rwea, rel=1e-9)

    # Assert — per row: only the defaulted leg moved
    assert add_ons[LN_RRE_DEF] == pytest.approx(0.0), (
        f"{LN_RRE_DEF} is defaulted; Art. 154(4A)(b) reaches non-defaulted exposures only"
    )
    assert add_ons[LN_RRE_FLOOR] > 0.0
    assert add_ons[LN_RRE] == pytest.approx(0.0), (
        f"{LN_RRE} models ABOVE the floor, so its add-on is zero for a different reason"
    )

    # Assert — the breakdown sums to its parent (boe_b0751 / boe_b0763), and to
    # the per-row carrier the parent is built from
    assert sum(cells[ref] for ref in _C08_01_RWEA_COMPONENTS) == pytest.approx(
        cells["0260"], rel=1e-9
    )
    assert cells["0253"] == pytest.approx(
        add_ons[LN_RRE] + add_ons[LN_RRE_FLOOR] + add_ons[LN_RRE_DEF] + add_ons[LN_RRE_NON_UK],
        rel=1e-9,
    )


def test_c08_01_r0253_excludes_the_non_uk_property_but_keeps_the_unlocated_live_leg() -> None:
    """PS1/26 Art. 154(4A)(b): col 0253 reaches UK residential property only (P1.337).

    Verbatim: "any amount needed to ensure that risk-weighted exposure amounts for
    non-defaulted exposures which are retail exposures secured by UK residential
    immovable property are greater than or equal to 10% of the exposure value".

    Two legs, identical in every modelled input (PD, own LGD, LTV), both
    non-defaulted A-IRB retail mortgages modelling BELOW the floor:

    - ``LN_RRE_NON_UK``'s property is in the United States (collateral
      ``property_country_code="US"``) and its obligor is a UK resident. It is not
      secured by UK residential property, so its add-on is 0.00. Pre-fix it took
      ``0.10 x 225,000 - modelled RWEA``: the location never reached the gate.
    - ``LN_RRE_FLOOR``'s property states NO location. Unknown is not evidence of a
      non-UK property, so it must KEEP the floor — and with it col 0253 stays
      live. A narrowing that read null as non-UK would zero the cell; one leg
      alone could not tell that from a working gate.

    Arrange: the IRB class portfolio under Basel 3.1.
    Act:     run the pipeline and generate COREP.
    Assert:  both legs would be floored on modelled RW alone; the non-UK leg's
             add-on is 0.00 and the unlocated leg's is its full shortfall; col
             0253 is exactly the unlocated leg's add-on and strictly positive.
    """
    # Arrange / Act
    results, corep = _run("b31")
    sheet = corep.c08_01[IRB_CLASS_EXPECTED_SHEET_B31[LN_RRE_NON_UK]]
    row = sheet.filter(pl.col("row_ref") == "0010")
    floor = _b31_mortgage_rw_floor()
    legs = {
        record["exposure_reference"]: record
        for record in results.filter(
            pl.col("exposure_reference").is_in([LN_RRE_NON_UK, LN_RRE_FLOOR])
        ).to_dicts()
    }

    # Assert — adequacy: both legs model below the floor, so a zero is about scope
    for ref, drawn in ((LN_RRE_NON_UK, DRAWN_RRE_NON_UK), (LN_RRE_FLOOR, DRAWN_RRE_FLOOR)):
        assert legs[ref]["ead_final"] == pytest.approx(drawn), ref
        assert legs[ref]["is_defaulted"] is False, ref
        assert legs[ref]["rwa_pre_adjustments"] < floor * drawn, (
            f"{ref} models at or above the {floor:.0%} floor — its add-on would be "
            "zero for a reason other than its property's location"
        )

    # Assert — the location decides it
    assert legs[LN_RRE_NON_UK]["mortgage_rw_floor_adjustment"] == pytest.approx(0.0), (
        f"{LN_RRE_NON_UK} is secured only by residential property outside the UK"
    )
    unlocated_shortfall = floor * DRAWN_RRE_FLOOR - legs[LN_RRE_FLOOR]["rwa_pre_adjustments"]
    assert legs[LN_RRE_FLOOR]["mortgage_rw_floor_adjustment"] == pytest.approx(
        unlocated_shortfall, rel=1e-9
    ), "an unlocated property must keep the floor"

    # Assert — col 0253 is live and is exactly the unlocated leg
    assert row["0253"][0] > 0.0
    assert row["0253"][0] == pytest.approx(unlocated_shortfall, rel=1e-9)


def test_c08_01_carries_no_pma_columns_under_crr() -> None:
    """CRR emits no 0251-0254 block at all — the Art. 154(4A) cells are Basel 3.1 only.

    Recorded so the P1.319 assertion above is never "helpfully" parametrised
    across both regimes: ``packs/crr.py`` carries
    ``Feature("post_model_adjustments", enabled=False)``, and the CRR C 08.01
    layout goes ``0250, 0255, 0256, 0257, 0260`` with no post-model block. An
    ``== 0.00`` assertion on col 0253 under CRR would reference an absent column,
    not a zero.

    Arrange: the IRB class portfolio under CRR.
    Act:     generate COREP.
    Assert:  the sheet is emitted, and carries none of the PMA columns.
    """
    # Arrange / Act
    _results, corep = _run("crr")
    sheet = corep.c08_01["retail_mortgage"]

    # Assert
    assert "0260" in sheet.columns, "CRR C 08.01 must still publish total RWEA"
    assert not set(_C08_01_RWEA_COMPONENTS) & set(sheet.columns), (
        "CRR C 08.01 gained a post-model-adjustment column; the regime gate is a "
        f"pack Feature, so this is a regime leak. Emitted: {sorted(sheet.columns)}"
    )
