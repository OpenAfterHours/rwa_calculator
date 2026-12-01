"""
Unit tests: the hierarchy stage's property-location carrier (P1.337).

Pipeline position:
    Loader -> HierarchyResolver (engine/hierarchy) -> Classifier

Key responsibilities pinned here (``property_location.derive_property_location_security``,
run by ``HierarchyResolver.resolve``):
- A collateral ``property_country_code`` aggregates, per exposure and over the
  direct / facility / counterparty levels, into ``re_collateral_residential_non_uk_only``.
- It is True only on POSITIVE evidence: a possibly-residential real-estate row
  (``property_type`` residential, ADC or null - anything but commercial) located by a
  well-formed non-UK code, and no possibly-residential row that is UK or unlocated.
  One UK or unlocated row keeps it False, so the PS1/26 Art. 154(4A)(b) floor stays on.
- What keeps the floor on is read on EVERY route by which the CRM attaches real
  estate (``collateral_links``, any ancestor facility, every real-estate alias) and on
  a ``property_type`` given on the loan row; what releases it only on the
  property-coverage path. Both sides of that asymmetry are pinned (review F1).
- A null ``property_type`` counts as possibly residential - the OPPOSITE of the
  sibling ``is_residential`` predicate in ``enrich.py``, which drops it. Both
  directions of that difference are pinned (cases d and e).
- The flag is an OR across levels, never value-weighted: an undrawn facility headroom
  row, which is allocated no collateral value, still carries its parent's flag.
- ``UK`` normalises to ``GB``; case and surrounding whitespace are ignored. Only an
  officially assigned ISO 3166-1 alpha-2 code other than ``GB`` is evidence: neither
  a malformed value (``GBR``, ``United Kingdom``) nor a correctly shaped placeholder
  (``ZZ``, ``XX``, ``AA``, ``QZ`` - the user-assigned ranges) locates a property.
- A loan row's own property data - a ``property_type`` that is not commercial, or an
  ``ltv`` with no type - describes a property with no location and keeps the floor
  unless a property row is pledged to the loan itself (review round 3, F2).

Rule text (verbatim, PS1/26 Art. 154(4A)(b)): "any amount needed to ensure that
risk-weighted exposure amounts for non-defaulted exposures which are retail exposures
secured by UK residential immovable property are greater than or equal to 10% of the
exposure value for such exposures".

References:
- PS1/26 Art. 154(4A)(b)
"""

from __future__ import annotations

import re
from datetime import date
from importlib.resources import files
from typing import Any

import polars as pl
import pytest

from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.engine.hierarchy import HierarchyResolver
from tests.fixtures.raw_bundle import make_raw_bundle

#: The carrier under test, as a literal so the file collects against an engine that
#: does not emit it (the red run then fails on the assertion, not on an import).
NON_UK_COL = "re_collateral_residential_non_uk_only"

_CP: dict[str, Any] = {
    "counterparty_reference": "CP1",
    "counterparty_name": "CP1",
    "entity_type": "individual",
    # The obligor is UK-incorporated throughout: the carrier reads the PROPERTY's
    # location, so a GB obligor must not keep a non-UK property in scope.
    "country_code": "GB",
    "default_status": False,
    "is_natural_person": True,
}


def _loan(
    ref: str, drawn: float, *, property_type: str | None = None, ltv: float | None = None
) -> dict[str, Any]:
    return {
        "loan_reference": ref,
        "product_type": "mortgage",
        "book_code": "B",
        "counterparty_reference": "CP1",
        "value_date": date(2024, 1, 1),
        "maturity_date": date(2045, 1, 1),
        "currency": "GBP",
        "drawn_amount": drawn,
        "interest": 0.0,
        "seniority": "senior",
        # Loan-row property data (LOAN_SCHEMA ``property_type`` / ``ltv``): a
        # property the loan is secured on, described without a collateral row and so
        # unlocated.
        "property_type": property_type,
        "ltv": ltv,
    }


def _property(
    ref: str,
    country: str | None,
    *,
    level: str = "loan",
    beneficiary: str = "L1",
    property_type: str | None = "residential",
    collateral_type: str = "real_estate",
) -> dict[str, Any]:
    return {
        "collateral_reference": ref,
        "collateral_type": collateral_type,
        "currency": "GBP",
        "market_value": 200_000.0,
        "beneficiary_type": level,
        "beneficiary_reference": beneficiary,
        "property_type": property_type,
        "property_ltv": None,
        "property_country_code": country,
    }


def _frame(rows: list[dict[str, Any]]) -> pl.DataFrame:
    keys: list[str] = []
    for row in rows:
        keys.extend(k for k in row if k not in keys)
    return pl.DataFrame({k: [row.get(k) for row in rows] for k in keys}, strict=False)


def _resolve(
    loans: list[dict[str, Any]],
    collateral: list[dict[str, Any]] | None,
    *,
    facilities: list[dict[str, Any]] | None = None,
    mappings: list[dict[str, Any]] | None = None,
    links: list[dict[str, Any]] | None = None,
) -> pl.DataFrame:
    """Resolve the hierarchy on a tiny sealed bundle and return the exposure frame."""
    kwargs: dict[str, Any] = {}
    if collateral is not None:
        kwargs["collateral"] = _frame(collateral)
    if facilities is not None:
        kwargs["facilities"] = _frame(facilities)
    if links is not None:
        kwargs["collateral_links"] = _frame(links)
    bundle = make_raw_bundle(
        counterparties=_frame([_CP]),
        loans=_frame(loans),
        facility_mappings=_frame(mappings)
        if mappings
        else pl.DataFrame(
            schema={
                "parent_facility_reference": pl.String,
                "child_reference": pl.String,
                "child_type": pl.String,
            }
        ),
        **kwargs,
    )
    config = CalculationConfig.basel_3_1(reporting_date=date(2027, 3, 31))
    return HierarchyResolver().resolve(bundle, config).exposures.collect()


def _flag(df: pl.DataFrame, ref: str) -> object:
    rows = df.filter(pl.col("exposure_reference") == ref)
    assert rows.height == 1, f"{ref} not emitted once: {df['exposure_reference'].to_list()}"
    return rows.row(0, named=True)[NON_UK_COL]


class TestPropertyLocationCarrier:
    """The verifier's cases (a)-(e) on a single directly-pledged loan."""

    @pytest.mark.parametrize(
        ("case", "collateral", "expected"),
        [
            # (a) one residential property, positively outside the UK
            ("a_us_residential", [_property("P1", "US")], True),
            # (b) one residential property in the UK
            ("b_gb_residential", [_property("P1", "GB")], False),
            # (c) one residential property, location not supplied
            ("c_unlocated_residential", [_property("P1", None)], False),
            # (d) an untyped UK row beside a residential US row: the untyped row may
            #     be UK residential, so the floor must stay on. The sibling
            #     ``is_residential`` predicate would drop the untyped row and turn
            #     the floor OFF here.
            (
                "d_untyped_gb_and_residential_us",
                [_property("P1", "GB", property_type=None), _property("P2", "US")],
                False,
            ),
            # (e) a single untyped row outside the UK: whatever its type, nothing
            #     securing the exposure is in the UK. The sibling predicate would see
            #     no residential row and keep the floor ON here.
            ("e_untyped_us_only", [_property("P1", "US", property_type=None)], True),
            # an exposure secured by UK AND non-UK residential property IS "secured
            # by UK residential immovable property"
            ("mixed_us_and_gb", [_property("P1", "US"), _property("P2", "GB")], False),
            # an unlocated row spoils otherwise complete non-UK evidence
            ("us_and_unlocated", [_property("P1", "US"), _property("P2", None)], False),
            # every row located, none in the UK
            ("us_and_fr", [_property("P1", "US"), _property("P2", "FR")], True),
            # commercial rows are not residential property: they neither evidence
            # non-UK residential security nor keep it in scope (P1.324 owns the
            # commercial-only scope question; it stays as it was)
            ("commercial_us_only", [_property("P1", "US", property_type="commercial")], False),
            (
                "commercial_gb_beside_residential_us",
                [_property("P1", "GB", property_type="commercial"), _property("P2", "US")],
                True,
            ),
            # ADC is not ruled out as residential (Art. 124K(2) residential development)
            (
                "adc_gb_beside_residential_us",
                [_property("P1", "GB", property_type="adc"), _property("P2", "US")],
                False,
            ),
        ],
    )
    def test_flag_per_collateral_shape(
        self, case: str, collateral: list[dict[str, Any]], expected: bool
    ) -> None:
        # Arrange / Act
        df = _resolve([_loan("L1", 100_000.0)], collateral)

        # Assert
        assert _flag(df, "L1") is expected, case

    def test_no_collateral_table_reads_false(self) -> None:
        """No property row at all: nothing evidences a non-UK location."""
        # Arrange / Act
        df = _resolve([_loan("L1", 100_000.0)], None)

        # Assert
        assert _flag(df, "L1") is False

    def test_collateral_linked_elsewhere_reads_false(self) -> None:
        """A non-UK property pledged to ANOTHER loan says nothing about this one."""
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0), _loan("L2", 100_000.0)],
            [_property("P1", "US", beneficiary="L2")],
        )

        # Assert
        assert _flag(df, "L1") is False
        assert _flag(df, "L2") is True


class TestCountryCodeNormalisation:
    """``UK`` means ``GB``; only an officially assigned non-GB code is evidence."""

    @pytest.mark.parametrize(
        ("country", "expected"),
        [
            ("UK", False),  # the common alias for the United Kingdom
            ("uk", False),
            (" gb ", False),
            ("us", True),  # case and surrounding whitespace are not significant
            (" US ", True),
            ("JE", True),  # Jersey is a Crown Dependency, not the United Kingdom
            ("GBR", False),  # not a two-letter code: not evidence of anything
            ("United Kingdom", False),
            ("", False),
            # Review round 3, F1: correctly SHAPED codes that name no place. ISO
            # 3166-1 reserves AA, QM-QZ, XA-XZ and ZZ as user-assigned; CLDR uses ZZ
            # for "Unknown Region" and XX is a common unknown-country placeholder.
            # Each says "location unknown", which keeps the floor.
            ("ZZ", False),
            ("XX", False),
            ("AA", False),
            ("QZ", False),
            ("QM", False),
            ("xa", False),
            # Kosovo's XK sits in the user-assigned range: not an officially
            # assigned code, so not evidence here (conservative; see the constant).
            ("XK", False),
        ],
    )
    def test_country_code_reading(self, country: str, expected: bool) -> None:
        # Arrange / Act
        df = _resolve([_loan("L1", 100_000.0)], [_property("P1", country)])

        # Assert
        assert _flag(df, "L1") is expected, repr(country)

    def test_placeholder_code_beside_a_located_non_uk_property(self) -> None:
        """ZZ + US: the ZZ property is unlocated, so it may be the UK property."""
        # Arrange / Act
        df = _resolve([_loan("L1", 100_000.0)], [_property("P1", "ZZ"), _property("P2", "US")])

        # Assert
        assert _flag(df, "L1") is False


def _is_user_assigned(code: str) -> bool:
    """ISO 3166-1 user-assigned alpha-2 ranges: AA, QM-QZ, XA-XZ, ZZ."""
    return code in {"AA", "ZZ"} or code[0] == "X" or (code[0] == "Q" and code[1] >= "M")


class TestAssignedCountryCodeDomain:
    """The input-domain constant the carrier reads, checked against an independent list.

    The Bank of England's PRA001 v4.1.1 taxonomy (``rwa_filer``'s compiled pack)
    enumerates its ``eba_GA`` geography domain with ISO 3166-1 alpha-2 country
    members, plus Kosovo's user-assigned ``XK``. A slip in the hand-written constant
    fails here: a missing country (a non-UK property that wrongly keeps the floor) or
    an extra placeholder (an unknown location that wrongly releases it).
    """

    def test_constant_is_the_taxonomy_country_list_less_user_assigned_codes(self) -> None:
        # Arrange: imported here so the rest of the file collects against an engine
        # without the constant (the red run fails on assertions, not on collection).
        from rwa_calc.data.schemas import ISO_3166_1_ALPHA2_ASSIGNED

        pack = files("rwa_filer.taxonomy") / "data" / "pra001-4.1.1" / "pack.json"
        taxonomy_countries = set(re.findall(r"eba_GA:([A-Z]{2})\b", pack.read_text("utf-8")))

        # Act
        user_assigned = {code for code in taxonomy_countries if _is_user_assigned(code)}
        assigned = taxonomy_countries - user_assigned

        # Assert
        assert user_assigned == {"XK"}
        assert len(assigned) == 249
        assert set(ISO_3166_1_ALPHA2_ASSIGNED) == assigned
        assert not any(_is_user_assigned(code) for code in ISO_3166_1_ALPHA2_ASSIGNED)


class TestMultiLevelPropagation:
    """The flag is OR-ed across levels and is never weighted by collateral value."""

    def test_facility_pledge_reaches_the_undrawn_headroom_row(self) -> None:
        """Verifier case (f): a facility-level non-UK property flags the undrawn child.

        Facility collateral VALUE is allocated pro rata to drawn amounts, so the
        headroom row gets none of it; a value-weighted flag would read False there.
        """
        # Arrange
        facility = {
            "facility_reference": "F1",
            "product_type": "mortgage",
            "book_code": "B",
            "counterparty_reference": "CP1",
            "value_date": date(2024, 1, 1),
            "maturity_date": date(2045, 1, 1),
            "currency": "GBP",
            "limit": 100_000.0,
            "committed": True,
            "seniority": "senior",
            "risk_type": "MR",
        }
        mapping = {"parent_facility_reference": "F1", "child_reference": "L1", "child_type": "loan"}

        # Act
        df = _resolve(
            [_loan("L1", 60_000.0)],
            [_property("P1", "US", level="facility", beneficiary="F1")],
            facilities=[facility],
            mappings=[mapping],
        )

        # Assert
        undrawn = df.filter(pl.col("exposure_reference") != "L1")
        assert undrawn.height == 1, "the facility headroom row is the adequacy condition"
        assert undrawn["residential_collateral_value"].item() == pytest.approx(0.0), (
            "the headroom row must carry no allocated value, or a value-weighted flag "
            "would pass this test too"
        )
        assert _flag(df, "L1") is True
        assert undrawn[NON_UK_COL].item() is True

    def test_counterparty_uk_pledge_overrides_a_direct_non_uk_pledge(self) -> None:
        """A UK property pledged at counterparty level also secures the loan."""
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0)],
            [
                _property("P1", "US"),
                _property("P2", "GB", level="counterparty", beneficiary="CP1"),
            ],
        )

        # Assert
        assert _flag(df, "L1") is False

    def test_counterparty_non_uk_pledge_flags_every_exposure(self) -> None:
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0), _loan("L2", 50_000.0)],
            [_property("P1", "ES", level="counterparty", beneficiary="CP1")],
        )

        # Assert
        assert _flag(df, "L1") is True
        assert _flag(df, "L2") is True


def _facility(ref: str) -> dict[str, Any]:
    return {
        "facility_reference": ref,
        "product_type": "mortgage",
        "book_code": "B",
        "counterparty_reference": "CP1",
        "value_date": date(2024, 1, 1),
        "maturity_date": date(2045, 1, 1),
        "currency": "GBP",
        "limit": 100_000.0,
        "committed": True,
        "seniority": "senior",
        "risk_type": "MR",
    }


def _link(collateral: str, beneficiary: str, level: str = "loan") -> dict[str, Any]:
    return {
        "collateral_reference": collateral,
        "beneficiary_type": level,
        "beneficiary_reference": beneficiary,
    }


#: F1 -> F2 -> L1: L1's immediate parent is F2; F1 is its grandparent.
_NESTED_MAPPINGS = [
    {"parent_facility_reference": "F1", "child_reference": "F2", "child_type": "facility"},
    {"parent_facility_reference": "F2", "child_reference": "L1", "child_type": "loan"},
]


class TestEveryCrmRouteKeepsTheFloorOn:
    """Review F1: anything that keeps the floor is read on every CRM security route.

    The CRM attaches real estate to an exposure through more routes than the
    hierarchy's property-coverage path (a ``real_estate`` row's own beneficiary at
    loan / immediate-parent facility / counterparty level): through
    ``collateral_links`` (CRR Art. 230-231), down the whole facility ancestor chain,
    and for every ``collateral_type`` in ``REAL_ESTATE_COLLATERAL_TYPES``. A UK or
    unlocated possibly-residential property on any of those routes must keep the
    carrier False, or the floor is released on an exposure the engine itself treats
    as secured by UK residential property. Each case also carries a direct US
    residential pledge, so a carrier that misses the route reads True.
    """

    def test_uk_property_linked_through_collateral_links(self) -> None:
        """Shape A: the UK property's own beneficiary is L1; a link also pledges it to L2."""
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0), _loan("L2", 100_000.0)],
            [_property("P_UK", "GB", beneficiary="L1"), _property("P_US", "US", beneficiary="L2")],
            links=[_link("P_UK", "L1"), _link("P_UK", "L2")],
        )

        # Assert
        assert _flag(df, "L2") is False

    @pytest.mark.parametrize(
        ("level", "beneficiary"), [("facility", "F1"), ("counterparty", "CP1")]
    )
    def test_uk_property_linked_at_a_shared_level(self, level: str, beneficiary: str) -> None:
        """A link may name a facility (any ancestor) or the counterparty, not only a loan."""
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0), _loan("L2", 100_000.0)],
            [
                # The UK property's own beneficiary is the unrelated loan L2.
                _property("P_UK", "GB", beneficiary="L2"),
                _property("P_US", "US", beneficiary="L1"),
            ],
            facilities=[_facility("F1"), _facility("F2")],
            mappings=_NESTED_MAPPINGS,
            links=[_link("P_UK", beneficiary, level)],
        )

        # Assert
        assert _flag(df, "L1") is False

    def test_uk_property_pledged_to_the_grandparent_facility(self) -> None:
        """Shape C: F1 -> F2 -> L1, UK property pledged to F1, US property to L1."""
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0)],
            [
                _property("P_UK", "GB", level="facility", beneficiary="F1"),
                _property("P_US", "US"),
            ],
            facilities=[_facility("F1"), _facility("F2")],
            mappings=_NESTED_MAPPINGS,
        )

        # Assert
        assert _flag(df, "L1") is False

    @pytest.mark.parametrize(
        ("collateral_type", "country"),
        [("rre", "GB"), ("residential_property", None), ("property", "UK")],
    )
    def test_uk_property_under_a_real_estate_alias(
        self, collateral_type: str, country: str | None
    ) -> None:
        """Shape B: the CRM counts every REAL_ESTATE_COLLATERAL_TYPES alias as property."""
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0)],
            [
                _property("P_UK", country, collateral_type=collateral_type),
                _property("P_US", "US"),
            ],
        )

        # Assert
        assert _flag(df, "L1") is False

    def test_loan_row_property_beside_a_counterparty_non_uk_pledge(self) -> None:
        """A residential property described only on the loan row has no location.

        The counterparty-level US pledge is shared security; the loan's own property
        (``property_type`` on the loan row, no collateral row) is a second property
        the engine cannot locate, so it keeps the floor on.
        """
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0, property_type="residential")],
            [_property("P_US", "US", level="counterparty", beneficiary="CP1")],
        )

        # Assert
        assert _flag(df, "L1") is False

    def test_loan_row_property_describes_the_loans_own_collateral_row(self) -> None:
        """With a real-estate row pledged to the loan itself, the loan row describes it.

        A loan row's ``property_type`` and a collateral row pledged directly to the
        same loan are read as one property (the engine's own LTV lookup lets the
        collateral row's attributes stand for the loan's), so a located non-UK row
        still releases the floor.
        """
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0, property_type="residential")],
            [_property("P_US", "US")],
        )

        # Assert
        assert _flag(df, "L1") is True

    def test_loan_row_ltv_alone_beside_a_counterparty_non_uk_pledge(self) -> None:
        """Review round 3, F2: an ``ltv`` on the loan row is property data too.

        ``classify/re_evidence.py`` reads ``property_type`` OR ``ltv`` on the loan row
        as evidence of property security, and LOAN_SCHEMA documents the two together.
        An LTV with no type describes a property that may be residential and has no
        location, so beside a shared counterparty-level US pledge it keeps the floor.
        """
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0, ltv=0.6)],
            [_property("P_US", "US", level="counterparty", beneficiary="CP1")],
        )

        # Assert
        assert _flag(df, "L1") is False

    def test_loan_row_ltv_describes_the_loans_own_collateral_row(self) -> None:
        """The one-property reading applies to an LTV-only loan row as to a typed one."""
        # Arrange / Act
        df = _resolve([_loan("L1", 100_000.0, ltv=0.6)], [_property("P_US", "US")])

        # Assert
        assert _flag(df, "L1") is True

    def test_commercial_loan_row_with_an_ltv_does_not_keep_the_floor(self) -> None:
        """The LTV limb reads only an UNTYPED loan row; a commercial type rules it out."""
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0, property_type="commercial", ltv=0.6)],
            [_property("P_US", "US", level="counterparty", beneficiary="CP1")],
        )

        # Assert
        assert _flag(df, "L1") is True

    def test_commercial_loan_row_property_does_not_keep_the_floor(self) -> None:
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0, property_type="commercial")],
            [_property("P_US", "US", level="counterparty", beneficiary="CP1")],
        )

        # Assert
        assert _flag(df, "L1") is True


class TestReleaseEvidenceIsReadNarrowly:
    """The asymmetry, pinned so that widening it is a deliberate (RWA-reducing) change.

    Release evidence - a possibly-residential property positively located outside
    the UK - is read on the property-coverage path only: a ``real_estate`` row's own
    beneficiary at loan / immediate-parent facility / counterparty level. A non-UK
    property that reaches the exposure only by another CRM route is not enough on its
    own; the floor stays on (conservative).
    """

    def test_non_uk_property_reached_only_through_a_link(self) -> None:
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0), _loan("L2", 100_000.0)],
            [_property("P_US", "US", beneficiary="L1")],
            links=[_link("P_US", "L2")],
        )

        # Assert
        assert _flag(df, "L2") is False

    def test_non_uk_property_pledged_only_to_the_grandparent_facility(self) -> None:
        # Arrange / Act
        df = _resolve(
            [_loan("L1", 100_000.0)],
            [_property("P_US", "US", level="facility", beneficiary="F1")],
            facilities=[_facility("F1"), _facility("F2")],
            mappings=_NESTED_MAPPINGS,
        )

        # Assert
        assert _flag(df, "L1") is False

    def test_non_uk_property_supplied_only_under_an_alias(self) -> None:
        # Arrange / Act
        df = _resolve([_loan("L1", 100_000.0)], [_property("P_US", "US", collateral_type="rre")])

        # Assert
        assert _flag(df, "L1") is False
