"""
Unit pins — P1.303: Art. 147(3) quasi-sovereigns keep the central-government IRB class.

Pipeline position:
    HierarchyResolver -> ExposureClassifier (attributes.derive_independent_flags
        -> subtypes.sync_irb_exposure_class -> approach.assign_approach)

Key assertion:
    CRR Art. 147(3) (legislation.gov.uk, verbatim): "The following exposures shall
    be assigned to the class laid down in point (a) of paragraph 2: ... (b)
    exposures to multilateral development banks referred to in Article 117(2);
    (c) exposures to International Organisations which attract a risk weight of
    0 % under Article 118." Point (a) of paragraph 2 is "exposures to central
    governments and central banks".

    PS1/26 Art. 147(3) (ps126app1.pdf p.89, verbatim): "Exposures to any of the
    following entities shall be assigned to the exposure class referred to in
    point (a) of paragraph 2: (a) central governments; (b) central banks; (c)
    regional governments; (d) local authorities; (e) public sector entities; (f)
    multilateral development banks; (g) international organisations which are
    assigned a risk weight of 0% under paragraph 1 of Credit Risk: Standardised
    Approach (CRR) Part Article 118". PS1/26 Art. 147(4) admits only institutions
    and Art. 119(5) financial institutions to the institutions class, so the CRR
    Art. 147(4)(a)-(c) "treated as institutions" limbs have no Basel 3.1
    counterpart.

    Before the fix the classifier emitted, measured at the classifier exit:

    - CRR ``mdb_named`` / ``international_org``: ``exposure_class_irb`` ``mdb`` /
      ``international_organisation`` (the SA label, written over the derived
      central-government class by ``sync_irb_exposure_class``), so a
      central-government IRB permission could not match and the row routed
      ``standardised`` however complete its IRB inputs;
    - Basel 3.1 ``mdb`` / ``mdb_named`` / ``international_org``: the same SA labels;
    - Basel 3.1 ``rgla_institution`` / ``pse_institution``: ``institution`` (the
      framework-invariant base map's CRR Art. 147(4)(a)-(b) value).

    Every assertion is ABSOLUTE and each red test names its regime, so the CRR
    and Basel 3.1 arms fail separately (LESSONS C7).

Scope:
    - CRR IRB-routed named MDBs and international organisations also carry the
      central-government class on the routing carrier ``exposure_class``
      (``approach._align_irb_exposure_class``), which the IRB calculator reads for
      the PD floor (CRR Art. 160(1) sets none for central governments) and the
      reporting projection reads for the C 08.01 / C 09.02 row 0010 class.
    - The CRR non-named ``mdb`` is a CONTROL: Art. 147(4)(c) keeps it in the
      institutions IRB class, and its routing carrier stays ``mdb`` (the IRB
      templates relabel it on the reporting side, P1.366).
    - Basel 3.1: every one of these entity types stays Standardised (PS1/26
      Art. 147A(1)(a)), so only the IRB class label moves.

References:
    - CRR Art. 147(3)(b)-(c), 147(4)(a)-(c), Art. 117(2), Art. 118, Art. 160(1)
    - PS1/26 Art. 147(3)(c)-(g), 147(4), 147A(1)(a)
    - src/rwa_calc/engine/classify/{attributes,subtypes,approach}.py
"""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.domain.enums import ApproachType, ExposureClass
from rwa_calc.engine.classify import ExposureClassifier
from rwa_calc.rulebook.resolve import resolve
from tests.fixtures.resolved_bundle import make_counterparty_lookup, make_resolved_bundle

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CRR_DATE = date(2026, 6, 30)
_B31_DATE = date(2027, 6, 30)

_MODEL_ID = "P1303-MODEL"

_CGCB = ExposureClass.CENTRAL_GOVT_CENTRAL_BANK.value
_INSTITUTION = ExposureClass.INSTITUTION.value
_MDB = ExposureClass.MDB.value
_IO = ExposureClass.INTERNATIONAL_ORGANISATION.value
_RGLA = ExposureClass.RGLA.value
_PSE = ExposureClass.PSE.value

_SA = ApproachType.SA.value
_FIRB = ApproachType.FIRB.value
_AIRB = ApproachType.AIRB.value

#: The Art. 147(3)(b)-(c) entity types the CRR fix reaches.
_CRR_CGCB_TYPES = ("mdb_named", "international_org")

#: entity type -> its Art. 112 SA class (the routing carrier on an SA row).
_SA_CLASS = {
    "mdb": _MDB,
    "mdb_named": _MDB,
    "international_org": _IO,
    "rgla_institution": _RGLA,
    "pse_institution": _PSE,
}

#: The PS1/26 Art. 147(3)(c)-(g) entity types whose IRB class moved under Basel 3.1.
_B31_CGCB_TYPES = tuple(_SA_CLASS)

_FEATURE = "b31_quasi_sovereign_irb_class_central_government"


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def classifier() -> ExposureClassifier:
    return ExposureClassifier()


@pytest.fixture
def crr_config() -> CalculationConfig:
    return CalculationConfig.crr(reporting_date=_CRR_DATE)


@pytest.fixture
def b31_config() -> CalculationConfig:
    return CalculationConfig.basel_3_1(reporting_date=_B31_DATE)


def _bundle(
    entity_type: str,
    *,
    internal_pd: float | None = 0.01,
    lgd: float | None = 0.35,
    permission_classes: tuple[str, ...] = (),
) -> object:
    """One GBP 1m loan to ``entity_type``, with F-IRB + A-IRB permissions per class.

    ``permission_classes`` lists the model-permission exposure classes; each is
    granted both F-IRB and A-IRB so the approach the row reaches is decided by
    its IRB class and its own inputs (PD only -> F-IRB, PD and LGD -> A-IRB).
    """
    exposures = pl.LazyFrame(
        {
            "exposure_reference": ["P1303-LN"],
            "counterparty_reference": ["P1303-CP"],
            "exposure_type": ["loan"],
            "product_type": ["TERM_LOAN"],
            "book_code": ["BANKING"],
            "currency": ["GBP"],
            "drawn_amount": [1_000_000.0],
            "nominal_amount": [0.0],
            "internal_pd": [internal_pd],
            "lgd": [lgd],
            "model_id": [_MODEL_ID if permission_classes else None],
        },
        schema_overrides={"internal_pd": pl.Float64, "lgd": pl.Float64, "model_id": pl.String},
    )
    counterparties = pl.LazyFrame(
        {
            "counterparty_reference": ["P1303-CP"],
            "counterparty_name": [f"P1.303 {entity_type}"],
            "entity_type": [entity_type],
            "country_code": ["GB"],
        }
    )
    kwargs: dict = {
        "counterparty_lookup": make_counterparty_lookup(counterparties=counterparties),
        "lending_group_totals": pl.LazyFrame(
            schema={"lending_group_reference": pl.String, "total_exposure": pl.Float64}
        ),
        "hierarchy_errors": [],
    }
    if permission_classes:
        kwargs["model_permissions"] = pl.LazyFrame(
            {
                "model_id": [_MODEL_ID] * (2 * len(permission_classes)),
                "exposure_class": [c for c in permission_classes for _ in (0, 1)],
                "approach": [_FIRB, _AIRB] * len(permission_classes),
            }
        )
    return make_resolved_bundle(exposures=exposures, **kwargs)


def _row(classifier: ExposureClassifier, config: CalculationConfig, bundle: object) -> dict:
    """Classify the one-loan bundle and return its single row."""
    result = classifier.classify(bundle, config)  # type: ignore[arg-type]
    df = result.all_exposures.collect()
    assert len(df) == 1, f"expected 1 row, got {len(df)}"
    return df.to_dicts()[0]


# ---------------------------------------------------------------------------
# CRR — Art. 147(3)(b)-(c)
# ---------------------------------------------------------------------------


class TestCRRNamedMDBAndInternationalOrganisation:
    """CRR Art. 147(3)(b)-(c): named MDBs and 0% international organisations."""

    @pytest.mark.parametrize("entity_type", _CRR_CGCB_TYPES)
    def test_crr_irb_class_is_central_government(
        self, classifier: ExposureClassifier, crr_config: CalculationConfig, entity_type: str
    ) -> None:
        """CRR ``mdb_named`` / ``international_org`` -> exposure_class_irb CGCB.

        Pre-fix: ``mdb`` / ``international_organisation`` — the SA label the sync
        wrote over the derived Art. 147(3) class.
        """
        # Arrange
        bundle = _bundle(entity_type)

        # Act
        row = _row(classifier, crr_config, bundle)

        # Assert
        assert row["exposure_class_irb"] == _CGCB, (
            f"CRR Art. 147(3) assigns {entity_type} to the central-government IRB class; "
            f"got {row['exposure_class_irb']!r}"
        )

    @pytest.mark.parametrize("entity_type", _CRR_CGCB_TYPES)
    @pytest.mark.parametrize(
        ("lgd", "expected_approach"), [(None, _FIRB), (0.35, _AIRB)], ids=["pd", "pd_lgd"]
    )
    def test_crr_central_government_permission_routes_the_row_to_irb(
        self,
        classifier: ExposureClassifier,
        crr_config: CalculationConfig,
        entity_type: str,
        lgd: float | None,
        expected_approach: str,
    ) -> None:
        """A central-government F-IRB/A-IRB permission governs the row under CRR.

        Pre-fix: ``standardised`` in every case — the permission lookup keys on
        ``exposure_class_irb``, which held the SA label (register D6).
        """
        # Arrange
        bundle = _bundle(entity_type, lgd=lgd, permission_classes=(_CGCB,))

        # Act
        row = _row(classifier, crr_config, bundle)

        # Assert
        assert row["approach"] == expected_approach

    @pytest.mark.parametrize("entity_type", _CRR_CGCB_TYPES)
    def test_crr_irb_routed_row_carries_the_central_government_class(
        self, classifier: ExposureClassifier, crr_config: CalculationConfig, entity_type: str
    ) -> None:
        """The IRB-routed row's routing carrier is the Art. 147(2)(a) class.

        ``exposure_class`` is what the IRB calculator reads for the PD floor (CRR
        Art. 160(1) floors corporates and institutions only) and what the IRB
        templates' class key is projected from (C 08.01 central-government sheet,
        C 09.02 row 0010). Pre-fix the row never reached IRB at all.
        """
        # Arrange
        bundle = _bundle(entity_type, permission_classes=(_CGCB,))

        # Act
        row = _row(classifier, crr_config, bundle)

        # Assert
        assert (row["approach"], row["exposure_class"]) == (_AIRB, _CGCB)

    @pytest.mark.parametrize("entity_type", _CRR_CGCB_TYPES)
    def test_crr_sa_routed_row_keeps_its_art_112_class(
        self, classifier: ExposureClassifier, crr_config: CalculationConfig, entity_type: str
    ) -> None:
        """Without an internal PD the row is Standardised and keeps its Art. 112 class.

        The 0% of Art. 117(2) / Art. 118 is read off ``exposure_class`` on the SA
        branch, so the alignment must not reach an SA row.
        """
        # Arrange
        bundle = _bundle(entity_type, internal_pd=None, lgd=None, permission_classes=(_CGCB,))

        # Act
        row = _row(classifier, crr_config, bundle)

        # Assert
        assert (row["approach"], row["exposure_class"], row["exposure_class_sa"]) == (
            _SA,
            _SA_CLASS[entity_type],
            _SA_CLASS[entity_type],
        )

    def test_crr_named_mdb_no_longer_matches_a_permission_keyed_on_its_sa_label(
        self, classifier: ExposureClassifier, crr_config: CalculationConfig
    ) -> None:
        """A permission recorded under ``mdb`` does not cover a named MDB under CRR.

        The mirror of the central-government match: Art. 147(2) has no MDB class, so
        a model permission keyed on the SA label cannot be the one that governs an
        Art. 117(2) MDB. Pre-fix this row matched it and routed F-IRB. This is the
        RWA-REDUCING edge of the fix (the row falls back to SA at 0%).
        """
        # Arrange
        bundle = _bundle("mdb_named", lgd=None, permission_classes=(_MDB,))

        # Act
        row = _row(classifier, crr_config, bundle)

        # Assert
        assert row["approach"] == _SA


class TestCRRControls:
    """CRR Art. 147(4)(a)-(c): the institution-treated types are untouched."""

    def test_crr_non_named_mdb_keeps_the_institutions_class_and_its_sa_carrier(
        self, classifier: ExposureClassifier, crr_config: CalculationConfig
    ) -> None:
        """CRR ``mdb``: IRB class institution, IRB-routed carrier still ``mdb``.

        Art. 147(4)(c) keeps the non-named MDB in the institutions class (P1.276),
        and its IRB leg is deliberately NOT aligned on the engine side — the IRB
        templates relabel it on the reporting side (P1.366). The new alignment
        names exactly ``mdb_named`` and ``international_org``.
        """
        # Arrange
        bundle = _bundle("mdb", lgd=None, permission_classes=(_INSTITUTION,))

        # Act
        row = _row(classifier, crr_config, bundle)

        # Assert
        assert (row["exposure_class_irb"], row["approach"], row["exposure_class"]) == (
            _INSTITUTION,
            _FIRB,
            _MDB,
        )

    @pytest.mark.parametrize("entity_type", ["rgla_institution", "pse_institution"])
    def test_crr_institution_treated_rgla_pse_keep_the_institutions_class(
        self, classifier: ExposureClassifier, crr_config: CalculationConfig, entity_type: str
    ) -> None:
        """CRR Art. 147(4)(a)-(b): the Basel 3.1 reroute must not leak into CRR."""
        # Arrange
        bundle = _bundle(entity_type)

        # Act
        row = _row(classifier, crr_config, bundle)

        # Assert
        assert row["exposure_class_irb"] == _INSTITUTION


# ---------------------------------------------------------------------------
# Basel 3.1 — PS1/26 Art. 147(3)(c)-(g)
# ---------------------------------------------------------------------------


class TestBasel31QuasiSovereigns:
    """PS1/26 Art. 147(3)(c)-(g): every one of these is a quasi-sovereign."""

    @pytest.mark.parametrize("entity_type", _B31_CGCB_TYPES)
    def test_b31_irb_class_is_central_government(
        self, classifier: ExposureClassifier, b31_config: CalculationConfig, entity_type: str
    ) -> None:
        """Basel 3.1 -> exposure_class_irb CGCB for MDBs, IOs and every RGLA / PSE.

        Pre-fix: ``mdb`` (mdb, mdb_named), ``international_organisation``, and
        ``institution`` (rgla_institution, pse_institution).
        """
        # Arrange
        bundle = _bundle(entity_type, permission_classes=(_CGCB, _INSTITUTION, _MDB))

        # Act
        row = _row(classifier, b31_config, bundle)

        # Assert
        assert row["exposure_class_irb"] == _CGCB, (
            f"PS1/26 Art. 147(3) assigns {entity_type} to the Art. 147(2)(a) class; "
            f"got {row['exposure_class_irb']!r}"
        )

    @pytest.mark.parametrize("entity_type", _B31_CGCB_TYPES)
    def test_b31_quasi_sovereign_stays_standardised_on_its_art_112_class(
        self, classifier: ExposureClassifier, b31_config: CalculationConfig, entity_type: str
    ) -> None:
        """Control: PS1/26 Art. 147A(1)(a) keeps every one of them Standardised.

        With every IRB permission they could key on, the row is SA and its routing
        carrier is still its Art. 112 class — so the Basel 3.1 fix moves the IRB
        class label and nothing the SA calculator or the output floor reads.
        """
        # Arrange
        bundle = _bundle(entity_type, permission_classes=(_CGCB, _INSTITUTION, _MDB))

        # Act
        row = _row(classifier, b31_config, bundle)

        # Assert
        assert (row["approach"], row["exposure_class"]) == (_SA, _SA_CLASS[entity_type])


# ---------------------------------------------------------------------------
# The regime seam
# ---------------------------------------------------------------------------


def test_quasi_sovereign_irb_class_feature_is_basel_3_1_only() -> None:
    """The cited pack Feature that reroutes RGLA / PSE institutions is off under CRR.

    CRR Art. 147(4)(a)-(b) keep institution-treated RGLAs and PSEs in the
    institutions class; PS1/26 Art. 147(3)(c)-(e) assign them to the Art. 147(2)(a)
    class unconditionally.
    """
    # Arrange
    crr_pack = resolve("crr", _CRR_DATE)
    b31_pack = resolve("b31", _B31_DATE)

    # Act / Assert
    assert (crr_pack.feature(_FEATURE), b31_pack.feature(_FEATURE)) == (False, True)
