"""
The polymorphic beneficiary links and the guarantor link at the input gate (P5.52).

``collateral``, ``guarantees`` and ``provisions`` each point at the exposure they
protect or reduce through a PAIR of columns — ``beneficiary_type`` says which
table ``beneficiary_reference`` names. Until P5.52 the declared-foreign-key gate
(``data/schemas.py::TABLE_FOREIGN_KEYS`` read by
``contracts/validation.py::validate_referential_integrity``) checked none of
them, nor the single-parent link ``guarantees.guarantor``. An orphan pointer
gave no relief, no deduction and no DQ005 / DQ001: measured before the fix,
every orphan, absent and unresolved-type case below produced none. The
``collateral_links`` table had its own check (CRM010), which was type-strict
where the link allocator is not and passed a ``guarantee``-typed link the
allocator never uses; :class:`TestCollateralLinksShareTheBuilder` pins both.

What each test pins, and why the valid universe is per TABLE rather than shared:

- An orphan pointer is ``DQ005`` (the parent feed is short a row) and a null one
  is ``DQ001`` (this row never asserted a link) — the same split as every other
  declared link.
- A direct type (``loan`` / ``contingent`` / ``exposure``) resolves against the
  loan AND contingent references, type-agnostically: the CRM engine joins every
  direct pointer on the unified ``exposure_reference`` whatever the type says, so
  a ``loan``-typed pointer at a contingent IS applied
  (:class:`TestTheGateAgreesWithTheEngine` measures it on the production path).
  The one exception is a reference two exposure namespaces share (``DQ019``):
  the hierarchy stage re-keys those rows AND every pointer typed ``loan`` /
  ``contingent`` there (the type read stripped) to ``<reference>#<type>``, so a
  typed pointer reaches only the input row of its own type — never a row the
  engine mints under the bare name — and an ``exposure``-typed or null-typed
  pointer reaches only those minted rows (``engine/hierarchy/namespace.py``;
  :class:`TestTheGateAgreesWithTheEngineOnATypedPointerAtACollidingName`). The
  CRM stage reads the type unstripped, so ``' loan'`` is re-keyed and then read
  as an unrecognised type (:class:`TestTheGateAgreesWithTheEngineOnAStrippedType`).
- A null or unrecognised ``beneficiary_type`` falls back to a direct pointer on
  ``collateral`` (``beneficiary_level_expr(unknown="direct")``) but is DROPPED on
  ``guarantees`` and ``provisions`` (``unknown=None``) — so there a null type is
  an absent link, and a type those tables do not resolve (``guarantee``: an
  Art. 214 counter-guarantee, P7.29) is reported rather than passed.

- A pointer resolves only where the CRM stage actually reaches: a minted
  netting-set row (``ccr__``) does, a settlement-risk (``ft__``) or default-fund
  (``dfc__``) row does not — those are own-funds lines the CRM stage cuts out —
  and a ``facility`` pointer resolves against a ``facility_mappings`` parent as
  well as a ``facilities`` row.
- A facility's undrawn rows resolve only where the input shows the hierarchy
  stage will mint them: ``<facility>_UNDRAWN`` for a root or standalone
  facility with headroom left after its drawings; ``_UNDRAWN@<member>`` per
  member of a Facility Share instead; ``_UNDRAWN_<sub>`` / ``_UNDRAWN_RESIDUAL``
  for a Multiple Option Facility while its headroom reaches them. "Root or
  standalone" is read off the FOREST the hierarchy stage repairs the mappings
  into, not the raw mappings: a second parent a sub-facility does not keep
  (DQ021) and a cycle member (DQ022) are standalone again and mint the row. A
  row that will not be minted is reported, an ERROR. One whose minting turns on
  the run's FX rates, or on the order of an umbrella's sub-lines, is a WARNING
  (:class:`TestAPointerAtAFacilityUndrawnRow`, measured on the production path
  by :class:`TestTheGateAgreesWithTheEngineOnAFacilityUndrawnRow` and
  :class:`TestTheGateAgreesWithTheEngineOnAnMofOrShareRow`). A run with a
  reporting scope nets each facility over the drawings it keeps, because the
  scope stage drops the others before any headroom is netted
  (:class:`TestAScopedRunNetsOnlyTheDrawingsItKeeps`,
  :class:`TestTheGateAgreesWithTheEngineOnAScopedRun`). The hierarchy stage
  reads a drawing's mappings one type at a time after the DQ019 re-key, so a
  loan and a contingent sharing a reference under one facility both net; a
  mapping pair listed with more than one type is read either way by the engine
  (the query plan decides), so a row its facility mints is a WARNING
  (:class:`TestTheGateAgreesWithTheEngineOnARepeatedMappingKey`) — counted on
  the rows the hierarchy stage reads, after it has replaced the facility rows
  by the repaired forest and kept each drawing under one root, so a type only
  a dropped row carries leaves the pair settled
  (:class:`TestTheGateAgreesWithTheEngineOnAMappingRowTheHierarchyDrops`).
- A collateral item listed in ``collateral_links`` is allocated by its links, so
  its own pair is not checked while link splitting is on — unless a step that
  runs before the links are expanded reads it anyway (the LTV join for an item
  that is not ``real_estate``, the own-issue gate, the third-party-deposit
  split), in which case it is checked and the finding names that step. A linked
  ``real_estate`` item is not among them: the hierarchy stage reads its property
  through its links (P1.450), so a broken own pair loses nothing and is not
  reported (:class:`TestALinkedRealEstateItemIsReadThroughItsLinks`,
  :class:`TestTheGateAgreesWithTheEngineOnStillReadPairs`). A broken pair only
  the own-issue gate reads is a WARNING: the gate could not run, and whether it
  would have excluded the item turns on the issuer's group, which the input gate
  does not resolve.
- A ``collateral_links`` row at a netting set (``ccr__``) is CRM010: the link
  allocator gives a CCR row no demand and, unlike for a collateral-table
  pointer, the CRM stage raises no CRM025 for it.
- The file path runs the gate twice — configless in the loader, then with the
  configuration at the pipeline entry, keeping only new errors — so a finding
  that turns on the configuration (link splitting, FX conversion, the
  reporting scope) is raised by the configured call alone, and the file path reports exactly what the
  in-memory path does (:class:`TestTheFilePathReportsWhatTheInMemoryPathReports`).

The ``TestTheGateAgreesWithTheEngine*`` classes run the production path in both
regimes and pin that the gate raises an ERROR on an item exactly when the
engine gives it no relief (or, for the own-issue gate, a WARNING exactly when
that gate could not run); every other class calls the input gate alone (no
pipeline). Assertions are absolute: an exact set of (code, field, value)
findings, never a count relative to a baseline.

References:
- ``.claude/LESSONS.md`` B3 (anchor to a source that cannot drift with the
  code: the engine's own ``DIRECT_BENEFICIARY_TYPES``), C11 (adequacy asserted)
- CRR / PS1/26 Art. 111(1): exposure value after specific credit risk adjustments
- CRR / PS1/26 Art. 235: the guarantor's risk weight on the covered part
"""

from __future__ import annotations

import dataclasses
import math
import tempfile
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from tests.fixtures.ccr.golden_ccr_a1 import (
    CCR_A1_COUNTERPARTY_REF,
    CCR_A1_NETTING_SET_ID,
    build_raw_data_bundle_with_ccr_a1,
)
from tests.fixtures.raw_bundle import make_raw_bundle, seal_raw_table
from tests.integration.conftest import (
    make_contingent,
    make_counterparty,
    make_facility,
    make_loan,
    make_rating,
    make_raw_data_bundle,
)

from rwa_calc.contracts.bundles import AggregatedResultBundle, FailedTradesBundle, RawDataBundle
from rwa_calc.contracts.config import CalculationConfig
from rwa_calc.contracts.errors import (
    ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY,
    ERROR_INVALID_COLUMN_VALUE,
    ERROR_MISSING_FIELD,
    ERROR_ORPHAN_REFERENCE,
    ERROR_OWN_ISSUE_COLLATERAL,
    CalculationError,
    ErrorSeverity,
)
from rwa_calc.contracts.validation import validate_bundle_values
from rwa_calc.data.schemas import (
    DF_CONTRIBUTION_SCHEMA,
    DIRECT_BENEFICIARY_TYPES,
    FAILED_TRADE_SCHEMA,
)
from rwa_calc.domain.enums import ReportingBasis
from rwa_calc.engine.crm.haircut_tables import lookup_collateral_haircut
from rwa_calc.engine.loader import DataSourceConfig, ParquetLoader, enforce_schema
from rwa_calc.engine.pipeline import PipelineOrchestrator

#: The two codes the referential gate emits.
_LINK_CODES = {ERROR_ORPHAN_REFERENCE, ERROR_MISSING_FIELD}

#: The production-path tests run under both regimes.
_REGIMES = ("CRR", "B31")

#: The three polymorphic pointer tables and the row key each names an error by.
_KEY = {
    "collateral": "collateral_reference",
    "guarantees": "guarantee_reference",
    "provisions": "provision_reference",
}

#: The levels each table's engine consumer resolves, anchored to the ENGINE's
#: direct-type list rather than to the declaration under test (LESSONS B3).
#: ``guarantee`` is a collateral level only: the Art. 191A(2)(e)(i) look-through
#: re-anchors collateral pledged to a guarantee; guarantees and provisions drop it.
#: The collateral level resolves the REFERENCE, not the election: the item is
#: re-anchored only when that guarantee elects ``funded_only``. Under any other
#: election the firm takes the guarantee alone (Art. 191A(2)(e), last sentence)
#: and the item reaches no exposure by design, so it is not reported.
_RESOLVED_LEVELS = {
    "collateral": {*DIRECT_BENEFICIARY_TYPES, "facility", "counterparty", "guarantee"},
    "guarantees": {*DIRECT_BENEFICIARY_TYPES, "facility", "counterparty"},
    "provisions": {*DIRECT_BENEFICIARY_TYPES, "facility", "counterparty"},
}

#: One existing row per parent table, and the reference a type resolves to.
_EXISTING = {
    "loan": "L1",
    "contingent": "K1",
    "exposure": "L1",
    "facility": "F1",
    "counterparty": "CP1",
    "guarantee": "G0",
}


def _pointer_rows(table: str, pointers: list[tuple[str | None, str | None]]) -> pl.LazyFrame:
    """A ``table`` frame of (beneficiary_type, beneficiary_reference) rows."""
    n = len(pointers)
    frame: dict[str, Any] = {
        _KEY[table]: [f"{table[:3].upper()}{i}" for i in range(n)],
        "beneficiary_type": [kind for kind, _ in pointers],
        "beneficiary_reference": [ref for _, ref in pointers],
    }
    if table == "guarantees":
        frame["guarantor"] = ["CPG"] * n
        frame["amount_covered"] = [1.0] * n
    if table == "collateral":
        frame["collateral_type"] = ["cash"] * n
        frame["market_value"] = [1.0] * n
    if table == "provisions":
        frame["amount"] = [1.0] * n
    return pl.LazyFrame(frame, schema_overrides={"beneficiary_type": pl.String})


def _bundle(
    *,
    loans: tuple[str, ...] = ("L1",),
    contingents: tuple[str, ...] = ("K1",),
    **frames: pl.LazyFrame,
) -> RawDataBundle:
    """Every parent a beneficiary can name, plus the pointer tables given.

    ``G0`` is a guarantee row that exists (so a ``guarantee``-typed pointer at it
    is referentially sound); it protects loan ``L1`` from guarantor ``CPG``.
    """
    frames.setdefault(
        "guarantees",
        pl.LazyFrame(
            {
                "guarantee_reference": ["G0"],
                "guarantor": ["CPG"],
                "amount_covered": [1.0],
                "beneficiary_type": ["loan"],
                "beneficiary_reference": ["L1"],
            }
        ),
    )
    return make_raw_bundle(
        counterparties=pl.LazyFrame(
            {"counterparty_reference": ["CP1", "CPG"], "entity_type": ["corporate", "sovereign"]}
        ),
        loans=pl.LazyFrame(
            {"loan_reference": list(loans), "counterparty_reference": ["CP1"] * len(loans)}
        ),
        contingents=pl.LazyFrame(
            {
                "contingent_reference": list(contingents),
                "counterparty_reference": ["CP1"] * len(contingents),
            }
        ),
        facilities=pl.LazyFrame({"facility_reference": ["F1"], "counterparty_reference": ["CP1"]}),
        **frames,
    )


def _link_findings(
    errors: list[CalculationError], table: str
) -> set[tuple[str, str | None, str | None]]:
    """(code, field, actual value) of every DQ005 / DQ001 the gate raised on ``table``."""
    return {
        (e.code, e.field_name, e.actual_value)
        for e in errors
        if e.code in _LINK_CODES and e.message.startswith(f"[{table}]")
    }


def _gate(table: str, pointers: list[tuple[str | None, str | None]], **bundle: Any) -> set:
    """The link findings on ``table`` when it holds exactly ``pointers``."""
    errors = validate_bundle_values(_bundle(**{table: _pointer_rows(table, pointers)}, **bundle))
    return _link_findings(errors, table)


# =============================================================================
# Orphans — DQ005 on beneficiary_reference
# =============================================================================


_ORPHANS = [
    ("collateral", "loan", "L_TYPO"),
    ("collateral", "contingent", "K_TYPO"),
    ("collateral", "facility", "F_NONE"),
    ("collateral", "counterparty", "C_NONE"),
    ("collateral", "guarantee", "G_NONE"),
    ("guarantees", "loan", "L_TYPO"),
    ("guarantees", "exposure", "L_TYPO"),
    ("guarantees", "facility", "F_NONE"),
    ("guarantees", "counterparty", "C_NONE"),
    ("provisions", "loan", "L_TYPO"),
    ("provisions", "facility", "F_NONE"),
    ("provisions", "counterparty", "C_NONE"),
]


class TestAnOrphanBeneficiaryIsReported:
    """A supplied reference that names no row of its level's table is DQ005."""

    @pytest.mark.parametrize(("table", "kind", "reference"), _ORPHANS)
    def test_orphan_is_dq005_on_beneficiary_reference(
        self, table: str, kind: str, reference: str
    ) -> None:
        # Arrange / Act
        found = _gate(table, [(kind, reference)])

        # Assert
        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", reference)}

    def test_upper_case_type_resolves_as_the_engine_reads_it(self) -> None:
        # The engine lower-cases beneficiary_type before classifying the level.
        assert _gate("guarantees", [("LOAN", "L1"), ("Facility", "F1")]) == set()


# =============================================================================
# The guarantor — a plain single-parent link to counterparties
# =============================================================================


class TestTheGuarantorLink:
    """``guarantees.guarantor`` must name a counterparty (Art. 235 substitution)."""

    def _guarantor_findings(self, guarantor: str | None) -> set:
        frame = pl.LazyFrame(
            {
                "guarantee_reference": ["G9"],
                "guarantor": [guarantor],
                "amount_covered": [1.0],
                "beneficiary_type": ["loan"],
                "beneficiary_reference": ["L1"],
            },
            schema_overrides={"guarantor": pl.String},
        )
        errors = validate_bundle_values(_bundle(guarantees=frame))
        return {
            (e.code, e.actual_value)
            for e in errors
            if e.code in _LINK_CODES and e.field_name == "guarantor"
        }

    def test_an_orphan_guarantor_is_dq005(self) -> None:
        assert self._guarantor_findings("CP_NONE") == {(ERROR_ORPHAN_REFERENCE, "CP_NONE")}

    def test_a_null_guarantor_is_dq001(self) -> None:
        assert self._guarantor_findings(None) == {(ERROR_MISSING_FIELD, None)}

    def test_a_resolving_guarantor_raises_nothing(self) -> None:
        assert self._guarantor_findings("CPG") == set()


# =============================================================================
# Absent links and levels a table does not resolve
# =============================================================================


class TestAbsentAndUnresolvedLevels:
    """Null types and unsupported types follow each table's engine consumer."""

    @pytest.mark.parametrize("table", ["guarantees", "provisions"])
    def test_null_type_on_a_dropping_table_is_dq001_on_beneficiary_type(self, table: str) -> None:
        # guarantees / provisions classify a null type to no level and drop the row.
        assert _gate(table, [(None, "L1")]) == {(ERROR_MISSING_FIELD, "beneficiary_type", None)}

    def test_null_type_on_collateral_falls_back_to_a_direct_pointer(self) -> None:
        # Collateral reads a null type as direct: resolving is silent, an orphan is not.
        assert _gate("collateral", [(None, "L1"), (None, "K1")]) == set()
        assert _gate("collateral", [(None, "L_TYPO")]) == {
            (ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "L_TYPO")
        }

    @pytest.mark.parametrize("table", ["collateral", "guarantees", "provisions"])
    def test_null_reference_is_dq001_on_beneficiary_reference(self, table: str) -> None:
        assert _gate(table, [("loan", None)]) == {
            (ERROR_MISSING_FIELD, "beneficiary_reference", None)
        }

    @pytest.mark.parametrize("table", ["guarantees", "provisions"])
    def test_guarantee_type_is_reported_where_the_engine_drops_it(self, table: str) -> None:
        # G0 exists, so the shared vocabulary would pass this pointer; the engine
        # discards it (no Art. 214 counter-guarantee path, P7.29).
        assert _gate(table, [("guarantee", "G0")]) == {
            (ERROR_ORPHAN_REFERENCE, "beneficiary_type", "guarantee")
        }

    @pytest.mark.parametrize("table", ["guarantees", "provisions"])
    def test_an_out_of_vocabulary_type_is_dq006_and_dq005(self, table: str) -> None:
        # Two facts, two findings: DQ006 (WARNING) says the spelling is not in the
        # vocabulary; DQ005 (ERROR) says the engine therefore drops the row. The
        # warning alone would leave a lost guarantee or provision at WARNING.
        errors = validate_bundle_values(_bundle(**{table: _pointer_rows(table, [("bogus", "L1")])}))

        assert _link_findings(errors, table) == {
            (ERROR_ORPHAN_REFERENCE, "beneficiary_type", "bogus")
        }
        assert {
            (e.code, e.field_name)
            for e in errors
            if e.code == ERROR_INVALID_COLUMN_VALUE and e.message.startswith(f"[{table}]")
        } == {(ERROR_INVALID_COLUMN_VALUE, "beneficiary_type")}


# =============================================================================
# The false-orphan guard — every level the engine resolves passes
# =============================================================================


class TestEveryResolvedLevelPasses:
    """A row at every level each table's engine consumer resolves raises nothing."""

    @pytest.mark.parametrize("table", sorted(_RESOLVED_LEVELS))
    def test_control_spanning_every_level_is_clean(self, table: str) -> None:
        # Arrange
        pointers = [(kind, _EXISTING[kind]) for kind in sorted(_RESOLVED_LEVELS[table])]
        assert {kind for kind, _ in pointers} == _RESOLVED_LEVELS[table], (
            "the control must span every level the table resolves, or a false "
            "orphan on the missing level could not show"
        )

        # Act / Assert
        assert _gate(table, pointers) == set()

    @pytest.mark.parametrize("table", sorted(_RESOLVED_LEVELS))
    def test_direct_types_resolve_across_loans_and_contingents(self, table: str) -> None:
        # The engine's direct join is on exposure_reference whatever the type says.
        pointers = [("loan", "K1"), ("contingent", "L1"), ("exposure", "K1")]
        assert _gate(table, pointers) == set()

    def test_a_direct_pointer_at_a_minted_netting_set_row_resolves(self) -> None:
        # Guarantees apply to CCR rows; the netting set NS is minted as ccr__NS.
        guarantees = seal_raw_table(
            _pointer_rows(
                "guarantees",
                [("exposure", f"ccr__{CCR_A1_NETTING_SET_ID}"), ("exposure", "ccr__NS_TYPO")],
            ).with_columns(pl.lit(CCR_A1_COUNTERPARTY_REF).alias("guarantor")),
            "guarantees",
        )
        bundle = dataclasses.replace(build_raw_data_bundle_with_ccr_a1(), guarantees=guarantees)

        found = _link_findings(validate_bundle_values(bundle), "guarantees")

        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "ccr__NS_TYPO")}

    @pytest.mark.parametrize("table", sorted(_RESOLVED_LEVELS))
    def test_exposure_type_is_not_an_invalid_value(self, table: str) -> None:
        # DIRECT_BENEFICIARY_TYPES holds 'exposure' and the engine applies it, so
        # the categorical gate must not call it invalid (it did: DQ006).
        errors = validate_bundle_values(
            _bundle(**{table: _pointer_rows(table, [("exposure", "L1")])})
        )
        assert [e for e in errors if e.code == ERROR_INVALID_COLUMN_VALUE] == []


# =============================================================================
# A facility's undrawn row — resolved only where the engine will mint it
# =============================================================================


#: Facility books around F1 (owner CP1, GBP), and what a direct pointer at
#: ``F1_UNDRAWN`` gets from the configured gate (FX conversion on): None (it
#: resolves), ERROR (the engine mints no such row) or WARNING (the input cannot
#: settle whether it will).
#: ``engine/hierarchy/facility_undrawn.py::calculate_facility_undrawn`` mints
#: ``F1_UNDRAWN`` only for a root or standalone facility that is not a Multiple
#: Option Facility (its rows are ``_UNDRAWN_<sub>`` / ``_UNDRAWN_RESIDUAL``) or a
#: Facility Share (``@<member>``), and only while the limit exceeds what its loans
#: (drawn; a negative only under a netting agreement) and contingents (nominal,
#: floored at 0) use. A loan or contingent is (reference, amount, currency,
#: counterparty, netting agreement); each maps to F1 unless ``mappings`` says
#: otherwise (parent, child, child_type).
#:
#: "Root or standalone" is decided on the forest
#: ``engine/hierarchy/graph.py::_resolve_facility_forest`` builds: a sub-facility
#: keeps its LOWEST-referenced parent (DQ021), every member of a cycle becomes a
#: root (DQ022), and an edge into a cycle member from outside the cycle is kept.
#: The gate repairs the facility edges exactly as that function does, so a
#: chain or cycle of any length is settled (the ``chain_*`` / ``cycle_*``
#: shapes), and roots a sub-facility at most ten levels up, as
#: ``build_facility_root_lookup`` does (the ``*_truncated_*`` / ``*_deep_*``
#: MOF shapes). ``fx_bound`` marks a shape whose outcome turns on
#: ``apply_fx_conversion``: ``fx_off`` is its finding with conversion off, and
#: the configless loader call reports nothing for it.
def _facility_chain(links: int) -> list[tuple[str, str, str]]:
    """F1 at the foot of ``links`` sub-facility mappings: F1 -> C01 -> ... -> C<links>."""
    tops = [f"C{level:02d}" for level in range(1, links + 1)]
    children = ["F1", *tops[:-1]]
    return [(parent, child, "facility") for parent, child in zip(tops, children, strict=True)]


#: A Multiple Option Facility: F1 (limit 2,000,000) over F1S (1,500,000), which
#: L1 draws 1,000,000 of.
_MOF: dict[str, Any] = {
    "limit": 2e6,
    "loans": [("L1", 1e6, "GBP", "CP1", None)],
    "facilities": ["F1S"],
    "limits": {"F1S": 1.5e6},
    "mappings": [("F1", "F1S", "facility"), ("F1S", "L1", "loan")],
}
#: F1 (limit 2,000,000, undrawn) over two undrawn 1,500,000 sub-lines of one risk type.
_TWO_SUB_LINES: dict[str, Any] = {
    "limit": 2e6,
    "facilities": ["F1A", "F1B"],
    "limits": {"F1A": 1.5e6, "F1B": 1.5e6},
    "mappings": [("F1", "F1A", "facility"), ("F1", "F1B", "facility")],
}
#: A Facility Share: F1 (owner CP1, limit 2,000,000) with L1 drawn 1,000,000 by CP2.
_SHARE: dict[str, Any] = {"limit": 2e6, "loans": [("L1", 1e6, "GBP", "CP2", None)]}


_UNDRAWN_SHAPES: dict[str, dict[str, Any]] = {
    "no_drawings": {"limit": 1e6, "expected": None},
    "headroom": {"limit": 2e6, "loans": [("L1", 1e6, "GBP", "CP1", None)], "expected": None},
    "deposit_netted": {
        "limit": 1e6,
        "loans": [("L1", 1e6, "GBP", "CP1", None), ("L2", -5e5, "GBP", "CP1", "NET1")],
        "expected": None,
    },
    "fully_drawn": {"limit": 1e6, "loans": [("L1", 1e6, "GBP", "CP1", None)], "expected": "error"},
    "deposit_not_netted": {
        "limit": 1e6,
        "loans": [("L1", 1e6, "GBP", "CP1", None), ("L2", -5e5, "GBP", "CP1", None)],
        "expected": "error",
    },
    "contingent_uses_it": {
        "limit": 1e6,
        "contingents": [("K1", 1e6, "GBP", "CP1", None)],
        "expected": "error",
    },
    "no_limit": {"limit": None, "expected": "error"},
    "mof_parent": {
        "limit": 2e6,
        "loans": [("L1", 1e6, "GBP", "CP1", None)],
        "facilities": ["F1S"],
        "mappings": [("F1", "F1S", "facility"), ("F1S", "L1", "loan")],
        "expected": "error",
    },
    "sub_facility": {
        "limit": 2e6,
        "facilities": ["F_ROOT"],
        "mappings": [("F_ROOT", "F1", "facility")],
        "expected": "error",
    },
    "facility_share": {
        "limit": 2e6,
        "loans": [("L1", 1e6, "GBP", "CP2", None)],
        "expected": "error",
    },
    "other_currency": {
        "limit": 2e6,
        "loans": [("L1", 1e6, "EUR", "CP1", None)],
        "expected": "warning",
        "fx_bound": True,
        "fx_off": None,
    },
    "other_currency_using_the_limit_at_face_value": {
        "limit": 1e6,
        "loans": [("L1", 1e6, "EUR", "CP1", None)],
        "expected": "warning",
        "fx_bound": True,
        "fx_off": "error",
    },
    "drawing_shared_with_another_facility": {
        "limit": 2e6,
        "loans": [("L1", 1e6, "GBP", "CP1", None)],
        "facilities": ["F2"],
        "mappings": [("F1", "L1", "loan"), ("F2", "L1", "loan")],
        "expected": "warning",
    },
    "cycle_member": {
        "limit": 2e6,
        "loans": [("L1", 1e6, "GBP", "CP1", None)],
        "facilities": ["F2"],
        "mappings": [("F1", "F2", "facility"), ("F2", "F1", "facility"), ("F1", "L1", "loan")],
        "expected": None,
    },
    "self_loop": {
        "limit": 2e6,
        "mappings": [("F1", "F1", "facility")],
        "expected": None,
    },
    "dropped_second_parent": {
        "limit": 2e6,
        "loans": [("L1", 1e6, "GBP", "CP1", None)],
        "facilities": ["F0", "FS"],
        "mappings": [("F0", "FS", "facility"), ("F1", "FS", "facility"), ("F1", "L1", "loan")],
        "expected": None,
    },
    "kept_lowest_parent": {
        "limit": 2e6,
        "facilities": ["F2", "FS"],
        "mappings": [("F1", "FS", "facility"), ("F2", "FS", "facility")],
        "expected": "error",
    },
    "cycle_member_with_a_sub_facility": {
        "limit": 2e6,
        "facilities": ["F2", "F3"],
        "mappings": [("F1", "F2", "facility"), ("F2", "F1", "facility"), ("F1", "F3", "facility")],
        "expected": "error",
    },
    "sub_facility_of_a_cycle": {
        "limit": 2e6,
        "facilities": ["F2", "F3"],
        "mappings": [("F2", "F3", "facility"), ("F3", "F2", "facility"), ("F2", "F1", "facility")],
        "expected": "error",
    },
    "chain_of_ten": {
        "limit": 2e6,
        "mappings": _facility_chain(10),
        "expected": "error",
    },
    "chain_of_eleven": {
        "limit": 2e6,
        "mappings": _facility_chain(11),
        "expected": "error",
    },
    # F1 -> C01 -> ... -> C11 -> F1: twelve facilities on one cycle, all roots.
    "cycle_of_twelve": {
        "limit": 2e6,
        "mappings": [*_facility_chain(11), ("F1", "C11", "facility")],
        "expected": None,
    },
    # The rows a Multiple Option Facility mints instead: F1 (limit 2,000,000) over
    # sub-line F1S (limit 1,500,000) drawn 1,000,000 by L1. F1 keeps 1,000,000
    # of headroom, F1S 500,000, so F1S takes 500,000 and the residual 500,000.
    "mof_sub_line": {**_MOF, "target": "F1_UNDRAWN_F1S", "expected": None},
    "mof_residual": {**_MOF, "target": "F1_UNDRAWN_RESIDUAL", "expected": None},
    "mof_row_of_no_sub_line": {**_MOF, "target": "F1_UNDRAWN_F9", "expected": "error"},
    "mof_sub_line_fully_drawn": {
        **_MOF, "limits": {"F1S": 1e6}, "target": "F1_UNDRAWN_F1S", "expected": "error",
    },
    "mof_sub_line_without_a_risk_type": {
        **_MOF, "risk_types": {"F1S": None}, "target": "F1_UNDRAWN_F1S", "expected": "error",
    },
    "mof_uncommitted_sub_line_under_a_committed_umbrella": {
        **_MOF, "committed": {"F1S": False}, "target": "F1_UNDRAWN_F1S", "expected": "error",
    },
    "mof_sub_line_of_an_umbrella_without_a_limit": {
        **_MOF, "limit": None, "target": "F1_UNDRAWN_F1S", "expected": None,
    },
    "mof_residual_of_an_umbrella_without_a_limit": {
        **_MOF, "limit": None, "target": "F1_UNDRAWN_RESIDUAL", "expected": "error",
    },
    "mof_residual_one_sub_line_absorbs": {
        "limit": 2e6,
        "facilities": ["F1S"],
        "limits": {"F1S": 3e6},
        "mappings": [("F1", "F1S", "facility")],
        "target": "F1_UNDRAWN_RESIDUAL",
        "expected": "error",
    },
    # Two sub-lines of 1,500,000 under 2,000,000: each is reached whatever the
    # order (2,000,000 exceeds the other's 1,500,000). Under 1,000,000 only the
    # first in conversion-factor order is, which the gate does not read: a
    # WARNING. Where the sub-lines absorb the umbrella, what the residual keeps is
    # floating-point dust in general, so it is a WARNING too.
    "mof_sub_line_reached_in_any_order": {
        **_TWO_SUB_LINES, "target": "F1_UNDRAWN_F1A", "expected": None,
    },
    "mof_sub_line_whose_order_decides": {
        **_TWO_SUB_LINES, "limit": 1e6, "target": "F1_UNDRAWN_F1B", "expected": "warning",
    },
    "mof_residual_two_sub_lines_absorb": {
        **_TWO_SUB_LINES, "limit": 1e6, "target": "F1_UNDRAWN_RESIDUAL", "expected": "warning",
    },
    "mof_sub_line_in_another_currency": {
        **_MOF,
        "currencies": {"F1S": "EUR"},
        "target": "F1_UNDRAWN_F1S",
        "expected": "warning",
        "fx_bound": True,
        "fx_off": None,
    },
    "mof_sub_line_with_a_drawing_shared_with_another_root": {
        **_MOF,
        "facilities": ["F1S", "F2"],
        "mappings": [*_MOF["mappings"], ("F2", "L1", "loan")],
        "target": "F1_UNDRAWN_F1S",
        "expected": "warning",
    },
    # F1 sits eleven levels under C11. The root lookup stops ten levels up, so
    # F1's root is C10 — itself a sub-facility, which mints nothing — and C01,
    # ten levels under C11, is one of C11's own sub-lines.
    "mof_row_of_a_truncated_root": {
        "limit": 2e6,
        "facilities": ["C10"],
        "mappings": _facility_chain(11),
        "target": "C10_UNDRAWN_F1",
        "expected": "error",
    },
    "mof_sub_line_of_a_deep_chain": {
        "limit": 2e6,
        "facilities": ["C01", "C11"],
        "mappings": _facility_chain(11),
        "target": "C11_UNDRAWN_C01",
        "expected": None,
    },
    # A Facility Share's candidate rows: F1 is owned by CP1 and L1 is drawn by
    # CP2, so each member's candidate carries the 1,000,000 headroom.
    "share_candidate": {**_SHARE, "target": "F1_UNDRAWN@CP2", "expected": None},
    "share_owner_candidate": {**_SHARE, "target": "F1_UNDRAWN@CP1", "expected": None},
    "share_candidate_of_no_member": {**_SHARE, "target": "F1_UNDRAWN@CP9", "expected": "error"},
    "share_candidate_fully_drawn": {
        **_SHARE, "limit": 1e6, "target": "F1_UNDRAWN@CP2", "expected": "error",
    },
    "candidate_of_a_facility_with_one_member": {
        "limit": 2e6,
        "loans": [("L1", 1e6, "GBP", "CP1", None)],
        "target": "F1_UNDRAWN@CP1",
        "expected": "error",
    },
    "share_candidate_with_a_drawing_shared_with_another_facility": {
        **_SHARE,
        "facilities": ["F2"],
        "mappings": [("F1", "L1", "loan"), ("F2", "L1", "loan")],
        "target": "F1_UNDRAWN@CP2",
        "expected": "warning",
    },
    # One (child, parent) pair on several mapping rows (review round 3). Where
    # the pair carries ONE type the hierarchy stage reads it once, so two
    # drawings sharing a reference under one facility both net against it: a
    # loan and a contingent (DQ019 — re-keyed X#loan / X#contingent before any
    # join, so each is a pair of its own, and a null-typed copy left on the bare
    # X names neither) use 2,000,000 of F1's 1,500,000, so no row. Where it
    # carries MORE than one type — a typed row and a null- or unknown-typed copy,
    # a loan and a sub-facility row — which row the engine reads is not fixed by
    # the input (Polars may or may not push the type filter below the engine's
    # ``unique(keep="any")``), so every row the facility mints is unsettled: a
    # WARNING, never a pass or an ERROR. L1 is CP2's drawing only if its typed
    # row is read; loan X uses 2,900,000 of F1's 3,000,000 only if its row is.
    "share_candidate_with_a_null_typed_copy_first": {
        **_SHARE,
        "mappings": [("F1", "L1", None), ("F1", "L1", "loan")],
        "target": "F1_UNDRAWN@CP2",
        "expected": "warning",
    },
    "share_candidate_with_an_unknown_typed_copy_last": {
        **_SHARE,
        "mappings": [("F1", "L1", "loan"), ("F1", "L1", "xyz")],
        "target": "F1_UNDRAWN@CP2",
        "expected": "warning",
    },
    "loan_and_contingent_sharing_a_reference": {
        "limit": 1.5e6,
        "loans": [("X", 1e6, "GBP", "CP1", None)],
        "contingents": [("X", 1e6, "GBP", "CP1", None)],
        "mappings": [("F1", "X", "loan"), ("F1", "X", "contingent")],
        "expected": "error",
    },
    "contingent_and_loan_sharing_a_reference": {
        "limit": 1.5e6,
        "loans": [("X", 1e6, "GBP", "CP1", None)],
        "contingents": [("X", 1e6, "GBP", "CP1", None)],
        "mappings": [("F1", "X", "contingent"), ("F1", "X", "loan")],
        "expected": "error",
    },
    "loan_and_contingent_sharing_a_reference_with_a_null_typed_copy": {
        "limit": 1.5e6,
        "loans": [("X", 1e6, "GBP", "CP1", None)],
        "contingents": [("X", 1e6, "GBP", "CP1", None)],
        "mappings": [("F1", "X", None), ("F1", "X", "loan"), ("F1", "X", "contingent")],
        "expected": "error",
    },
    "residual_of_a_loan_sharing_a_sub_line_reference": {
        "limit": 3e6,
        "loans": [("X", 2.9e6, "GBP", "CP1", None)],
        "facilities": ["X"],
        "limits": {"X": 1e6},
        "mappings": [("F1", "X", "facility"), ("F1", "X", "loan")],
        "target": "F1_UNDRAWN_RESIDUAL",
        "expected": "warning",
    },
}  # fmt: skip

_SEVERITY = {"error": ErrorSeverity.ERROR, "warning": ErrorSeverity.WARNING}

#: The shapes whose finding turns on ``apply_fx_conversion``.
_FX_BOUND_SHAPES = frozenset(
    shape for shape, spec in _UNDRAWN_SHAPES.items() if spec.get("fx_bound")
)


def _facility_book(shape: str) -> dict[str, pl.LazyFrame]:
    """The facilities, loans, contingents and mappings of one ``_UNDRAWN_SHAPES`` book."""
    spec = _UNDRAWN_SHAPES[shape]
    loans = spec.get("loans", [])
    contingents = spec.get("contingents", [])
    mappings = spec.get("mappings") or [
        *[("F1", ref, "loan") for ref, *_ in loans],
        *[("F1", ref, "contingent") for ref, *_ in contingents],
    ]
    facilities = ["F1", *spec.get("facilities", [])]
    limits = {"F1": spec["limit"], **spec.get("limits", {})}
    return {
        "facilities": pl.LazyFrame(
            {
                "facility_reference": facilities,
                "counterparty_reference": ["CP1"] * len(facilities),
                "currency": [spec.get("currencies", {}).get(ref, "GBP") for ref in facilities],
                "limit": [limits.get(ref, 1e6) for ref in facilities],
                "risk_type": [
                    spec.get("risk_types", {}).get(ref, "medium_risk") for ref in facilities
                ],
                "committed": [spec.get("committed", {}).get(ref, True) for ref in facilities],
            },
            schema_overrides={"limit": pl.Float64, "risk_type": pl.String},
        ),
        "loans": pl.LazyFrame(
            {
                "loan_reference": [ref for ref, *_ in loans],
                "drawn_amount": [amount for _, amount, *_ in loans],
                "currency": [currency for _, _, currency, *_ in loans],
                "counterparty_reference": [cp for *_, cp, _ in loans],
                "netting_agreement_reference": [net for *_, net in loans],
            },
            schema_overrides={"drawn_amount": pl.Float64, "netting_agreement_reference": pl.String},
        ),
        "contingents": pl.LazyFrame(
            {
                "contingent_reference": [ref for ref, *_ in contingents],
                "nominal_amount": [amount for _, amount, *_ in contingents],
                "currency": [currency for _, _, currency, *_ in contingents],
                "counterparty_reference": [cp for *_, cp, _ in contingents],
            },
            schema_overrides={"nominal_amount": pl.Float64},
        ),
        "facility_mappings": pl.LazyFrame(
            {
                "parent_facility_reference": [parent for parent, _, _ in mappings],
                "child_reference": [child for _, child, _ in mappings],
                "child_type": [kind for _, _, kind in mappings],
            }
        ),
    }


def _undrawn_findings(
    table: str,
    shape: str,
    target: str = "F1_UNDRAWN",
    *,
    regime: str | None = "CRR",
    fx: bool = True,
) -> set:
    """(code, severity) of every finding on ``table``'s pointer at ``target`` in ``shape``.

    ``table`` is a pointer table, or ``collateral_links`` (CRM010) for a link at
    ``target`` from a cash item whose own pair names L1. The gate runs with
    ``regime``'s configuration and ``apply_fx_conversion=fx``; ``regime`` None
    runs it configless, as the file loader does.
    """
    config = (
        None
        if regime is None
        else dataclasses.replace(_regime_config(regime), apply_fx_conversion=fx)
    )
    book = _facility_book(shape)
    counterparties = pl.LazyFrame(
        {
            "counterparty_reference": ["CP1", "CP2", "CPG"],
            "entity_type": ["corporate", "corporate", "sovereign"],
        }
    )
    if table == "collateral_links":
        pointer = {
            "collateral": _pointer_rows("collateral", [("loan", "L1")]).with_columns(
                pl.lit("C1").alias("collateral_reference")
            ),
            "collateral_links": pl.LazyFrame(
                {
                    "collateral_reference": ["C1"],
                    "beneficiary_type": ["exposure"],
                    "beneficiary_reference": [target],
                }
            ),
        }
        codes = {ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY}
        prefix = "[collateral_links]"
    else:
        pointer = {table: _pointer_rows(table, [("exposure", target)])}
        codes = _LINK_CODES
        prefix = f"[{table}]"
    errors = validate_bundle_values(
        make_raw_bundle(counterparties=counterparties, **book, **pointer), config=config
    )
    return {
        (e.code, e.severity)
        for e in errors
        if e.code in codes and e.message.startswith(prefix) and e.field_name != "guarantor"
    }


@pytest.mark.parametrize("table", [*sorted(_RESOLVED_LEVELS), "collateral_links"])
class TestAPointerAtAFacilityUndrawnRow:
    """A direct pointer at ``F1_UNDRAWN`` resolves only where the engine will mint the row.

    The CRM stage's direct join reaches a minted undrawn row, so a guarantee,
    provision, collateral item or link pointed at one IS applied when the row
    exists — and reaches nothing when it does not, which on a fully drawn,
    Multiple Option or Facility Share facility's plain row is always. A pointer
    the input cannot settle (a drawing netted at FX rates, one the hierarchy
    stage may keep under another root, or an umbrella whose sub-lines' order
    decides which of them it reaches) is a WARNING. On the collateral-links
    table the code is CRM010; elsewhere DQ005.
    """

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("shape", sorted(_UNDRAWN_SHAPES))
    def test_the_finding_follows_whether_the_row_is_minted(
        self, table: str, shape: str, regime: str
    ) -> None:
        # Arrange
        expected = _UNDRAWN_SHAPES[shape]["expected"]

        # Act
        found = _undrawn_findings(table, shape, _target(shape), regime=regime)

        # Assert
        assert found == _undrawn_expectation(table, expected)

    @pytest.mark.parametrize("shape", sorted(_UNDRAWN_SHAPES))
    def test_the_configless_loader_call_leaves_an_fx_bound_shape_to_the_pipeline(
        self, table: str, shape: str
    ) -> None:
        # Whether a foreign drawing nets at FX rates or at face value is the
        # run's choice (apply_fx_conversion), and the loader has no
        # configuration: it reports nothing for such a facility, and exactly
        # what the configured call reports for every other one.
        spec = _UNDRAWN_SHAPES[shape]
        expected = None if spec.get("fx_bound") else spec["expected"]

        found = _undrawn_findings(table, shape, _target(shape), regime=None)

        assert found == _undrawn_expectation(table, expected)

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("shape", sorted(_FX_BOUND_SHAPES))
    def test_with_fx_conversion_off_a_foreign_drawing_nets_at_face_value(
        self, table: str, shape: str, regime: str
    ) -> None:
        # The engine nets a drawing at factor 1.0 when FX conversion is off
        # (facility_fx.build_facility_fx): EUR 1,000,000 drawn leaves 1,000,000
        # of a 2,000,000 limit (the row is minted) and none of a 1,000,000 one
        # (it is not, an ERROR).
        expected = _UNDRAWN_SHAPES[shape]["fx_off"]

        found = _undrawn_findings(table, shape, _target(shape), regime=regime, fx=False)

        assert found == _undrawn_expectation(table, expected)

    def test_the_undrawn_row_of_no_facility_names_nothing(self, table: str) -> None:
        assert _undrawn_findings(table, "headroom", target="F9_UNDRAWN") == (
            _undrawn_expectation(table, "error")
        )

    def test_the_shapes_span_every_outcome(self, table: str) -> None:
        # Adequacy (LESSONS C11): a shape table with no WARNING or no resolving
        # case could not show a false orphan or a missing warning, and one with
        # no FX-bound shape of each face-value outcome could not show the
        # configless call over-reporting or the configured call under-reporting.
        assert {spec["expected"] for spec in _UNDRAWN_SHAPES.values()} == {
            None,
            "error",
            "warning",
        }
        assert {_UNDRAWN_SHAPES[shape]["fx_off"] for shape in _FX_BOUND_SHAPES} == {None, "error"}

    def test_every_undrawn_row_form_has_each_outcome(self, table: str) -> None:
        # Adequacy: the base row, a Multiple Option Facility's sub-line and
        # residual rows, and a Facility Share's candidate rows each have a shape
        # that resolves, one that is an ERROR and one that is a WARNING, so a
        # gate that reported every MOF or share row (the defect review round 5
        # found), or passed every one, fails a shape here.
        forms = {
            "base": lambda target: target == "F1_UNDRAWN",
            "sub_line": lambda target: "_UNDRAWN_" in target and "RESIDUAL" not in target,
            "residual": lambda target: target.endswith("_UNDRAWN_RESIDUAL"),
            "candidate": lambda target: "_UNDRAWN@" in target,
        }

        for form, is_form in forms.items():
            outcomes = {
                spec["expected"]
                for shape, spec in _UNDRAWN_SHAPES.items()
                if is_form(_target(shape))
            }
            assert outcomes == {None, "error", "warning"}, form

    def test_the_forest_shapes_span_both_repairs_and_their_controls(self, table: str) -> None:
        # Adequacy: each repair the hierarchy stage makes (DQ021 drops a second
        # parent, DQ022 roots a cycle) has a shape where it frees F1 and a
        # control where F1 stays in the tree, so a gate that read the raw
        # mappings, or one that freed every multi-parent or cyclic facility,
        # fails a shape here. A cycle and a chain longer than ten are settled
        # like any other: the gate repairs the edges as the engine does, with
        # no walk bound of its own.
        freed = {"cycle_member", "self_loop", "dropped_second_parent", "cycle_of_twelve"}
        held = {
            "kept_lowest_parent",
            "cycle_member_with_a_sub_facility",
            "sub_facility_of_a_cycle",
            "chain_of_eleven",
        }

        assert {_UNDRAWN_SHAPES[shape]["expected"] for shape in freed} == {None}
        assert {_UNDRAWN_SHAPES[shape]["expected"] for shape in held} == {"error"}


def _target(shape: str) -> str:
    """The undrawn reference a shape's pointer names: ``F1_UNDRAWN`` unless it says."""
    return _UNDRAWN_SHAPES[shape].get("target", "F1_UNDRAWN")


def _undrawn_expectation(table: str, expected: str | None) -> set:
    """The (code, severity) set ``_undrawn_findings`` returns for an expected outcome."""
    if expected is None:
        return set()
    code = (
        ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY
        if table == "collateral_links"
        else ERROR_ORPHAN_REFERENCE
    )
    return {(code, _SEVERITY[expected])}


# =============================================================================
# A scoped run nets a facility over the drawings it keeps
# =============================================================================


#: GRP (the root) over BANK_A, which books BOOK_A, and BANK_B, which books BOOK_B.
_REGISTRY = {
    "reporting_entities": pl.LazyFrame(
        {
            "entity_reference": ["GRP", "BANK_A", "BANK_B"],
            "parent_entity_reference": [None, "GRP", "GRP"],
        },
        schema_overrides={"parent_entity_reference": pl.String},
    ),
    "book_entity_mappings": pl.LazyFrame(
        {"book_code": ["BOOK_A", "BOOK_B"], "reporting_entity_reference": ["BANK_A", "BANK_B"]}
    ),
}

#: The configured runs a scoped shape is gated under: no reporting scope,
#: BANK_A's individual submission, GRP's consolidated one.
_SCOPES = {
    "unscoped": (None, None),
    "bank_a_solo": ("BANK_A", ReportingBasis.INDIVIDUAL),
    "group_consolidated": ("GRP", ReportingBasis.CONSOLIDATED),
}

#: Shapes whose undrawn row turns on the reporting scope. Facilities are
#: (reference, limit, book); loans (reference, drawn, book, intragroup tag,
#: borrower); every facility is owned by CP1. ``expected`` is the finding per
#: run — ``configless`` the loader's call, which has no scope to apply and so
#: leaves every scope-dependent row to the configured call.
_SCOPED_SHAPES: dict[str, dict[str, Any]] = {
    # F1 (BOOK_A, limit 1,000,000) fully drawn by L1, booked by BANK_B: BANK_A's
    # solo run drops L1 before the hierarchy stage nets F1, so F1 keeps
    # 1,000,000 of headroom and mints F1_UNDRAWN; the group keeps both.
    "drawing_booked_by_another_entity": {
        "facilities": [("F1", 1e6, "BOOK_A")],
        "loans": [("L1", 1e6, "BOOK_B", None, "CP1")],
        "target": "F1_UNDRAWN",
        "expected": {
            "configless": None,
            "unscoped": "error",
            "bank_a_solo": None,
            "group_consolidated": "error",
        },
    },
    # The control: L1 booked with F1 shares its fate in every run.
    "drawing_booked_with_the_facility": {
        "facilities": [("F1", 1e6, "BOOK_A")],
        "loans": [("L1", 1e6, "BOOK_A", None, "CP1")],
        "target": "F1_UNDRAWN",
        "expected": {
            "configless": "error",
            "unscoped": "error",
            "bank_a_solo": "error",
            "group_consolidated": "error",
        },
    },
    # L1 is a claim on BANK_B: a consolidated run eliminates it, a solo run keeps it.
    "drawing_intragroup_to_a_member": {
        "facilities": [("F1", 1e6, "BOOK_A")],
        "loans": [("L1", 1e6, "BOOK_A", "BANK_B", "CP1")],
        "target": "F1_UNDRAWN",
        "expected": {
            "configless": None,
            "unscoped": "error",
            "bank_a_solo": "error",
            "group_consolidated": None,
        },
    },
    # F1 (limit 2,000,000) is a Facility Share only through CP2's L1, booked by
    # BANK_B: BANK_A's solo run sees one member, so the plain row is minted and
    # the candidate rows are not.
    "share_member_booked_elsewhere_plain_row": {
        "facilities": [("F1", 2e6, "BOOK_A")],
        "loans": [("L1", 1e6, "BOOK_B", None, "CP2")],
        "target": "F1_UNDRAWN",
        "expected": {
            "configless": None,
            "unscoped": "error",
            "bank_a_solo": None,
            "group_consolidated": "error",
        },
    },
    "share_member_booked_elsewhere_candidate_row": {
        "facilities": [("F1", 2e6, "BOOK_A")],
        "loans": [("L1", 1e6, "BOOK_B", None, "CP2")],
        "target": "F1_UNDRAWN@CP2",
        "expected": {
            "configless": None,
            "unscoped": None,
            "bank_a_solo": "error",
            "group_consolidated": None,
        },
    },
    # Sub-line F1S is booked by BANK_B: BANK_A's solo run drops it from the
    # waterfall, so F1_UNDRAWN_F1S is not minted there.
    "mof_sub_line_booked_elsewhere": {
        "facilities": [("F1", 2e6, "BOOK_A"), ("F1S", 1.5e6, "BOOK_B")],
        "loans": [("L1", 1e6, "BOOK_A", None, "CP1")],
        "mappings": [("F1", "F1S", "facility"), ("F1S", "L1", "loan")],
        "target": "F1_UNDRAWN_F1S",
        "expected": {
            "configless": None,
            "unscoped": None,
            "bank_a_solo": "error",
            "group_consolidated": None,
        },
    },
}


def _scoped_bundle(shape: str, table: str) -> RawDataBundle:
    """One ``_SCOPED_SHAPES`` book, the registry, and ``table``'s pointer at its target."""
    spec = _SCOPED_SHAPES[shape]
    facilities = spec["facilities"]
    loans = spec["loans"]
    mappings = spec.get("mappings") or [("F1", ref, "loan") for ref, *_ in loans]
    target = spec["target"]
    if table == "collateral_links":
        pointer = {
            "collateral": _pointer_rows("collateral", [("counterparty", "CP1")]).with_columns(
                pl.lit("C1").alias("collateral_reference")
            ),
            "collateral_links": pl.LazyFrame(
                {
                    "collateral_reference": ["C1"],
                    "beneficiary_type": ["exposure"],
                    "beneficiary_reference": [target],
                }
            ),
        }
    else:
        pointer = {table: _pointer_rows(table, [("exposure", target)])}
    return make_raw_bundle(
        counterparties=pl.LazyFrame(
            {
                "counterparty_reference": ["CP1", "CP2", "CPG"],
                "entity_type": ["corporate", "corporate", "sovereign"],
            }
        ),
        facilities=pl.LazyFrame(
            {
                "facility_reference": [ref for ref, _, _ in facilities],
                "limit": [limit for _, limit, _ in facilities],
                "book_code": [book for _, _, book in facilities],
                "counterparty_reference": ["CP1"] * len(facilities),
                "currency": ["GBP"] * len(facilities),
                "risk_type": ["medium_risk"] * len(facilities),
            }
        ),
        loans=pl.LazyFrame(
            {
                "loan_reference": [ref for ref, *_ in loans],
                "drawn_amount": [drawn for _, drawn, *_ in loans],
                "book_code": [book for _, _, book, _, _ in loans],
                "intragroup_entity_reference": [tag for *_, tag, _ in loans],
                "counterparty_reference": [cp for *_, cp in loans],
                "currency": ["GBP"] * len(loans),
            },
            schema_overrides={"intragroup_entity_reference": pl.String},
        ),
        facility_mappings=pl.LazyFrame(
            {
                "parent_facility_reference": [parent for parent, _, _ in mappings],
                "child_reference": [child for _, child, _ in mappings],
                "child_type": [kind for _, _, kind in mappings],
            }
        ),
        **_REGISTRY,
        **pointer,
    )


def _scoped_config(regime: str, scope: str) -> CalculationConfig:
    entity, basis = _SCOPES[scope]
    return dataclasses.replace(
        _regime_config(regime), reporting_entity=entity, reporting_basis=basis
    )


def _scoped_findings(table: str, shape: str, config: CalculationConfig | None) -> set:
    """(code, severity) of every finding on ``table``'s pointer in a scoped shape."""
    errors = validate_bundle_values(_scoped_bundle(shape, table), config=config)
    codes = (
        {ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY} if table == "collateral_links" else _LINK_CODES
    )
    return {
        (e.code, e.severity)
        for e in errors
        if e.code in codes and e.message.startswith(f"[{table}]") and e.field_name != "guarantor"
    }


@pytest.mark.parametrize("table", ["guarantees", "collateral_links"])
@pytest.mark.parametrize("shape", sorted(_SCOPED_SHAPES))
class TestAScopedRunNetsOnlyTheDrawingsItKeeps:
    """The scope stage drops lending rows BEFORE the hierarchy stage nets headroom.

    ``engine/scope/resolver.py::_filter_bundle`` keeps a facility, loan or
    contingent by its ``book_code`` and, on a consolidated run, drops one tagged
    intragroup to a member — and the hierarchy stage then nets each facility over
    the drawings that are left. So whether an undrawn row is minted turns on the
    run's reporting scope wherever a drawing or sub-facility is booked or tagged
    differently from its facility. The configured call nets over the rows the
    run keeps; the configless loader call, which has no scope, reports none of
    those rows (review round 5: it raised an ERROR on a row BANK_A's solo run
    mints and applies the guarantee to).
    """

    @pytest.mark.parametrize("regime", _REGIMES)
    @pytest.mark.parametrize("scope", sorted(_SCOPES))
    def test_the_configured_call_nets_the_drawings_the_run_keeps(
        self, table: str, shape: str, scope: str, regime: str
    ) -> None:
        # Arrange
        expected = _SCOPED_SHAPES[shape]["expected"][scope]

        # Act
        found = _scoped_findings(table, shape, _scoped_config(regime, scope))

        # Assert
        assert found == _undrawn_expectation(table, expected)

    def test_the_configless_call_leaves_a_scope_dependent_row_to_the_pipeline(
        self, table: str, shape: str
    ) -> None:
        expected = _SCOPED_SHAPES[shape]["expected"]["configless"]

        assert _scoped_findings(table, shape, None) == _undrawn_expectation(table, expected)

    def test_the_shapes_move_with_the_scope(self, table: str, shape: str) -> None:
        # Adequacy: every shape but the control has runs that disagree, so a
        # gate that ignored the scope, or applied the full input everywhere,
        # fails at least one run of it; the control pins that a drawing booked
        # with its facility is never left to the pipeline.
        outcomes = _SCOPED_SHAPES[shape]["expected"]
        moves = len({outcomes[scope] for scope in _SCOPES}) > 1

        assert moves is (shape != "drawing_booked_with_the_facility")


# =============================================================================
# DQ019-colliding references — the type decides
# =============================================================================


class TestACollidingReference:
    """X1 is both a loan and a contingent, so the hierarchy stage re-keys it by type."""

    @pytest.mark.parametrize("table", sorted(_RESOLVED_LEVELS))
    def test_a_typed_pointer_follows_its_row(self, table: str) -> None:
        found = _gate(
            table, [("loan", "X1"), ("contingent", "X1")], loans=("X1",), contingents=("X1",)
        )
        assert found == set()

    @pytest.mark.parametrize("table", sorted(_RESOLVED_LEVELS))
    def test_an_untyped_pointer_matches_neither_row(self, table: str) -> None:
        found = _gate(table, [("exposure", "X1")], loans=("X1",), contingents=("X1",))
        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "X1")}

    def test_a_null_typed_collateral_pointer_matches_neither_row(self) -> None:
        found = _gate("collateral", [(None, "X1")], loans=("X1",), contingents=("X1",))
        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "X1")}

    def test_a_pointer_typed_for_the_other_table_does_not_resolve(self) -> None:
        # Y1 is a loan AND an equity exposure (DQ019) but no contingent. Off a
        # collision 'contingent':Y1 would resolve to the loan; here the hierarchy
        # stage re-keys it to Y1#contingent, which names no row.
        equity = pl.LazyFrame({"exposure_reference": ["Y1"], "counterparty_reference": ["CP1"]})
        errors = validate_bundle_values(
            _bundle(
                guarantees=_pointer_rows("guarantees", [("contingent", "Y1"), ("loan", "Y1")]),
                loans=("Y1",),
                equity_exposures=equity,
            )
        )

        assert _link_findings(errors, "guarantees") == {
            (ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "Y1")
        }

    @pytest.mark.parametrize(
        ("table", "expected"),
        [
            # Re-keyed to X1#loan (the re-key strips), then read as an
            # unrecognised type, which collateral reads as a direct pointer.
            ("collateral", set()),
            # Guarantees and provisions drop the unrecognised type outright.
            ("guarantees", {(ERROR_ORPHAN_REFERENCE, "beneficiary_type", " loan")}),
            ("provisions", {(ERROR_ORPHAN_REFERENCE, "beneficiary_type", " loan")}),
        ],
    )
    def test_a_padded_type_is_rekeyed_stripped_and_read_unstripped(
        self, table: str, expected: set
    ) -> None:
        found = _gate(table, [(" loan", "X1")], loans=("X1",), contingents=("X1",))

        assert found == expected

    def test_a_padded_type_reaches_no_row_of_another_type(self) -> None:
        # Y1 is a loan AND an equity exposure (DQ019) but no contingent.
        # ' contingent' is re-keyed to Y1#contingent, which names no row, so the
        # collateral item reaches nothing although loan Y1 exists; ' loan' is
        # re-keyed to Y1#loan and secures it.
        equity = pl.LazyFrame({"exposure_reference": ["Y1"], "counterparty_reference": ["CP1"]})
        errors = validate_bundle_values(
            _bundle(
                collateral=_pointer_rows("collateral", [(" contingent", "Y1"), (" loan", "Y1")]),
                loans=("Y1",),
                equity_exposures=equity,
            )
        )

        assert {
            (e.code, e.actual_value, e.exposure_reference)
            for e in errors
            if e.code in _LINK_CODES and e.message.startswith("[collateral]")
        } == {(ERROR_ORPHAN_REFERENCE, "Y1", "COL0")}


# =============================================================================
# CRM010 — the collateral_links table reads the same per-table universe
# =============================================================================


class TestCollateralLinksShareTheBuilder:
    """CRM010 resolves link beneficiaries the way the link allocator does."""

    def _crm010(self, kind: str | None, reference: str) -> list[CalculationError]:
        links = pl.LazyFrame(
            {
                "collateral_reference": ["C1"],
                "beneficiary_type": [kind],
                "beneficiary_reference": [reference],
            },
            schema_overrides={"beneficiary_type": pl.String},
        )
        bundle = _bundle(
            collateral=_pointer_rows("collateral", [("loan", "L1")]).with_columns(
                pl.lit("C1").alias("collateral_reference")
            ),
            collateral_links=links,
        )
        return [
            e
            for e in validate_bundle_values(bundle)
            if e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY
        ]

    def test_a_loan_typed_link_at_a_contingent_resolves(self) -> None:
        assert self._crm010("loan", "K1") == []

    def test_a_null_typed_link_falls_back_to_direct(self) -> None:
        assert self._crm010(None, "L1") == []

    def test_a_guarantee_typed_link_is_never_used_and_is_reported(self) -> None:
        # The look-through re-anchors the collateral TABLE only (before links are
        # expanded), so a guarantee-typed link reaches no exposure.
        assert len(self._crm010("guarantee", "G0")) == 1


# =============================================================================
# The gate agrees with the engine — production path, both regimes
# =============================================================================


#: (beneficiary_type, beneficiary_reference, contingent_reference, flagged, RWA).
#: The book is loan L* (1,000,000 drawn) + one contingent (500,000 full risk),
#: corporate unrated at 100%; the guarantee is 1,000,000 from a CQS 1 sovereign
#: (0%). Unguaranteed RWA is 1,500,000; on the loan 500,000; on the contingent
#: 1,000,000. ``flagged`` is a DQ005 / DQ001 naming the guarantee.
_AGREEMENT = {
    "loan_typed_at_contingent": ("loan", "K1", "K1", False, 1_000_000.0),
    "exposure_typed_at_loan": ("exposure", "L1", "K1", False, 500_000.0),
    "orphan_loan": ("loan", "L_TYPO", "K1", True, 1_500_000.0),
    "null_type": (None, "L1", "K1", True, 1_500_000.0),
    "untyped_at_colliding_reference": ("exposure", "L1", "L1", True, 1_500_000.0),
    "typed_at_colliding_reference": ("loan", "L1", "L1", False, 500_000.0),
}


def _config(regime: str) -> CalculationConfig:
    if regime == "CRR":
        return CalculationConfig.crr(reporting_date=date(2026, 6, 30))
    return CalculationConfig.basel_3_1(reporting_date=date(2027, 6, 30))


@cache
def _guarantee_run(
    regime: str, kind: str | None, reference: str, contingent_reference: str
) -> AggregatedResultBundle:
    bundle = make_raw_data_bundle(
        counterparties=[
            make_counterparty(),
            make_counterparty(
                counterparty_reference="UKGOV",
                entity_type="sovereign",
                annual_revenue=None,
                total_assets=None,
            ),
        ],
        loans=[make_loan(loan_reference="L1", drawn_amount=1e6, interest=0.0)],
        contingents=[
            make_contingent(contingent_reference=contingent_reference, nominal_amount=5e5)
        ],
        facilities=[make_facility(facility_reference="F1", limit=0.0)],
        facility_mappings=[],
        ratings=[
            make_rating(
                rating_reference="RG",
                counterparty_reference="UKGOV",
                rating_type="external",
                rating_agency="SP",
                rating_value="AA",
                cqs=1,
                pd=None,
            )
        ],
    )
    guarantees = seal_raw_table(
        pl.LazyFrame(
            {
                "guarantee_reference": ["G1"],
                "guarantor": ["UKGOV"],
                "amount_covered": [1_000_000.0],
                "beneficiary_type": [kind],
                "beneficiary_reference": [reference],
                "currency": ["GBP"],
                "maturity_date": [date(2030, 1, 1)],
            },
            schema_overrides={"beneficiary_type": pl.String},
        ),
        "guarantees",
    )
    return PipelineOrchestrator().run_with_data(
        dataclasses.replace(bundle, guarantees=guarantees), _config(regime)
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("case", sorted(_AGREEMENT))
class TestTheGateAgreesWithTheEngine:
    """The gate flags a guarantee exactly when the engine gives it no relief."""

    def test_rwa_is_the_hand_calculation(self, regime: str, case: str) -> None:
        kind, reference, contingent, _, expected_rwa = _AGREEMENT[case]

        ledger = _guarantee_run(regime, kind, reference, contingent).results.collect()

        assert ledger["rwa_final"].sum() == pytest.approx(expected_rwa)

    def test_flagged_exactly_when_no_relief(self, regime: str, case: str) -> None:
        kind, reference, contingent, flagged, _ = _AGREEMENT[case]

        errors = _guarantee_run(regime, kind, reference, contingent).errors
        named = [
            e
            for e in errors
            if e.code in _LINK_CODES
            and e.message.startswith("[guarantees]")
            and e.exposure_reference == "G1"
        ]

        assert bool(named) is flagged


# =============================================================================
# Collateral the link table allocates — the row's own pointer is not read
# =============================================================================


def _linked_collateral_bundle(
    kind: str | None,
    reference: str | None,
    *,
    extra_collateral: tuple[dict[str, Any], ...] = (),
    links: bool = True,
    **item_fields: Any,
) -> RawDataBundle:
    """Cash item C1 (1,000,000) linked to LN_A and LN_B, with its own pair as given.

    LN_A is lent to a UK sovereign (0%), LN_B to an unrated corporate (100%),
    1,000,000 each with no interest; the link allocator fills the denser LN_B
    first, so with the links in force LN_B is fully secured. ``item_fields``
    override C1's own columns (its type, issuer, holder, LTV); ``links=False``
    supplies no ``collateral_links`` table.
    """
    bundle = make_raw_data_bundle(
        counterparties=[
            make_counterparty(
                counterparty_reference="CP_A",
                entity_type="sovereign",
                annual_revenue=None,
                total_assets=None,
            ),
            make_counterparty(counterparty_reference="CP_B"),
        ],
        facilities=[
            make_facility(facility_reference="FAC_A", counterparty_reference="CP_A", limit=0.0),
            make_facility(facility_reference="FAC_B", counterparty_reference="CP_B", limit=0.0),
        ],
        loans=[
            make_loan(loan_reference="LN_A", counterparty_reference="CP_A", interest=0.0),
            make_loan(loan_reference="LN_B", counterparty_reference="CP_B", interest=0.0),
        ],
    )
    item = {
        "collateral_reference": "C1",
        "collateral_type": "cash",
        "currency": "GBP",
        "market_value": 1_000_000.0,
        "beneficiary_type": kind,
        "beneficiary_reference": reference,
        "is_eligible_financial_collateral": True,
        **item_fields,
    }
    collateral = pl.LazyFrame(
        [item, *extra_collateral],
        schema_overrides={"beneficiary_type": pl.String, "beneficiary_reference": pl.String},
    )
    bundle = dataclasses.replace(bundle, collateral=seal_raw_table(collateral, "collateral"))
    if not links:
        return bundle
    link_rows = pl.LazyFrame(
        {
            "collateral_reference": ["C1", "C1"],
            "beneficiary_type": ["loan", "loan"],
            "beneficiary_reference": ["LN_A", "LN_B"],
        }
    )
    return dataclasses.replace(
        bundle, collateral_links=seal_raw_table(link_rows, "collateral_links")
    )


#: The item's own (beneficiary_type, beneficiary_reference): absent, and stale.
_LINKED_OWN_POINTERS = {"null": (None, None), "stale": ("loan", "LN_OLD")}


class TestALinkedCollateralItem:
    """An item listed in ``collateral_links`` is allocated by its links, not its own pair.

    ``link_allocation.py::allocate_links`` removes every linked item from the
    pass-through and rebuilds it from the link rows, so the CRM allocation does
    not read the item's own ``beneficiary_type`` / ``beneficiary_reference``
    while link splitting is on; the links are checked by CRM010. Reporting the
    pair of a plain cash item would say it gives no relief when its links give
    it. Items some OTHER step reads by their own pair are
    :class:`TestALinkedItemWhoseOwnPairIsStillRead`'s.
    """

    @pytest.mark.parametrize("configured", [True, False])
    @pytest.mark.parametrize("own", sorted(_LINKED_OWN_POINTERS))
    def test_its_own_pointer_is_not_checked(self, own: str, configured: bool) -> None:
        # Arrange
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own])
        config = CalculationConfig.crr(reporting_date=date(2026, 6, 30)) if configured else None

        # Act
        found = _link_findings(validate_bundle_values(bundle, config=config), "collateral")

        # Assert
        assert found == set()

    def test_an_unlinked_item_beside_it_is_still_checked(self) -> None:
        # The skip is per item, not per table: C2 is in no link row.
        unlinked = {
            "collateral_reference": "C2",
            "collateral_type": "cash",
            "currency": "GBP",
            "market_value": 1.0,
            "beneficiary_type": "loan",
            "beneficiary_reference": "LN_OLD",
            "is_eligible_financial_collateral": True,
        }
        bundle = _linked_collateral_bundle(None, None, extra_collateral=(unlinked,))

        found = _link_findings(validate_bundle_values(bundle), "collateral")

        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "LN_OLD")}

    @pytest.mark.parametrize(
        ("own", "expected"),
        [
            ("null", {(ERROR_MISSING_FIELD, "beneficiary_reference", None)}),
            ("stale", {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "LN_OLD")}),
        ],
    )
    def test_its_own_pointer_is_checked_when_link_splitting_is_off(
        self, own: str, expected: set
    ) -> None:
        # With splitting off the CRM stage ignores the links table and reads
        # the item's own pair, so a broken pair is a lost item again.
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own])
        config = CalculationConfig.crr(
            reporting_date=date(2026, 6, 30), enable_collateral_link_splitting=False
        )

        found = _link_findings(validate_bundle_values(bundle, config=config), "collateral")

        assert found == expected


#: The steps that read a LINKED item's own pair anyway, each keyed to the item
#: columns that make it read the row, a phrase its reason must carry, and the
#: severity of a broken pair. Every step but the own-issue gate loses the item's
#: effect outright, so its finding is an ERROR. The own-issue gate only COULD
#: NOT RUN: it excludes the item when the issuer is the obligor or in its group,
#: which the input gate cannot resolve, so its finding is a WARNING.
#: - the hierarchy stage's LTV join (``add_collateral_ltv``) reads a row
#:   carrying a ``property_ltv`` by its own pair unless it is a ``real_estate``
#:   item, which it reads through its links (P1.450; see
#:   :data:`_LINKED_REAL_ESTATE`);
#: - the own-issue gate (CRM015; the Art. 207(2) bar on securities issued by the
#:   obligor or its group) reads any row with an issuer
#:   (``processor.py::_apply_own_issue_collateral_gate``, step 3.6);
#: - the Art. 232(1) third-party-deposit split takes a cash / deposit row with a
#:   holder out of the collateral (step 3.65).
#: All three run before the links are expanded (step 3.7) or never see them.
_STILL_READ = {
    "property_ltv": (
        {"collateral_type": "other_physical", "property_ltv": 0.5},
        "property_ltv",
        ErrorSeverity.ERROR,
    ),
    "own_issue": (
        {"collateral_type": "bond", "issuer_type": "corporate", "issuer_cqs": 1,
         "issuer_counterparty_reference": "CP_B"},
        "could not run",
        ErrorSeverity.WARNING,
    ),
    "third_party_deposit": (
        {"collateral_type": "cash", "held_by_counterparty_reference": "CP_A"},
        "Art. 232(1)",
        ErrorSeverity.ERROR,
    ),
}  # fmt: skip

#: The configured gate, link splitting on (the default).
_LINKS_ON = CalculationConfig.crr(reporting_date=date(2026, 6, 30))


class TestALinkedItemWhoseOwnPairIsStillRead:
    """A linked item is still checked where a step before the link split reads its pair.

    The link allocator supersedes the item's own pair only for the CRM
    ALLOCATION. The hierarchy stage's LTV join (for an item that is not
    ``real_estate``), the own-issue gate (Art. 207(2)) and the Art. 232(1)
    third-party-deposit split read it first, from the collateral table, and
    never read the links — a broken pair there loses the item's effect or lets
    own-issued collateral through
    (:class:`TestTheGateAgreesWithTheEngineOnStillReadPairs` measures the
    own-issue gate). The finding's reason names that step, not the CRM relief
    the links do give. All of that holds only while link splitting is on, so
    these run the configured gate; the configless loader call leaves a listed
    item to it (:meth:`test_the_configless_call_leaves_it_to_the_pipeline`). A
    linked ``real_estate`` item is read through its links
    (:class:`TestALinkedRealEstateItemIsReadThroughItsLinks`).
    """

    @pytest.mark.parametrize("reader", sorted(_STILL_READ))
    @pytest.mark.parametrize(
        ("own", "expected"),
        [
            ("null", {(ERROR_MISSING_FIELD, "beneficiary_reference", None)}),
            ("stale", {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "LN_OLD")}),
        ],
    )
    def test_its_broken_own_pair_is_reported(self, reader: str, own: str, expected: set) -> None:
        # Arrange
        fields, _, _ = _STILL_READ[reader]
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own], **fields)

        # Act
        found = _link_findings(validate_bundle_values(bundle, config=_LINKS_ON), "collateral")

        # Assert
        assert found == expected

    @pytest.mark.parametrize("reader", sorted(_STILL_READ))
    @pytest.mark.parametrize("own", sorted(_LINKED_OWN_POINTERS))
    def test_the_configless_call_leaves_it_to_the_pipeline(self, reader: str, own: str) -> None:
        # Whether the item's own pair is read as a plain pointer (splitting off)
        # or as one a step still reads (splitting on) is the run's choice, and
        # the two findings are worded differently: the loader, which has no
        # configuration, reports neither, so the file path cannot carry both.
        fields, _, _ = _STILL_READ[reader]
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own], **fields)

        assert _link_findings(validate_bundle_values(bundle), "collateral") == set()

    @pytest.mark.parametrize("reader", sorted(_STILL_READ))
    def test_the_reason_names_the_step_that_reads_it(self, reader: str) -> None:
        fields, phrase, _ = _STILL_READ[reader]
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS["stale"], **fields)

        [error] = [
            e
            for e in validate_bundle_values(bundle, config=_LINKS_ON)
            if e.code in _LINK_CODES and e.message.startswith("[collateral]")
        ]

        assert "collateral_links" in error.message
        assert phrase in error.message
        assert phrase in (error.regulatory_reference or "")

    @pytest.mark.parametrize("reader", sorted(_STILL_READ))
    @pytest.mark.parametrize("own", sorted(_LINKED_OWN_POINTERS))
    def test_the_severity_says_whether_the_loss_is_certain(self, reader: str, own: str) -> None:
        # Arrange
        fields, _, severity = _STILL_READ[reader]
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own], **fields)

        # Act
        severities = {
            e.severity
            for e in validate_bundle_values(bundle, config=_LINKS_ON)
            if e.code in _LINK_CODES and e.message.startswith("[collateral]")
        }

        # Assert
        assert severities == {severity}

    def test_a_decisive_step_beside_the_own_issue_gate_keeps_it_an_error(self) -> None:
        # An item with a property_ltv and an issuer is read by both: the LTV
        # join's loss is certain, so the finding stays an ERROR and names both.
        fields = {**_STILL_READ["property_ltv"][0], "issuer_counterparty_reference": "CP_B"}
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS["stale"], **fields)

        [error] = [
            e
            for e in validate_bundle_values(bundle, config=_LINKS_ON)
            if e.code in _LINK_CODES and e.message.startswith("[collateral]")
        ]

        assert error.severity == ErrorSeverity.ERROR
        assert "property_ltv" in error.message
        assert "could not run" in error.message

    @pytest.mark.parametrize("reader", sorted(_STILL_READ))
    def test_a_resolving_own_pair_is_clean(self, reader: str) -> None:
        # Adequacy: the item is sound once its own pair names its exposure.
        fields, _, _ = _STILL_READ[reader]
        bundle = _linked_collateral_bundle("loan", "LN_B", **fields)

        assert (
            _link_findings(validate_bundle_values(bundle, config=_LINKS_ON), "collateral") == set()
        )

    def test_a_bond_with_a_holder_is_not_a_third_party_deposit(self) -> None:
        # The split takes only cash / deposit rows (THIRD_PARTY_DEPOSIT_COLLATERAL_TYPES);
        # a held bond with no issuer is allocated by its links, so its pair is unread.
        bundle = _linked_collateral_bundle(
            None,
            None,
            collateral_type="bond",
            issuer_type="corporate",
            issuer_cqs=1,
            held_by_counterparty_reference="CP_A",
        )

        assert (
            _link_findings(validate_bundle_values(bundle, config=_LINKS_ON), "collateral") == set()
        )


#: A linked ``real_estate`` item, without and with a supplied ``property_ltv``.
#: With link splitting on the hierarchy stage's property enrichment (coverage,
#: LTV join, derived LTV) reads it through its links and drops its own pair
#: (P1.450, ``engine/hierarchy/re_links.py::expand_real_estate_links``), so no
#: step reads the pair before the allocator does.
_LINKED_REAL_ESTATE = {
    "no_ltv": {"collateral_type": "real_estate", "property_type": "residential"},
    "ltv_supplied": {
        "collateral_type": "real_estate",
        "property_type": "residential",
        "property_ltv": 0.5,
    },
}

#: The configured gate with link splitting off: the links table is ignored.
_LINKS_OFF = CalculationConfig.crr(
    reporting_date=date(2026, 6, 30), enable_collateral_link_splitting=False
)


class TestALinkedRealEstateItemIsReadThroughItsLinks:
    """A linked real-estate item's broken own pair is not reported while splitting is on.

    Review round 6, F1: the gate used to treat the property coverage and LTV as
    readers of the own pair, and raised an ERROR saying the property was lost
    when P1.450 had made the hierarchy read it through its links (measured in
    :class:`TestTheGateAgreesWithTheEngineOnStillReadPairs`: the linked loan
    keeps the real-estate weight). The pair is checked again where a step that
    still reads it does — the own-issue gate — and when splitting is off.
    """

    @pytest.mark.parametrize("item", sorted(_LINKED_REAL_ESTATE))
    @pytest.mark.parametrize("own", sorted(_LINKED_OWN_POINTERS))
    def test_its_broken_own_pair_is_not_reported(self, item: str, own: str) -> None:
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own], **_LINKED_REAL_ESTATE[item])

        found = _link_findings(validate_bundle_values(bundle, config=_LINKS_ON), "collateral")

        assert found == set()

    @pytest.mark.parametrize("item", sorted(_LINKED_REAL_ESTATE))
    @pytest.mark.parametrize(
        ("own", "expected"),
        [
            ("null", {(ERROR_MISSING_FIELD, "beneficiary_reference", None)}),
            ("stale", {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "LN_OLD")}),
        ],
    )
    def test_with_splitting_off_its_pair_is_a_plain_pointer(
        self, item: str, own: str, expected: set
    ) -> None:
        # The control: the same rows ARE reported once the links are ignored,
        # so the silence above is the supersession, not a blind gate.
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own], **_LINKED_REAL_ESTATE[item])

        found = _link_findings(validate_bundle_values(bundle, config=_LINKS_OFF), "collateral")

        assert found == expected

    def test_with_an_issuer_only_the_own_issue_gate_reads_it(self) -> None:
        # Before P1.450 this was an ERROR naming the property coverage; now the
        # own-issue gate is the item's only pair reader, which could not run.
        fields = {**_LINKED_REAL_ESTATE["no_ltv"], "issuer_counterparty_reference": "CP_B"}
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS["stale"], **fields)

        [error] = [
            e
            for e in validate_bundle_values(bundle, config=_LINKS_ON)
            if e.code in _LINK_CODES and e.message.startswith("[collateral]")
        ]

        assert error.severity == ErrorSeverity.WARNING
        assert "could not run" in error.message
        assert "property" not in error.message

    def test_a_real_estate_synonym_with_an_ltv_is_still_read_by_its_pair(self) -> None:
        # The link expansion takes collateral_type 'real_estate' only (the
        # property coverage's own test); an item spelt 'residential_property'
        # passes through it, so the LTV join reads its property_ltv by its pair.
        fields = {"collateral_type": "residential_property", "property_ltv": 0.5}
        bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS["stale"], **fields)

        found = _link_findings(validate_bundle_values(bundle, config=_LINKS_ON), "collateral")

        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "LN_OLD")}


# =============================================================================
# The configless call raises nothing the configured call does not
# =============================================================================


def _mixed_sample_bundle() -> RawDataBundle:
    """Linked third-party deposit C1 (stale own pair) beside six unlinked orphan items.

    Seven broken pairs on one column: one turns on link splitting (C1, listed in
    ``collateral_links``), six do not — more than ``sample_cap``, so a sample or
    a summary count that mixed the two would differ between the two calls.
    """
    orphans = tuple(
        {
            "collateral_reference": f"C_ORPHAN_{i}",
            "collateral_type": "cash",
            "currency": "GBP",
            "market_value": 1.0,
            "beneficiary_type": "loan",
            "beneficiary_reference": f"LN_GONE_{i}",
            "is_eligible_financial_collateral": True,
        }
        for i in range(6)
    )
    return _linked_collateral_bundle(
        *_LINKED_OWN_POINTERS["stale"],
        extra_collateral=orphans,
        **_STILL_READ["third_party_deposit"][0],
    )


def _fx_bound_bundle() -> RawDataBundle:
    """A guarantee and a collateral link at F1_UNDRAWN of a facility drawn in EUR at its limit."""
    book = _facility_book("other_currency_using_the_limit_at_face_value")
    return make_raw_bundle(
        counterparties=pl.LazyFrame(
            {"counterparty_reference": ["CP1", "CPG"], "entity_type": ["corporate", "sovereign"]}
        ),
        guarantees=_pointer_rows("guarantees", [("exposure", "F1_UNDRAWN")]),
        collateral=_pointer_rows("collateral", [("loan", "L1")]).with_columns(
            pl.lit("C1").alias("collateral_reference")
        ),
        collateral_links=pl.LazyFrame(
            {
                "collateral_reference": ["C1"],
                "beneficiary_type": ["exposure"],
                "beneficiary_reference": ["F1_UNDRAWN"],
            }
        ),
        **book,
    )


_SUBSET_BUNDLES = {"mixed_sample": _mixed_sample_bundle, "fx_bound": _fx_bound_bundle}


@pytest.mark.parametrize("bundle", sorted(_SUBSET_BUNDLES))
@pytest.mark.parametrize("links", [True, False])
@pytest.mark.parametrize("fx", [True, False])
class TestTheConfiglessCallRaisesNothingTheConfiguredCallDoesNot:
    """Every loader (configless) finding is one the pipeline (configured) call raises too.

    The pipeline keeps only the configured call's errors that the loader did not
    already raise, so the file path reports the union of the two. That union is
    the configured call's findings exactly when the loader's are a subset of
    them — identical messages, sample members and summary counts — which is what
    keeping configuration-bound findings in groups of their own buys.
    """

    def test_the_loader_findings_are_a_subset(self, bundle: str, links: bool, fx: bool) -> None:
        # Arrange
        raw = _SUBSET_BUNDLES[bundle]()
        config = dataclasses.replace(_regime_config("CRR", links=links), apply_fx_conversion=fx)

        # Act
        configless = validate_bundle_values(raw)
        configured = validate_bundle_values(raw, config=config)

        # Assert
        assert set(configless) <= set(configured)

    def test_the_configured_call_raises_findings_the_loader_leaves_out(
        self, bundle: str, links: bool, fx: bool
    ) -> None:
        # Adequacy (LESSONS C11): the subset test proves nothing unless each
        # configuration raises a bound finding the loader does not. The mixed
        # sample must also hold more unbound findings on the same column than
        # sample_cap, so a shared sample or summary would show.
        raw = _SUBSET_BUNDLES[bundle]()
        config = dataclasses.replace(_regime_config("CRR", links=links), apply_fx_conversion=fx)
        configless = validate_bundle_values(raw)

        extra = set(validate_bundle_values(raw, config=config)) - set(configless)

        if bundle == "mixed_sample":
            assert len([e for e in configless if e.message.startswith("[collateral]")]) == 6
            assert {e.exposure_reference for e in extra} == {"C1"}
        else:
            # (With FX conversion on, DQ020 — no EUR rate — is configured-only too.)
            assert {e.message.split(" ", 1)[0] for e in extra if "F1_UNDRAWN" in e.message} == {
                "[guarantees]",
                "[collateral_links]",
            }


def _scope_bound_bundle() -> RawDataBundle:
    """Seven guarantees at fully drawn facilities' undrawn rows; G6's turns on the scope.

    F0-F6 (BOOK_A, limit 1,000,000) are each drawn in full by L0-L6. L0-L5 are
    booked with their facility; L6 is booked by BANK_B, so BANK_A's solo run
    drops it and F6 keeps its headroom. Six unbound orphans exceed
    ``sample_cap``, so a sample or summary that mixed G6 in would differ
    between the two calls.
    """
    refs = range(7)
    return make_raw_bundle(
        counterparties=pl.LazyFrame(
            {"counterparty_reference": ["CP1", "CPG"], "entity_type": ["corporate", "sovereign"]}
        ),
        facilities=pl.LazyFrame(
            {
                "facility_reference": [f"F{i}" for i in refs],
                "limit": [1e6] * 7,
                "book_code": ["BOOK_A"] * 7,
                "counterparty_reference": ["CP1"] * 7,
            }
        ),
        loans=pl.LazyFrame(
            {
                "loan_reference": [f"L{i}" for i in refs],
                "drawn_amount": [1e6] * 7,
                "book_code": ["BOOK_A"] * 6 + ["BOOK_B"],
                "counterparty_reference": ["CP1"] * 7,
            }
        ),
        facility_mappings=pl.LazyFrame(
            {
                "parent_facility_reference": [f"F{i}" for i in refs],
                "child_reference": [f"L{i}" for i in refs],
                "child_type": ["loan"] * 7,
            }
        ),
        guarantees=pl.LazyFrame(
            {
                "guarantee_reference": [f"G{i}" for i in refs],
                "guarantor": ["CPG"] * 7,
                "amount_covered": [1.0] * 7,
                "beneficiary_type": ["exposure"] * 7,
                "beneficiary_reference": [f"F{i}_UNDRAWN" for i in refs],
            }
        ),
        **_REGISTRY,
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("scope", sorted(_SCOPES))
class TestAScopeBoundFindingIsSampledApart:
    """The loader cannot apply a reporting scope, so it leaves G6 to the configured call.

    The configured call reports G6 in a sample of its own, so the six findings
    both calls raise are identical (messages, sample members, summary count)
    and the pipeline's de-duplication against the loader's errors is exact.
    """

    def test_the_loader_findings_are_a_subset(self, scope: str, regime: str) -> None:
        # Arrange
        raw = _scope_bound_bundle()

        # Act
        configless = validate_bundle_values(raw)
        configured = validate_bundle_values(raw, config=_scoped_config(regime, scope))

        # Assert
        assert set(configless) <= set(configured)

    def test_only_the_configured_call_decides_the_scope_bound_guarantee(
        self, scope: str, regime: str
    ) -> None:
        # Adequacy: the loader raises the six unbound findings (five named, one
        # summary), and the configured call adds G6 exactly where the run keeps
        # L6 — BANK_A's solo run drops it, so F6_UNDRAWN is minted there.
        raw = _scope_bound_bundle()
        configless = [e for e in validate_bundle_values(raw) if e.code in _LINK_CODES]
        configured = [
            e
            for e in validate_bundle_values(raw, config=_scoped_config(regime, scope))
            if e.code in _LINK_CODES
        ]

        extra = {e.exposure_reference for e in set(configured) - set(configless)}

        assert len(configless) == 6
        assert extra == (set() if scope == "bank_a_solo" else {"G6"})


# =============================================================================
# Facility level — a facility the mappings name is resolvable
# =============================================================================


class TestAFacilityHeldOnlyAsAMappingParent:
    """The facility level joins ``parent_facility_reference``, which the mappings supply."""

    def test_a_mapping_parent_missing_from_facilities_resolves(self) -> None:
        # F_GHOST parents L1 in facility_mappings but has no facilities row; the
        # CRM stage still spreads a facility-level item over L1.
        mappings = pl.LazyFrame(
            {
                "parent_facility_reference": ["F_GHOST"],
                "child_reference": ["L1"],
                "child_type": ["loan"],
            }
        )

        found = _gate("collateral", [("facility", "F_GHOST")], facility_mappings=mappings)

        assert found == set()

    def test_a_facility_named_nowhere_is_still_an_orphan(self) -> None:
        mappings = pl.LazyFrame(
            {
                "parent_facility_reference": ["F_GHOST"],
                "child_reference": ["L1"],
                "child_type": ["loan"],
            }
        )

        found = _gate("guarantees", [("facility", "F_NONE")], facility_mappings=mappings)

        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", "F_NONE")}


# =============================================================================
# Own-funds lines — a settlement-risk or default-fund row takes no CRM
# =============================================================================


#: A DvP failed trade 20 working days late: 100,000 price difference x 50%
#: (CRR Art. 378 Table 1, 16-30 days) = 50,000 own funds, RWEA x 12.5.
_FAILED_TRADE = {
    "failed_trade_id": "FT1",
    "counterparty_reference": CCR_A1_COUNTERPARTY_REF,
    "settlement_type": "dvp",
    "working_days_past_due": 20,
    "instrument_class": "equity",
    "agreed_settlement_price": 1_000_000.0,
    "current_market_value": 900_000.0,
}
_FAILED_TRADE_RWA = 50_000.0 * 12.5

#: A default-fund contribution to a non-qualifying CCP: CCR (CRR) Part
#: Art. 309(1) K = the 100,000 contribution, RWEA x 12.5.
_DEFAULT_FUND = {
    "contribution_id": "DF1",
    "ccp_reference": CCR_A1_COUNTERPARTY_REF,
    "is_qccp_ccp": False,
    "df_i_contribution_amount": 100_000.0,
    "df_cm_total_contributions": 1_000_000.0,
    "k_ccp_published": 1_000_000.0,
}
_DEFAULT_FUND_RWA = 100_000.0 * 12.5

#: Each own-funds line and its pinned RWEA, which no CRM item may move.
_OWN_FUNDS_RWA = {"ft__FT1": _FAILED_TRADE_RWA, "dfc__DF1": _DEFAULT_FUND_RWA}

#: One protection item of each table, worth the whole of loan L1 (1,000,000):
#: cash, a UK-sovereign guarantee (0%), a specific provision.
_PROTECTION = {
    "collateral": {
        "collateral_reference": "C1",
        "collateral_type": "cash",
        "currency": "GBP",
        "market_value": 1_000_000.0,
        "is_eligible_financial_collateral": True,
    },
    "guarantees": {
        "guarantee_reference": "G1",
        "guarantor": "UKGOV",
        "currency": "GBP",
        "amount_covered": 1_000_000.0,
    },
    "provisions": {
        "provision_reference": "P1",
        "provision_type": "scra",
        "currency": "GBP",
        "amount": 1_000_000.0,
    },
}


def _own_funds_bundle(table: str | None = None, target: str | None = None) -> RawDataBundle:
    """CCR-A1 plus loan L1 (CP_001, 1,000,000), failed trade FT1 and contribution DF1.

    ``table`` / ``target``: one ``_PROTECTION`` item pointed ``exposure``-typed
    at ``target`` — ``L1`` (a credit exposure) or a minted own-funds row.
    """
    base = build_raw_data_bundle_with_ccr_a1()
    counterparties = pl.concat(
        [
            base.counterparties,
            pl.LazyFrame(
                {
                    "counterparty_reference": ["UKGOV"],
                    "entity_type": ["sovereign"],
                    "country_code": ["GB"],
                }
            ),
        ],
        how="diagonal_relaxed",
    )
    loan = make_loan(
        loan_reference="L1", counterparty_reference=CCR_A1_COUNTERPARTY_REF, interest=0.0
    )
    ccr = dataclasses.replace(
        base.ccr,
        failed_trades=FailedTradesBundle(
            failed_trades=enforce_schema(
                pl.LazyFrame([_FAILED_TRADE]), FAILED_TRADE_SCHEMA, strict=False
            )
        ),
        default_fund_contributions=enforce_schema(
            pl.LazyFrame([_DEFAULT_FUND]), DF_CONTRIBUTION_SCHEMA, strict=False
        ),
    )
    frames: dict[str, Any] = {
        "counterparties": seal_raw_table(counterparties, "counterparties"),
        "loans": seal_raw_table(pl.LazyFrame([loan]), "loans"),
    }
    if table is not None:
        item = {
            **_PROTECTION[table],
            "beneficiary_type": "exposure",
            "beneficiary_reference": target,
        }
        frames[table] = seal_raw_table(pl.LazyFrame([item]), table)
    return dataclasses.replace(base, ccr=ccr, **frames)


class TestAPointerAtAnOwnFundsLine:
    """``ft__`` / ``dfc__`` rows are own-funds requirements, not credit exposures.

    The CRM stage cuts them out before any collateral, guarantee or provision is
    matched (``engine/crm/own_funds_lines.py::partition_own_funds_lines``), so a
    pointer at one reaches nothing and must be reported, not resolved.
    """

    @pytest.mark.parametrize("table", sorted(_PROTECTION))
    @pytest.mark.parametrize("target", ["ft__FT1", "dfc__DF1"])
    def test_it_is_dq005(self, table: str, target: str) -> None:
        # Arrange
        bundle = _own_funds_bundle(table, target)

        # Act
        found = _link_findings(validate_bundle_values(bundle), table)

        # Assert
        assert found == {(ERROR_ORPHAN_REFERENCE, "beneficiary_reference", target)}

    @pytest.mark.parametrize("table", sorted(_PROTECTION))
    def test_the_same_pointer_at_a_credit_exposure_is_clean(self, table: str) -> None:
        # Adequacy: the item and the bundle are sound; only the target differs.
        found = _link_findings(validate_bundle_values(_own_funds_bundle(table, "L1")), table)

        assert found == set()

    def test_a_collateral_link_at_one_is_crm010(self) -> None:
        links = pl.LazyFrame(
            {
                "collateral_reference": ["C1"],
                "beneficiary_type": ["exposure"],
                "beneficiary_reference": ["ft__FT1"],
            }
        )
        bundle = dataclasses.replace(
            _own_funds_bundle("collateral", "L1"),
            collateral_links=seal_raw_table(links, "collateral_links"),
        )

        crm010 = [
            e
            for e in validate_bundle_values(bundle)
            if e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY
        ]

        assert len(crm010) == 1


def _netting_set_link_bundle(target: str) -> RawDataBundle:
    """``_own_funds_bundle``'s cash item C1, re-pledged by one ``exposure`` link at ``target``."""
    links = pl.LazyFrame(
        {
            "collateral_reference": ["C1"],
            "beneficiary_type": ["exposure"],
            "beneficiary_reference": [target],
        }
    )
    return dataclasses.replace(
        _own_funds_bundle("collateral", "L1"),
        collateral_links=seal_raw_table(links, "collateral_links"),
    )


_NETTING_SET = f"ccr__{CCR_A1_NETTING_SET_ID}"


class TestACollateralLinkAtANettingSet:
    """A link at a ``ccr__`` row is CRM010, unlike a collateral-table pointer there.

    The collateral TABLE's direct level holds the minted netting-set rows,
    because the CRM stage itself reports a pledge whose only beneficiaries are
    CCR rows (CRM025). The link allocator sizes demand on the loan-table pooling
    basis, where a CCR row demands nothing, and raises no CRM025 — so a link
    there is spent on nothing and silently. The link level leaves those rows
    out, as CRM010 did before P5.52.
    """

    def test_it_is_crm010(self) -> None:
        crm010 = [
            e
            for e in validate_bundle_values(_netting_set_link_bundle(_NETTING_SET))
            if e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY
        ]

        assert len(crm010) == 1
        assert _NETTING_SET in crm010[0].message

    def test_the_same_link_at_a_loan_is_clean(self) -> None:
        errors = validate_bundle_values(_netting_set_link_bundle("L1"))

        assert [e for e in errors if e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY] == []


# =============================================================================
# The gate agrees with the engine — collateral and own-funds lines, both regimes
# =============================================================================


def _rwa_of(result: AggregatedResultBundle, reference: str) -> float:
    """RWA of ``reference`` and every leg a guarantee split it into."""
    ledger = result.results.collect()
    rows = ledger.filter(
        (pl.col("exposure_reference") == reference)
        | pl.col("exposure_reference").str.starts_with(f"{reference}__")
    )
    assert rows.height > 0, f"{reference} is not in the results"
    return float(rows["rwa_final"].sum())


def _flagged(result: AggregatedResultBundle, table: str, item: str) -> bool:
    """Whether the production run carries a DQ005 / DQ001 naming ``item`` on ``table``."""
    return any(
        e.code in _LINK_CODES
        and e.message.startswith(f"[{table}]")
        and e.exposure_reference == item
        for e in result.errors
    )


#: (own pair, link splitting on, flagged, LN_B RWA). LN_B is 1,000,000 to an
#: unrated corporate (100%); with the links in force C1 secures it fully.
_LINKED_AGREEMENT = {
    "null_pair_links_on": ("null", True, False, 0.0),
    "stale_pair_links_on": ("stale", True, False, 0.0),
    "null_pair_links_off": ("null", False, True, 1_000_000.0),
    "stale_pair_links_off": ("stale", False, True, 1_000_000.0),
}


def _regime_config(regime: str, *, links: bool = True) -> CalculationConfig:
    if regime == "CRR":
        return CalculationConfig.crr(
            reporting_date=date(2026, 6, 30), enable_collateral_link_splitting=links
        )
    return CalculationConfig.basel_3_1(
        reporting_date=date(2027, 6, 30), enable_collateral_link_splitting=links
    )


@cache
def _linked_run(regime: str, own: str, links: bool) -> AggregatedResultBundle:
    bundle = _linked_collateral_bundle(*_LINKED_OWN_POINTERS[own])
    return PipelineOrchestrator().run_with_data(bundle, _regime_config(regime, links=links))


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("case", sorted(_LINKED_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnLinkedCollateral:
    """A linked item is flagged exactly when its own pair is what the engine reads."""

    def test_rwa_is_the_hand_calculation(self, regime: str, case: str) -> None:
        own, links, _, expected_rwa = _LINKED_AGREEMENT[case]

        assert _rwa_of(_linked_run(regime, own, links), "LN_B") == pytest.approx(expected_rwa)

    def test_flagged_exactly_when_no_relief(self, regime: str, case: str) -> None:
        own, links, flagged, _ = _LINKED_AGREEMENT[case]

        assert _flagged(_linked_run(regime, own, links), "collateral", "C1") is flagged


@cache
def _own_funds_run(regime: str, table: str, target: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(
        _own_funds_bundle(table, target), _regime_config(regime)
    )


#: The item's key, for matching the error that names it.
_ITEM_KEY = {table: item[_KEY[table]] for table, item in _PROTECTION.items()}


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("table", sorted(_PROTECTION))
class TestTheGateAgreesWithTheEngineOnOwnFundsLines:
    """Pointed at L1 the item relieves it and is clean; at ft__ / dfc__ it does neither."""

    def test_at_a_credit_exposure_it_relieves_and_is_clean(self, regime: str, table: str) -> None:
        result = _own_funds_run(regime, table, "L1")

        assert _rwa_of(result, "L1") == pytest.approx(0.0, abs=1e-6)
        assert _flagged(result, table, _ITEM_KEY[table]) is False

    @pytest.mark.parametrize("line", sorted(_OWN_FUNDS_RWA))
    def test_at_an_own_funds_line_it_relieves_nothing_and_is_flagged(
        self, regime: str, table: str, line: str
    ) -> None:
        result = _own_funds_run(regime, table, line)

        assert _rwa_of(result, line) == pytest.approx(_OWN_FUNDS_RWA[line], rel=1e-9)
        assert _flagged(result, table, _ITEM_KEY[table]) is True


#: L1's RWA (1,000,000 drawn to CCR-A1's CQS 2 institution, no interest) with
#: C1 (1,000,000 cash) spent on a link at ``target``: the netting set takes
#: none of it, so L1 keeps the CQS 2 institution weight — CRR Art. 120 Table 3
#: 50%, PS1/26 Art. 120 Table 3 (ECRA) 30%; at L1 the cash covers it all.
_NETTING_SET_LINK_RWA = {
    ("CRR", _NETTING_SET): 500_000.0,
    ("B31", _NETTING_SET): 300_000.0,
    ("CRR", "L1"): 0.0,
    ("B31", "L1"): 0.0,
}


@cache
def _netting_set_link_run(regime: str, target: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(
        _netting_set_link_bundle(target), _regime_config(regime)
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("target", [_NETTING_SET, "L1"])
class TestTheGateAgreesWithTheEngineOnALinkAtANettingSet:
    """A link at a netting set gives L1 nothing and is CRM010; at L1 it relieves it."""

    def test_rwa_is_the_hand_calculation(self, regime: str, target: str) -> None:
        result = _netting_set_link_run(regime, target)

        assert _rwa_of(result, "L1") == pytest.approx(
            _NETTING_SET_LINK_RWA[regime, target], abs=1e-6
        )

    def test_flagged_exactly_when_no_relief(self, regime: str, target: str) -> None:
        result = _netting_set_link_run(regime, target)

        flagged = any(e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY for e in result.errors)

        assert flagged is (target == _NETTING_SET)


# =============================================================================
# The gate agrees with the engine — a pointer at a facility's undrawn row
# =============================================================================


#: (book, flagged, total RWA) for a 5,000,000 item pointed at ``F1_UNDRAWN``: a
#: guarantee from a CQS 1 sovereign (0%), or cash on a ``collateral_links`` row.
#: L1 is 1,000,000 drawn by an unrated corporate (100%) in both regimes; F1 is a
#: committed ``medium_risk`` facility, CCF 50% in both packs.
#: - headroom: limit 2,000,000 leaves 1,000,000 undrawn, 500,000 EAD. The item
#:   covers it, so RWA is L1's 1,000,000 alone; unprotected it would be 1,500,000.
#: - fully_drawn: limit 1,000,000 leaves nothing, so no F1_UNDRAWN row is minted,
#:   the item reaches nothing and L1 keeps its 1,000,000.
#: - mof_parent: L1 sits under sub-facility F1S (limit 1,500,000), so F1 is a
#:   Multiple Option Facility; its rows are F1_UNDRAWN_F1S (500,000 headroom) and
#:   F1_UNDRAWN_RESIDUAL (500,000), 250,000 RWA each, and the item reaches neither.
#: - facility_share: L1 is drawn by CP2, not F1's owner, so the undrawn row fans
#:   out per member (``@<member>``) and the item reaches none of them; the
#:   collapsed 1,000,000 headroom keeps its 500,000.
#: - cycle_member: F1 and F2 (limit 1,000,000) are mapped under each other. The
#:   hierarchy stage makes both roots (DQ022), so F1 is standalone with
#:   1,000,000 headroom and the item covers its 500,000; F2_UNDRAWN keeps its
#:   1,000,000 x 50% = 500,000. Unprotected the book is 2,000,000.
#: - dropped_second_parent: sub-facility FS (limit 1,000,000) is mapped under F0
#:   (limit 2,000,000) and F1. It keeps F0, the lower reference (DQ021), so F1 is
#:   standalone and the item covers its 500,000; F0 is a Multiple Option
#:   Facility whose F0_UNDRAWN_FS and F0_UNDRAWN_RESIDUAL rows (1,000,000 each)
#:   carry 500,000 each. Unprotected the book is 2,500,000.
_UNDRAWN_AGREEMENT = {
    "headroom": (False, 1_000_000.0),
    "fully_drawn": (True, 1_000_000.0),
    "mof_parent": (True, 1_500_000.0),
    "facility_share": (True, 1_500_000.0),
    "cycle_member": (False, 1_500_000.0),
    "dropped_second_parent": (False, 2_000_000.0),
}


def _undrawn_pipeline_bundle(
    book: str, item: str, target: str = "F1_UNDRAWN", amount: float = 5_000_000.0
) -> RawDataBundle:
    """An ``_UNDRAWN_AGREEMENT`` book with ``item`` (guarantees / links) of ``amount`` at ``target``.

    ``facility_share_cqs6`` is the ``facility_share`` book with CP2 rated CQS 6
    (150% in both regimes), so its candidate is the riskiest member's.
    """
    limit = 1_000_000.0 if book == "fully_drawn" else 2_000_000.0
    borrower = "CP2" if book.startswith("facility_share") else "CP001"
    facilities = [make_facility(facility_reference="F1", limit=limit)]
    mappings = [{"parent_facility_reference": "F1", "child_reference": "L1", "child_type": "loan"}]
    if book == "mof_parent":
        facilities.append(make_facility(facility_reference="F1S", limit=1_500_000.0))
        mappings = [
            {"parent_facility_reference": "F1", "child_reference": "F1S", "child_type": "facility"},
            {"parent_facility_reference": "F1S", "child_reference": "L1", "child_type": "loan"},
        ]
    if book == "cycle_member":
        facilities.append(make_facility(facility_reference="F2", limit=1_000_000.0))
        mappings += [
            {"parent_facility_reference": "F1", "child_reference": "F2", "child_type": "facility"},
            {"parent_facility_reference": "F2", "child_reference": "F1", "child_type": "facility"},
        ]
    if book == "dropped_second_parent":
        facilities += [
            make_facility(facility_reference="F0", limit=2_000_000.0),
            make_facility(facility_reference="FS", limit=1_000_000.0),
        ]
        mappings += [
            {"parent_facility_reference": "F0", "child_reference": "FS", "child_type": "facility"},
            {"parent_facility_reference": "F1", "child_reference": "FS", "child_type": "facility"},
        ]
    bundle = make_raw_data_bundle(
        counterparties=[
            make_counterparty(),
            make_counterparty(counterparty_reference="CP2"),
            make_counterparty(
                counterparty_reference="UKGOV",
                entity_type="sovereign",
                annual_revenue=None,
                total_assets=None,
            ),
        ],
        loans=[
            make_loan(
                loan_reference="L1",
                counterparty_reference=borrower,
                drawn_amount=1_000_000.0,
                interest=0.0,
            )
        ],
        facilities=facilities,
        facility_mappings=mappings,
        ratings=[
            make_rating(
                rating_reference="RG",
                counterparty_reference="UKGOV",
                rating_type="external",
                rating_agency="SP",
                rating_value="AA",
                cqs=1,
                pd=None,
            ),
            *(
                [
                    make_rating(
                        rating_reference="R2",
                        counterparty_reference="CP2",
                        rating_type="external",
                        rating_agency="SP",
                        rating_value="CCC",
                        cqs=6,
                        pd=None,
                    )
                ]
                if book == "facility_share_cqs6"
                else []
            ),
        ],
    )
    return _with_pipeline_item(bundle, item, target, amount)


def _with_pipeline_item(
    bundle: RawDataBundle,
    item: str,
    target: str,
    amount: float,
    own_loan: str = "L1",
    *,
    kind: str = "exposure",
) -> RawDataBundle:
    """``bundle`` with ``item`` of ``amount`` at ``target``, typed ``kind``.

    ``guarantees``: a guarantee by UKGOV (CQS 1, 0%). ``links``: a cash item
    whose own pair names loan ``own_loan`` (not read while link splitting is on)
    and a ``collateral_links`` row at ``target``. ``collateral``: a cash item
    whose own pair is ``(kind, target)``, with no link.
    """
    if item == "guarantees":
        guarantee = pl.LazyFrame(
            {
                "guarantee_reference": ["G1"],
                "guarantor": ["UKGOV"],
                "amount_covered": [amount],
                "beneficiary_type": [kind],
                "beneficiary_reference": [target],
                "currency": ["GBP"],
                "maturity_date": [date(2030, 1, 1)],
            }
        )
        return dataclasses.replace(bundle, guarantees=seal_raw_table(guarantee, "guarantees"))
    own = (kind, target) if item == "collateral" else ("loan", own_loan)
    cash = pl.LazyFrame(
        [
            {
                "collateral_reference": "C1",
                "collateral_type": "cash",
                "currency": "GBP",
                "market_value": amount,
                "beneficiary_type": own[0],
                "beneficiary_reference": own[1],
                "is_eligible_financial_collateral": True,
            }
        ]
    )
    if item == "collateral":
        return dataclasses.replace(bundle, collateral=seal_raw_table(cash, "collateral"))
    links = pl.LazyFrame(
        {
            "collateral_reference": ["C1"],
            "beneficiary_type": [kind],
            "beneficiary_reference": [target],
        }
    )
    return dataclasses.replace(
        bundle,
        collateral=seal_raw_table(cash, "collateral"),
        collateral_links=seal_raw_table(links, "collateral_links"),
    )


@cache
def _undrawn_run(regime: str, book: str, item: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(
        _undrawn_pipeline_bundle(book, item), _regime_config(regime)
    )


def _undrawn_item_flagged(result: AggregatedResultBundle, item: str) -> bool:
    """Whether the run carries an ERROR on the item pointed at F1_UNDRAWN."""
    if item == "guarantees":
        return _flagged(result, "guarantees", "G1")
    return any(
        e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY and e.severity == ErrorSeverity.ERROR
        for e in result.errors
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", ["guarantees", "links"])
@pytest.mark.parametrize("book", sorted(_UNDRAWN_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnAFacilityUndrawnRow:
    """An item at F1_UNDRAWN is an ERROR exactly when the engine mints no row for it."""

    def test_rwa_is_the_hand_calculation(self, regime: str, item: str, book: str) -> None:
        _, expected_rwa = _UNDRAWN_AGREEMENT[book]

        ledger = _undrawn_run(regime, book, item).results.collect()

        assert ledger["rwa_final"].sum() == pytest.approx(expected_rwa, abs=1e-6)

    def test_flagged_exactly_when_no_relief(self, regime: str, item: str, book: str) -> None:
        flagged, _ = _UNDRAWN_AGREEMENT[book]

        assert _undrawn_item_flagged(_undrawn_run(regime, book, item), item) is flagged


#: (book, target, amount, flagged, RWA with a guarantee, RWA with a cash link)
#: for an item at one of the rows a Multiple Option Facility or a Facility Share
#: mints in place of ``F1_UNDRAWN`` (review round 5: the gate reported every
#: such pointer as an orphan, an ERROR saying no relief, while the engine applied
#: the item). ``flagged`` is any DQ005 / CRM010 on the item, WARNING included.
#: - mof_*: the ``mof_parent`` book. F1 keeps 1,000,000 of headroom over L1; F1S
#:   (limit 1,500,000) keeps 500,000 and takes it, the residual takes the other
#:   500,000 — 250,000 RWA each at 50% x 100%, 1,500,000 with L1. A 5,000,000
#:   item covers the row it names: 1,250,000. F1_UNDRAWN_F9 names no row.
#: - share_*: the ``facility_share_cqs6`` book. L1 (1,000,000 to CP2, CQS 6,
#:   150%) is 1,500,000; each candidate carries the 1,000,000 headroom at 50%,
#:   500,000 EAD: CP001's at 100% is 500,000, CP2's at 150% is 750,000, and the
#:   aggregator keeps the riskier, CP2's (2,250,000). An item of 100,000 on
#:   CP2's candidate covers 50,000 of its EAD (the item is set against the
#:   commitment before its 50% conversion factor): 450,000 x 150% = 675,000,
#:   still the riskier, so 2,175,000. F1_UNDRAWN@CP9 names no member.
_UNDRAWN_ROW_AGREEMENT = {
    "mof_sub_line": ("mof_parent", "F1_UNDRAWN_F1S", 5e6, False, 1_250_000.0, 1_250_000.0),
    "mof_residual": ("mof_parent", "F1_UNDRAWN_RESIDUAL", 5e6, False, 1_250_000.0, 1_250_000.0),
    "mof_row_of_no_sub_line": ("mof_parent", "F1_UNDRAWN_F9", 5e6, True, 1_500_000.0, 1_500_000.0),
    "share_candidate_still_riskiest": (
        "facility_share_cqs6", "F1_UNDRAWN@CP2", 1e5, False, 2_175_000.0, 2_175_000.0,
    ),
    "share_candidate_of_no_member": (
        "facility_share_cqs6", "F1_UNDRAWN@CP9", 1e5, True, 2_250_000.0, 2_250_000.0,
    ),
}  # fmt: skip


@cache
def _undrawn_row_run(regime: str, case: str, item: str) -> AggregatedResultBundle:
    book, target, amount, *_ = _UNDRAWN_ROW_AGREEMENT[case]
    return PipelineOrchestrator().run_with_data(
        _undrawn_pipeline_bundle(book, item, target, amount), _regime_config(regime)
    )


def _undrawn_item_findings(result: AggregatedResultBundle, item: str) -> set:
    """Every (code, severity) the run raises on the item, WARNING included."""
    if item == "guarantees":
        return {
            (e.code, e.severity)
            for e in result.errors
            if e.code in _LINK_CODES
            and e.message.startswith("[guarantees]")
            and e.exposure_reference == "G1"
        }
    return {
        (e.code, e.severity)
        for e in result.errors
        if e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY
    }


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", ["guarantees", "links"])
@pytest.mark.parametrize("case", sorted(_UNDRAWN_ROW_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnAnMofOrShareRow:
    """An item at an MOF or Facility Share row is reported exactly when the engine mints no row."""

    def test_rwa_is_the_hand_calculation(self, regime: str, item: str, case: str) -> None:
        *_, guarantee_rwa, link_rwa = _UNDRAWN_ROW_AGREEMENT[case]
        expected_rwa = guarantee_rwa if item == "guarantees" else link_rwa

        ledger = _undrawn_row_run(regime, case, item).results.collect()

        assert ledger["rwa_final"].sum() == pytest.approx(expected_rwa, abs=1e-6)

    def test_reported_exactly_when_no_relief(self, regime: str, item: str, case: str) -> None:
        flagged = _UNDRAWN_ROW_AGREEMENT[case][3]

        found = _undrawn_item_findings(_undrawn_row_run(regime, case, item), item)

        assert bool(found) is flagged


#: (book, target, amount, finding, RWA readings) for an item at an undrawn row
#: of a book in which one (child, parent) mapping pair sits on two or three rows
#: (review round 3: the gate kept the first row of each pair, so it netted one
#: of two drawings sharing a reference and let a null-typed copy decide a
#: share). The RWA is the same for a UKGOV (CQS 1, 0%) guarantee and a cash
#: link reading the same rows.
#: - dq019_*: loan X (1,000,000, unrated corporate, 100%) and contingent X
#:   (1,000,000 nominal, full risk, 100% conversion) under F1 (limit
#:   1,500,000), in either order, and once with a null-typed copy of the pair.
#:   The hierarchy stage re-keys them X#loan / X#contingent (DQ019) before any
#:   join, so each pair carries one type and both net: 2,000,000 used, no row,
#:   the item reaches nothing — an ERROR — and the RWA is 1,000,000 + 1,000,000.
#: - share_with_a_null_typed_copy_first: the ``facility_share_cqs6`` book with
#:   its (F1, L1) mapping listed first with a null type, and
#:   loan_and_sub_line_residual: umbrella P (limit 3,000,000) over sub-line X
#:   (limit 1,000,000), with loan X (2,900,000) mapped under P too, the
#:   facility row first. Each pair carries two types, and which row the engine
#:   reads is not fixed by the input: measured, the guarantee book reads the
#:   typed row and the link book the other, on the same mappings, in both
#:   regimes. So the finding is a WARNING, and the RWA is one of two readings:
#:   share — typed row read, the 100,000 item on CP2's candidate gives
#:   2,175,000 as in the clean book; null copy read, F1 is no share and nets
#:   nothing, F1_UNDRAWN is 2,000,000 x 50% = 1,000,000 at 100% beside L1's
#:   1,500,000, the item reaches nothing: 2,500,000. Residual — loan row read,
#:   it uses 2,900,000 of P and sub-line X takes the 100,000 left (50,000 EAD
#:   at 50% x 100%), no residual: 2,950,000; facility row read, X takes
#:   500,000 EAD, the residual 1,000,000 EAD and the 5,000,000 item covers it:
#:   2,900,000 + 500,000 = 3,400,000.
_REPEATED_KEY_AGREEMENT: dict[str, tuple[str, str, float, str | None, tuple[float, ...]]] = {
    "dq019_loan_first": ("dq019_loan_first", "F1_UNDRAWN", 1e6, "error", (2_000_000.0,)),
    "dq019_contingent_first": ("dq019_contingent_first", "F1_UNDRAWN", 1e6, "error", (2_000_000.0,)),
    "dq019_with_a_null_typed_copy": (
        "dq019_with_a_null_typed_copy", "F1_UNDRAWN", 1e6, "error", (2_000_000.0,),
    ),
    "share_with_a_null_typed_copy_first": (
        "null_typed_copy_first", "F1_UNDRAWN@CP2", 1e5, "warning", (2_175_000.0, 2_500_000.0),
    ),
    "loan_and_sub_line_residual": (
        "loan_and_sub_line", "P_UNDRAWN_RESIDUAL", 5e6, "warning", (2_950_000.0, 3_400_000.0),
    ),
}  # fmt: skip


def _repeated_key_pipeline_bundle(case: str, item: str) -> RawDataBundle:
    """The ``_REPEATED_KEY_AGREEMENT`` book of ``case``, with ``item`` at its target."""
    book, target, amount, *_ = _REPEATED_KEY_AGREEMENT[case]
    if book == "null_typed_copy_first":
        bundle = _undrawn_pipeline_bundle("facility_share_cqs6", item, target, amount)
        mappings = bundle.facility_mappings.collect()
        null_copy = mappings.with_columns(pl.lit(None, dtype=pl.String).alias("child_type"))
        return dataclasses.replace(
            bundle,
            facility_mappings=seal_raw_table(
                pl.concat([null_copy, mappings]).lazy(), "facility_mappings"
            ),
        )
    counterparties = [
        make_counterparty(),
        make_counterparty(
            counterparty_reference="UKGOV",
            entity_type="sovereign",
            annual_revenue=None,
            total_assets=None,
        ),
    ]
    sovereign_rating = make_rating(
        rating_reference="RG",
        counterparty_reference="UKGOV",
        rating_type="external",
        rating_agency="SP",
        rating_value="AA",
        cqs=1,
        pd=None,
    )
    if book == "loan_and_sub_line":
        bundle = make_raw_data_bundle(
            counterparties=counterparties,
            loans=[make_loan(loan_reference="X", drawn_amount=2_900_000.0, interest=0.0)],
            facilities=[
                make_facility(facility_reference="P", limit=3_000_000.0),
                make_facility(facility_reference="X", limit=1_000_000.0),
            ],
            facility_mappings=[
                {"parent_facility_reference": "P", "child_reference": "X", "child_type": kind}
                for kind in ("facility", "loan")
            ],
            ratings=[sovereign_rating],
        )
        return _with_pipeline_item(bundle, item, target, amount, own_loan="X")
    kinds = {
        "dq019_loan_first": ["loan", "contingent"],
        "dq019_contingent_first": ["contingent", "loan"],
        "dq019_with_a_null_typed_copy": [None, "loan", "contingent"],
    }[book]
    bundle = make_raw_data_bundle(
        counterparties=counterparties,
        loans=[make_loan(loan_reference="X", drawn_amount=1_000_000.0, interest=0.0)],
        contingents=[
            make_contingent(
                contingent_reference="X", nominal_amount=1_000_000.0, risk_type="full_risk"
            )
        ],
        facilities=[make_facility(facility_reference="F1", limit=1_500_000.0)],
        facility_mappings=[
            {"parent_facility_reference": "F1", "child_reference": "X", "child_type": kind}
            for kind in kinds
        ],
        ratings=[sovereign_rating],
    )
    return _with_pipeline_item(bundle, item, target, amount, own_loan="X")


@cache
def _repeated_key_run(regime: str, case: str, item: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(
        _repeated_key_pipeline_bundle(case, item), _regime_config(regime)
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", ["guarantees", "links"])
@pytest.mark.parametrize("case", sorted(_REPEATED_KEY_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnARepeatedMappingKey:
    """One mapping pair on several rows: an ERROR exactly when no reading mints the row.

    Settled pairs (one type each, after the DQ019 re-key) give one reading and
    an ERROR exactly when it mints nothing. Unsettled pairs give the engine a
    choice the input does not fix, so the finding is a WARNING and the RWA is
    one of the readings the table names.
    """

    def test_rwa_is_a_hand_calculated_reading(self, regime: str, item: str, case: str) -> None:
        readings = _REPEATED_KEY_AGREEMENT[case][4]

        rwa = _repeated_key_run(regime, case, item).results.collect()["rwa_final"].sum()

        assert any(rwa == pytest.approx(reading, abs=1e-6) for reading in readings), rwa

    def test_the_finding_is_the_expected_severity(self, regime: str, item: str, case: str) -> None:
        # Arrange
        _, target, _, finding, _ = _REPEATED_KEY_AGREEMENT[case]
        code = (
            ERROR_ORPHAN_REFERENCE
            if item == "guarantees"
            else ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY
        )
        result = _repeated_key_run(regime, case, item)

        # Act
        found = _undrawn_item_findings(result, item)

        # Assert
        assert found == ({(code, _SEVERITY[finding])} if finding else set())


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", ["guarantees", "links"])
@pytest.mark.parametrize(
    "case", sorted(case for case, row in _REPEATED_KEY_AGREEMENT.items() if row[3] == "error")
)
def test_an_error_on_a_repeated_mapping_key_names_a_row_never_minted(
    regime: str, item: str, case: str
) -> None:
    """The ERROR's claim — no row, so the item reaches nothing — holds on the ledger."""
    target = _REPEATED_KEY_AGREEMENT[case][1]

    minted = (
        _repeated_key_run(regime, case, item)
        .results.filter(pl.col("exposure_reference").str.starts_with(target))
        .collect()
    )

    assert minted.height == 0


# =============================================================================
# The gate agrees with the engine — a typed pointer at a DQ019 reference
# =============================================================================


#: UKGOV's CQS 1 rating (0% in both regimes): every item below is UKGOV's
#: guarantee or cash, so a covered exposure carries no RWA.
_SOVEREIGN_RATING = make_rating(
    rating_reference="RG",
    counterparty_reference="UKGOV",
    rating_type="external",
    rating_agency="SP",
    rating_value="AA",
    cqs=1,
    pd=None,
)


def _item_link_findings(result: AggregatedResultBundle, item: str) -> set:
    """(code, field, severity) of every referential finding on the run's item, WARNING included.

    ``guarantees``: DQ005 / DQ001 naming G1; ``collateral``: naming C1;
    ``links``: CRM010. DQ006 (the categorical gate) is not counted.
    """
    if item == "links":
        return {
            (e.code, e.field_name, e.severity)
            for e in result.errors
            if e.code == ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY
        }
    key = "G1" if item == "guarantees" else "C1"
    return {
        (e.code, e.field_name, e.severity)
        for e in result.errors
        if e.code in _LINK_CODES
        and e.message.startswith(f"[{item}]")
        and e.exposure_reference == key
    }


def _orphan_on_reference(item: str) -> set:
    """The one ERROR an item at a reference that names no row raises."""
    code = ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY if item == "links" else ERROR_ORPHAN_REFERENCE
    return {(code, "beneficiary_reference", ErrorSeverity.ERROR)}


#: (row named F1_UNDRAWN, item type, flagged, total RWA) — review round 4, F1.
#: L1 (1,000,000 drawn, unrated corporate, 100%) is under F1 (limit 2,000,000,
#: committed ``medium_risk``, 50% in both packs), so F1_UNDRAWN is minted with
#: 1,000,000 of headroom: 500,000 EAD, 500,000 RWA. A second input row is NAMED
#: F1_UNDRAWN and mapped nowhere — a contingent (1,000,000 nominal, full risk,
#: 100%) or a loan (1,000,000 drawn) — 1,000,000 RWA, and DQ019 reports the name
#: as claimed by two namespaces. The hierarchy stage re-keys that row to
#: ``F1_UNDRAWN#<its type>`` and every ``loan`` / ``contingent``-typed pointer at
#: the name to ``F1_UNDRAWN#<the pointer's type>``; the minted undrawn row keeps
#: the bare name. A 5,000,000 item (UKGOV CQS 1 guarantee, 0%; or a cash link)
#: at F1_UNDRAWN therefore:
#: - typed as the input row: covers it — 1,000,000 + 0 + 500,000 = 1,500,000;
#: - typed as the other table: reaches nothing — 2,500,000, an ERROR (the gate
#:   used to pass it, reading the minted row as answering any type);
#: - typed ``exposure``: stays on F1_UNDRAWN and covers the minted row —
#:   1,000,000 + 1,000,000 + 0 = 2,000,000.
_COLLIDING_NAME_AGREEMENT = {
    "contingent_named_typed_contingent": ("contingent", "contingent", False, 1_500_000.0),
    "contingent_named_typed_loan": ("contingent", "loan", True, 2_500_000.0),
    "contingent_named_typed_exposure": ("contingent", "exposure", False, 2_000_000.0),
    "loan_named_typed_loan": ("loan", "loan", False, 1_500_000.0),
    "loan_named_typed_contingent": ("loan", "contingent", True, 2_500_000.0),
    "loan_named_typed_exposure": ("loan", "exposure", False, 2_000_000.0),
}


def _colliding_name_bundle(case: str, item: str) -> RawDataBundle:
    """The ``_COLLIDING_NAME_AGREEMENT`` book of ``case`` with ``item`` at F1_UNDRAWN."""
    named, kind, *_ = _COLLIDING_NAME_AGREEMENT[case]
    loans = [make_loan(loan_reference="L1", drawn_amount=1_000_000.0, interest=0.0)]
    contingents = []
    if named == "loan":
        loans.append(make_loan(loan_reference="F1_UNDRAWN", drawn_amount=1_000_000.0, interest=0.0))
    else:
        contingents.append(
            make_contingent(
                contingent_reference="F1_UNDRAWN", nominal_amount=1_000_000.0, risk_type="full_risk"
            )
        )
    bundle = make_raw_data_bundle(
        counterparties=[
            make_counterparty(),
            make_counterparty(
                counterparty_reference="UKGOV",
                entity_type="sovereign",
                annual_revenue=None,
                total_assets=None,
            ),
        ],
        loans=loans,
        contingents=contingents or None,
        facilities=[make_facility(facility_reference="F1", limit=2_000_000.0)],
        facility_mappings=[
            {"parent_facility_reference": "F1", "child_reference": "L1", "child_type": "loan"}
        ],
        ratings=[_SOVEREIGN_RATING],
    )
    return _with_pipeline_item(bundle, item, "F1_UNDRAWN", 5_000_000.0, kind=kind)


@cache
def _colliding_name_run(regime: str, case: str, item: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(
        _colliding_name_bundle(case, item), _regime_config(regime)
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", ["guarantees", "links"])
@pytest.mark.parametrize("case", sorted(_COLLIDING_NAME_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnATypedPointerAtACollidingName:
    """A typed pointer at a DQ019 name reaches only the input row of its type.

    It never reaches the minted row of that name; only an ``exposure``-typed
    pointer, which the re-key leaves alone, does.
    """

    def test_rwa_is_the_hand_calculation(self, regime: str, item: str, case: str) -> None:
        expected_rwa = _COLLIDING_NAME_AGREEMENT[case][3]

        ledger = _colliding_name_run(regime, case, item).results.collect()

        assert ledger["rwa_final"].sum() == pytest.approx(expected_rwa, abs=1e-6)

    def test_reported_exactly_when_no_relief(self, regime: str, item: str, case: str) -> None:
        flagged = _COLLIDING_NAME_AGREEMENT[case][2]

        found = _item_link_findings(_colliding_name_run(regime, case, item), item)

        assert found == (_orphan_on_reference(item) if flagged else set())


@pytest.mark.parametrize("item", ["guarantees", "links"])
def test_the_orphan_at_a_colliding_name_names_the_key_it_was_rekeyed_to(item: str) -> None:
    """The finding says why a name two tables hold reaches nothing: the re-key."""
    bundle = _colliding_name_bundle("contingent_named_typed_loan", item)

    errors = validate_bundle_values(bundle, config=_regime_config("CRR"))

    messages = [
        e.message
        for e in errors
        if e.code in {ERROR_ORPHAN_REFERENCE, ERROR_COLLATERAL_LINK_UNKNOWN_BENEFICIARY}
    ]
    assert len(messages) == 1
    assert "F1_UNDRAWN#loan" in messages[0]
    assert "DQ019" in messages[0]


#: The DQ019 re-key reads ``beneficiary_type`` STRIPPED
#: (``engine/hierarchy/namespace.py::_qualify_pointers``); the CRM stage reads it
#: lower-cased only. Review round 4, F2: loan X (1,000,000 drawn, 100%) and
#: contingent X (1,000,000 nominal, full risk, 100%) collide (DQ019); a 5,000,000
#: item typed ``' loan'`` at X is re-keyed to X#loan before any CRM step, so:
#: - collateral (its own pair) and a collateral link read ``' loan'`` as an
#:   unrecognised type, which they treat as a direct pointer: at X#loan, the loan.
#:   RWA 0 + 1,000,000 = 1,000,000, and no referential finding (DQ006 names the
#:   spelling). The gate used to decide the re-key from the unstripped reading
#:   and reported an ERROR saying the item reached nothing.
#: - a guarantee drops an unrecognised type: 2,000,000, DQ005 on the type.
_STRIPPED_TYPE_AGREEMENT = {
    "collateral": (set(), 1_000_000.0),
    "links": (set(), 1_000_000.0),
    "guarantees": (
        {(ERROR_ORPHAN_REFERENCE, "beneficiary_type", ErrorSeverity.ERROR)},
        2_000_000.0,
    ),
}


def _stripped_type_bundle(item: str) -> RawDataBundle:
    """The ``_STRIPPED_TYPE_AGREEMENT`` book with ``item`` typed ``' loan'`` at X."""
    bundle = make_raw_data_bundle(
        counterparties=[
            make_counterparty(),
            make_counterparty(
                counterparty_reference="UKGOV",
                entity_type="sovereign",
                annual_revenue=None,
                total_assets=None,
            ),
        ],
        loans=[make_loan(loan_reference="X", drawn_amount=1_000_000.0, interest=0.0)],
        contingents=[
            make_contingent(
                contingent_reference="X", nominal_amount=1_000_000.0, risk_type="full_risk"
            )
        ],
        ratings=[_SOVEREIGN_RATING],
    )
    return _with_pipeline_item(bundle, item, "X", 5_000_000.0, own_loan="X", kind=" loan")


@cache
def _stripped_type_run(regime: str, item: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(_stripped_type_bundle(item), _regime_config(regime))


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", sorted(_STRIPPED_TYPE_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnAStrippedType:
    """The DQ019 re-key and the CRM stage each read the type their own way."""

    def test_rwa_is_the_hand_calculation(self, regime: str, item: str) -> None:
        expected_rwa = _STRIPPED_TYPE_AGREEMENT[item][1]

        ledger = _stripped_type_run(regime, item).results.collect()

        assert ledger["rwa_final"].sum() == pytest.approx(expected_rwa, abs=1e-6)

    def test_the_findings_are_the_engine_reading(self, regime: str, item: str) -> None:
        expected = _STRIPPED_TYPE_AGREEMENT[item][0]

        found = _item_link_findings(_stripped_type_run(regime, item), item)

        assert found == expected


#: A mapping pair that carries a second type only on a row the hierarchy stage
#: never reads (review round 4, F3). ``graph.py::resolve_exposure_mappings``
#: returns the mappings with every facility-typed row replaced by the repaired
#: forest and every loan / contingent row kept under one root (RC-01), and only
#: then does ``filter_mappings_by_child_type`` de-duplicate the pairs. A type on
#: a row it drops does not make the pair unsettled; the gate used to count it
#: and reported a WARNING where the engine's reading is fixed. Each item is
#: 5,000,000 at the named undrawn row (UKGOV guarantee, 0%, or a cash link).
#: (book, drawn amount, target, flagged, total RWA):
#: - forest_*: sub-facility X (limit 1,000,000) is mapped under P and Q (limit
#:   2,000,000 each) and keeps P, the lower reference (DQ021); loan X (unrated
#:   corporate, 100%) is mapped under Q. As supplied, (Q, X) carries a facility
#:   row and a loan row; resolved, the loan row alone. P is a Multiple Option
#:   Facility with nothing drawn: P_UNDRAWN_X takes 1,000,000 and the residual
#:   the other 1,000,000, 500,000 RWA each at 50% x 100%.
#:   - drawn 2,000,000 uses all of Q: no Q_UNDRAWN, the item reaches nothing:
#:     2,000,000 + 1,000,000 = 3,000,000, an ERROR;
#:   - drawn 500,000 leaves Q 1,500,000 (750,000 EAD), which the item covers:
#:     500,000 + 1,000,000 = 1,500,000, no finding.
#: - rc01_*: contingent K (full risk, 100%) is mapped under B as a contingent,
#:   and listed as a LOAN under A and B (there is no loan K). A loan mapped under
#:   two roots keeps the root of its lowest-referenced parent, A, so the (B, K)
#:   loan row is dropped and (B, K) is read as a contingent row alone. A and B
#:   have limit 2,000,000 and nothing draws on A: A_UNDRAWN is 1,000,000 RWA.
#:   - nominal 2,000,000 uses all of B: no B_UNDRAWN: 3,000,000, an ERROR;
#:   - nominal 500,000 leaves B 1,500,000, covered: 1,500,000, no finding.
#: - rc01_sub_*: the same, except that the loan-typed K row sits under A2, a
#:   sub-facility (limit 1,000,000) of root Z (limit 2,000,000), not under a root
#:   (review round 6, F2). The engine keeps the root of the lowest-referenced
#:   PARENT, A2 < B, so Z, and drops the (B, K) loan row as before; the lowest
#:   ROOT would be B, keeping it and leaving (B, K) carrying two types. Nothing
#:   draws on Z: Z_UNDRAWN_A2 and Z_UNDRAWN_RESIDUAL take 1,000,000 each, 500,000
#:   RWA each. In rc01 the parents are themselves the roots, so the two orders
#:   agree there and only this book tells them apart.
_DROPPED_ROW_AGREEMENT = {
    "forest_fully_drawn": ("forest", 2_000_000.0, "Q_UNDRAWN", True, 3_000_000.0),
    "forest_headroom": ("forest", 500_000.0, "Q_UNDRAWN", False, 1_500_000.0),
    "rc01_fully_used": ("rc01", 2_000_000.0, "B_UNDRAWN", True, 3_000_000.0),
    "rc01_headroom": ("rc01", 500_000.0, "B_UNDRAWN", False, 1_500_000.0),
    "rc01_sub_fully_used": ("rc01_sub", 2_000_000.0, "B_UNDRAWN", True, 3_000_000.0),
    "rc01_sub_headroom": ("rc01_sub", 500_000.0, "B_UNDRAWN", False, 1_500_000.0),
}


def _dropped_row_bundle(case: str, item: str) -> RawDataBundle:
    """The ``_DROPPED_ROW_AGREEMENT`` book of ``case`` with ``item`` at its target."""
    book, amount, target, *_ = _DROPPED_ROW_AGREEMENT[case]
    counterparties = [
        make_counterparty(),
        make_counterparty(
            counterparty_reference="UKGOV",
            entity_type="sovereign",
            annual_revenue=None,
            total_assets=None,
        ),
    ]
    if book == "forest":
        bundle = make_raw_data_bundle(
            counterparties=counterparties,
            loans=[make_loan(loan_reference="X", drawn_amount=amount, interest=0.0)],
            facilities=[
                make_facility(facility_reference="P", limit=2_000_000.0),
                make_facility(facility_reference="Q", limit=2_000_000.0),
                make_facility(facility_reference="X", limit=1_000_000.0),
            ],
            facility_mappings=[
                {
                    "parent_facility_reference": "P",
                    "child_reference": "X",
                    "child_type": "facility",
                },
                {
                    "parent_facility_reference": "Q",
                    "child_reference": "X",
                    "child_type": "facility",
                },
                {"parent_facility_reference": "Q", "child_reference": "X", "child_type": "loan"},
            ],
            ratings=[_SOVEREIGN_RATING],
        )
        return _with_pipeline_item(bundle, item, target, 5_000_000.0, own_loan="X")
    if book == "rc01":
        other_facilities = [make_facility(facility_reference="A", limit=2_000_000.0)]
        other_mappings = [
            {"parent_facility_reference": "A", "child_reference": "K", "child_type": "loan"}
        ]
    else:
        other_facilities = [
            make_facility(facility_reference="Z", limit=2_000_000.0),
            make_facility(facility_reference="A2", limit=1_000_000.0),
        ]
        other_mappings = [
            {"parent_facility_reference": "Z", "child_reference": "A2", "child_type": "facility"},
            {"parent_facility_reference": "A2", "child_reference": "K", "child_type": "loan"},
        ]
    bundle = make_raw_data_bundle(
        counterparties=counterparties,
        loans=[make_loan(loan_reference="L0", drawn_amount=0.0, interest=0.0)],
        contingents=[
            make_contingent(contingent_reference="K", nominal_amount=amount, risk_type="full_risk")
        ],
        facilities=[*other_facilities, make_facility(facility_reference="B", limit=2_000_000.0)],
        facility_mappings=[
            *other_mappings,
            {"parent_facility_reference": "B", "child_reference": "K", "child_type": "loan"},
            {"parent_facility_reference": "B", "child_reference": "K", "child_type": "contingent"},
        ],
        ratings=[_SOVEREIGN_RATING],
    )
    return _with_pipeline_item(bundle, item, target, 5_000_000.0, own_loan="L0")


@cache
def _dropped_row_run(regime: str, case: str, item: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(
        _dropped_row_bundle(case, item), _regime_config(regime)
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", ["guarantees", "links"])
@pytest.mark.parametrize("case", sorted(_DROPPED_ROW_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnAMappingRowTheHierarchyDrops:
    """A type on a row the hierarchy stage drops leaves the pair settled: ERROR or nothing."""

    def test_rwa_is_the_hand_calculation(self, regime: str, item: str, case: str) -> None:
        expected_rwa = _DROPPED_ROW_AGREEMENT[case][4]

        ledger = _dropped_row_run(regime, case, item).results.collect()

        assert ledger["rwa_final"].sum() == pytest.approx(expected_rwa, abs=1e-6)

    def test_reported_exactly_when_no_relief(self, regime: str, item: str, case: str) -> None:
        flagged = _DROPPED_ROW_AGREEMENT[case][3]

        found = _item_link_findings(_dropped_row_run(regime, case, item), item)

        assert found == (_orphan_on_reference(item) if flagged else set())


#: The scoped book: F1 (BOOK_A, limit 1,000,000) fully drawn by LB, which
#: BANK_B books; LA (BOOK_A, 100,000 to an unrated corporate, 100%) on its own.
#: An item of 5,000,000 points at F1_UNDRAWN. BANK_A's solo run drops LB before
#: the hierarchy stage nets F1, so F1_UNDRAWN is minted with 1,000,000 of
#: headroom, 500,000 EAD at 50% x 100%, and the item covers it: 100,000 (600,000
#: unprotected). Unscoped, LB uses the whole limit: no row is minted, the item
#: reaches nothing, and LA + LB are 1,100,000. (flagged, RWA) per run.
_SCOPED_AGREEMENT = {
    "bank_a_solo": (False, 100_000.0),
    "unscoped": (True, 1_100_000.0),
}


def _scoped_pipeline_bundle(item: str) -> RawDataBundle:
    """The ``_SCOPED_AGREEMENT`` book, with ``item`` (guarantees / links) at F1_UNDRAWN."""
    bundle = _undrawn_pipeline_bundle("fully_drawn", item)
    bundle = dataclasses.replace(
        bundle,
        facilities=seal_raw_table(
            bundle.facilities.with_columns(pl.lit("BOOK_A").alias("book_code")), "facilities"
        ),
        loans=seal_raw_table(
            pl.concat(
                [
                    bundle.loans.with_columns(
                        pl.lit("LB").alias("loan_reference"), pl.lit("BOOK_B").alias("book_code")
                    ),
                    bundle.loans.with_columns(
                        pl.lit("LA").alias("loan_reference"),
                        pl.lit("BOOK_A").alias("book_code"),
                        pl.lit(100_000.0).alias("drawn_amount"),
                    ),
                ]
            ),
            "loans",
        ),
        facility_mappings=seal_raw_table(
            pl.LazyFrame(
                {
                    "parent_facility_reference": ["F1"],
                    "child_reference": ["LB"],
                    "child_type": ["loan"],
                }
            ),
            "facility_mappings",
        ),
        reporting_entities=seal_raw_table(_REGISTRY["reporting_entities"], "reporting_entities"),
        book_entity_mappings=seal_raw_table(
            _REGISTRY["book_entity_mappings"], "book_entity_mappings"
        ),
    )
    if item == "links":
        bundle = dataclasses.replace(
            bundle,
            collateral=seal_raw_table(
                bundle.collateral.with_columns(pl.lit("LA").alias("beneficiary_reference")),
                "collateral",
            ),
        )
    return bundle


@cache
def _scoped_run(regime: str, scope: str, item: str) -> AggregatedResultBundle:
    return PipelineOrchestrator().run_with_data(
        _scoped_pipeline_bundle(item), _scoped_config(regime, scope)
    )


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("item", ["guarantees", "links"])
@pytest.mark.parametrize("scope", sorted(_SCOPED_AGREEMENT))
class TestTheGateAgreesWithTheEngineOnAScopedRun:
    """The scoped run mints F1_UNDRAWN, applies the item and raises nothing on it."""

    def test_rwa_is_the_hand_calculation(self, regime: str, item: str, scope: str) -> None:
        _, expected_rwa = _SCOPED_AGREEMENT[scope]

        ledger = _scoped_run(regime, scope, item).results.collect()

        assert ledger["rwa_final"].sum() == pytest.approx(expected_rwa, abs=1e-6)

    def test_reported_exactly_when_no_relief(self, regime: str, item: str, scope: str) -> None:
        flagged, _ = _SCOPED_AGREEMENT[scope]

        found = _undrawn_item_findings(_scoped_run(regime, scope, item), item)

        assert bool(found) is flagged


# =============================================================================
# The gate agrees with the engine — linked items whose own pair is still read
# =============================================================================


def _linked_property_bundle(kind: str | None, reference: str | None) -> RawDataBundle:
    """Residential property P1 (1,000,000, qualifying) linked to mortgage L1, own pair as given.

    L1 is 500,000 drawn (no interest) to an individual managed as retail, so
    with P1 seen as its security the LTV is 50%.
    """
    bundle = make_raw_data_bundle(
        counterparties=[
            make_counterparty(
                counterparty_reference="CP_I",
                entity_type="individual",
                annual_revenue=None,
                total_assets=None,
                is_managed_as_retail=True,
            )
        ],
        facilities=[
            make_facility(facility_reference="FAC_I", counterparty_reference="CP_I", limit=0.0)
        ],
        loans=[
            make_loan(
                loan_reference="L1",
                counterparty_reference="CP_I",
                drawn_amount=500_000.0,
                interest=0.0,
                product_type="MORTGAGE",
            )
        ],
    )
    item = {
        "collateral_reference": "P1",
        "collateral_type": "real_estate",
        "currency": "GBP",
        "market_value": 1_000_000.0,
        "property_type": "residential",
        "is_qualifying_re": True,
        "is_income_producing": False,  # This control isolates beneficiary linkage.
        "is_eligible_irb_collateral": True,
        "beneficiary_type": kind,
        "beneficiary_reference": reference,
    }
    collateral = pl.LazyFrame(
        [item],
        schema_overrides={"beneficiary_type": pl.String, "beneficiary_reference": pl.String},
    )
    links = pl.LazyFrame(
        {
            "collateral_reference": ["P1"],
            "beneficiary_type": ["loan"],
            "beneficiary_reference": ["L1"],
        }
    )
    return dataclasses.replace(
        bundle,
        collateral=seal_raw_table(collateral, "collateral"),
        collateral_links=seal_raw_table(links, "collateral_links"),
    )


#: (own pair, link splitting on, L1 RWA per regime, flagged). Where the hierarchy
#: stage sees P1 as L1's security: CRR Art. 125 35% -> 175,000; PS1/26 general
#: residential, 500,000 within 55% of the 1,000,000 value, 20% -> 100,000. With
#: link splitting on it sees P1 through its link whatever the own pair says
#: (P1.450, ``engine/hierarchy/re_links.py::expand_real_estate_links`` drops the
#: own pair of a linked real-estate item), so a null or stale pair loses nothing
#: and the gate must not raise an ERROR claiming it does (review round 6, F1).
#: With splitting off the links are ignored: a null or stale pair reaches no
#: exposure, L1 is plain retail at 75% -> 375,000 in both regimes, and the pair
#: is an ordinary DQ001 / DQ005 ERROR.
_PROPERTY_AGREEMENT = {
    "own_pair_at_L1": (("loan", "L1"), True, {"CRR": 175_000.0, "B31": 100_000.0}, False),
    "own_pair_null": ((None, None), True, {"CRR": 175_000.0, "B31": 100_000.0}, False),
    "own_pair_stale": (("loan", "L_GONE"), True, {"CRR": 175_000.0, "B31": 100_000.0}, False),
    "own_pair_null_splitting_off": (
        (None, None), False, {"CRR": 375_000.0, "B31": 375_000.0}, True
    ),
    "own_pair_stale_splitting_off": (
        ("loan", "L_GONE"), False, {"CRR": 375_000.0, "B31": 375_000.0}, True
    ),
}  # fmt: skip


@cache
def _property_run(regime: str, case: str) -> AggregatedResultBundle:
    own, links, _, _ = _PROPERTY_AGREEMENT[case]
    return PipelineOrchestrator().run_with_data(
        _linked_property_bundle(*own), _regime_config(regime, links=links)
    )


#: An own-issued corporate bond (CQS 1, 10 years, so no maturity mismatch
#: against LN_B) of 1,000,000, issued by LN_B's own obligor CP_B.
_OWN_ISSUED_BOND = {
    "collateral_type": "bond",
    "issuer_type": "corporate",
    "issuer_cqs": 1,
    "residual_maturity_years": 10.0,
    "issuer_counterparty_reference": "CP_B",
}


def _own_issue_escape_rwa(regime: str) -> float:
    """LN_B's RWA when the own-issued bond is NOT excluded: E* = E x Hc at 100%.

    C1 = E = 1,000,000 all allocated to LN_B, so E* = E - C(1 - Hc) = E x Hc,
    with Hc the Art. 224 corporate CQS 1 >5y 10-day haircut rescaled to the
    20-day secured-lending liquidation period, H_10 x sqrt(20 / 10)
    (Art. 224(2)).
    """
    haircut_10day = lookup_collateral_haircut(
        "corp_bond", cqs=1, residual_maturity_years=10.0, is_basel_3_1=regime == "B31"
    )
    assert haircut_10day is not None
    return 1_000_000.0 * float(haircut_10day) * math.sqrt(20 / 10)


#: (own pair, links supplied, issuer, own-issue gate excludes C1, finding on C1).
#: - Own pair at LN_B, no links, issued by LN_B's obligor CP_B: the gate drops C1
#:   (CRM015) and LN_B keeps 1,000,000. Nothing to report.
#: - Own pair null, links in force, issued by CP_B: the gate has no obligor, so
#:   C1 survives and its link gives LN_B relief Art. 207(2) forbids.
#: - Own pair null, links in force, issued by CP_X, a third party related to no
#:   obligor: the gate has no obligor either, but would not have excluded C1, so
#:   LN_B's relief is correct.
#: The input gate cannot tell the last two apart (the issuer's group is resolved
#: in the hierarchy stage), so both get the same WARNING that the gate could
#: not run, and neither gets an ERROR. (Own pair at LN_B WITH links crashes the
#: CRM stage, HEAD and fix alike — an engine defect outside this gate.)
_OWN_ISSUE_AGREEMENT = {
    "own_pair_at_LN_B_no_links": (("loan", "LN_B"), False, "CP_B", True, None),
    "own_pair_null_issued_by_obligor": ((None, None), True, "CP_B", False, ErrorSeverity.WARNING),
    "own_pair_null_issued_by_third_party": (
        (None, None), True, "CP_X", False, ErrorSeverity.WARNING
    ),
}  # fmt: skip


@cache
def _own_issue_run(regime: str, case: str) -> AggregatedResultBundle:
    own, links, issuer, _, _ = _OWN_ISSUE_AGREEMENT[case]
    bundle = _linked_collateral_bundle(
        *own, links=links, **{**_OWN_ISSUED_BOND, "issuer_counterparty_reference": issuer}
    )
    if issuer == "CP_X":
        third_party = pl.LazyFrame(
            {"counterparty_reference": ["CP_X"], "entity_type": ["corporate"]}
        )
        counterparties = pl.concat([bundle.counterparties, third_party], how="diagonal_relaxed")
        bundle = dataclasses.replace(
            bundle, counterparties=seal_raw_table(counterparties, "counterparties")
        )
    return PipelineOrchestrator().run_with_data(bundle, _regime_config(regime))


def _item_severities(result: AggregatedResultBundle, table: str, item: str) -> set:
    """Severity of every DQ005 / DQ001 naming ``item`` on ``table`` in a production run."""
    return {
        e.severity
        for e in result.errors
        if e.code in _LINK_CODES
        and e.message.startswith(f"[{table}]")
        and e.exposure_reference == item
    }


@pytest.mark.parametrize("regime", _REGIMES)
class TestTheGateAgreesWithTheEngineOnStillReadPairs:
    """A linked item's own pair, where a step may still read it, against what that step does.

    Real-estate property: the pair is an ERROR exactly when the property is lost
    to L1, which moves its RWA — only with link splitting off, because with it on
    the hierarchy stage reads a linked property through its links (P1.450). The
    own-issue gate: the pair is a WARNING exactly when the gate could not run,
    whether or not its exclusion would have applied — the third-party issuer's
    RWA is correct, the obligor's escapes — and is never an ERROR, because the
    input gate cannot tell those two apart.
    """

    @pytest.mark.parametrize("case", sorted(_PROPERTY_AGREEMENT))
    def test_property_rwa_is_the_hand_calculation(self, regime: str, case: str) -> None:
        *_, expected, _ = _PROPERTY_AGREEMENT[case]

        assert _rwa_of(_property_run(regime, case), "L1") == pytest.approx(expected[regime])

    @pytest.mark.parametrize("case", sorted(_PROPERTY_AGREEMENT))
    def test_property_flagged_exactly_when_reclassed(self, regime: str, case: str) -> None:
        *_, flagged = _PROPERTY_AGREEMENT[case]

        assert _flagged(_property_run(regime, case), "collateral", "P1") is flagged

    @pytest.mark.parametrize("case", sorted(_OWN_ISSUE_AGREEMENT))
    def test_own_issue_rwa_is_the_hand_calculation(self, regime: str, case: str) -> None:
        _, _, _, excluded, _ = _OWN_ISSUE_AGREEMENT[case]
        expected = 1_000_000.0 if excluded else _own_issue_escape_rwa(regime)

        result = _own_issue_run(regime, case)

        assert _rwa_of(result, "LN_B") == pytest.approx(expected, rel=1e-9)
        assert any(e.code == ERROR_OWN_ISSUE_COLLATERAL for e in result.errors) is excluded

    @pytest.mark.parametrize("case", sorted(_OWN_ISSUE_AGREEMENT))
    def test_own_issue_warned_exactly_when_the_gate_could_not_run(
        self, regime: str, case: str
    ) -> None:
        *_, severity = _OWN_ISSUE_AGREEMENT[case]

        found = _item_severities(_own_issue_run(regime, case), "collateral", "C1")

        assert found == (set() if severity is None else {severity})


# =============================================================================
# The file path reports what the in-memory path reports
# =============================================================================


def _fx_undrawn_bundle() -> RawDataBundle:
    """F1 (GBP, limit 2,000,000) drawn EUR 1,000,000 by L1, guarantee G1 at F1_UNDRAWN.

    With FX conversion on, the drawing nets at the EUR/GBP rate (0.85, so
    1,150,000 headroom); with it off, at face value (1,000,000). Either way F1
    mints F1_UNDRAWN, but only the second is visible from the input alone.
    """
    bundle = _undrawn_pipeline_bundle("headroom", "guarantees")
    loans = bundle.loans.with_columns(pl.lit("EUR").alias("currency"))
    fx_rates = pl.LazyFrame(
        {"currency_from": ["EUR"], "currency_to": ["GBP"], "rate": [0.85]},
    )
    return dataclasses.replace(
        bundle,
        loans=seal_raw_table(loans, "loans"),
        fx_rates=seal_raw_table(fx_rates, "fx_rates"),
    )


#: (bundle, configuration settings, table, item, (code, severity) of every
#: finding the item must carry — once each).
#: - The linked own-issued bond C1 with a null own pair is a DQ001 WARNING with
#:   link splitting on (only the own-issue gate still reads the pair, and could
#:   not run) and a DQ001 ERROR with it off (the pair is the item's only pointer).
#: - The linked real-estate item P1 with a null own pair is nothing with link
#:   splitting on (the property enrichment reads it through its link, P1.450)
#:   and a DQ001 ERROR with it off — so the loader, which cannot tell, must
#:   leave nothing behind.
#: - G1 at F1_UNDRAWN of a facility drawn in EUR is a DQ005 WARNING with FX
#:   conversion on (the headroom turns on the rates) and nothing with it off
#:   (face value leaves 1,000,000 of headroom).
#: - G1 at F1_UNDRAWN of the ``_SCOPED_AGREEMENT`` book: BANK_A's solo run
#:   mints the row and applies G1, so nothing — the loader, which cannot apply
#:   the scope, must not leave an ERROR behind (review round 5) — and the
#:   unscoped run mints none, a DQ005 ERROR.
_FILE_PATH_CASES: dict[str, tuple[Any, dict[str, Any], str, str, list[tuple[str, ErrorSeverity]]]] = {
    "link_splitting_on": (
        lambda: _linked_collateral_bundle(None, None, **_OWN_ISSUED_BOND),
        {"enable_collateral_link_splitting": True},
        "collateral", "C1", [(ERROR_MISSING_FIELD, ErrorSeverity.WARNING)],
    ),
    "link_splitting_off": (
        lambda: _linked_collateral_bundle(None, None, **_OWN_ISSUED_BOND),
        {"enable_collateral_link_splitting": False},
        "collateral", "C1", [(ERROR_MISSING_FIELD, ErrorSeverity.ERROR)],
    ),
    "linked_property_splitting_on": (
        lambda: _linked_property_bundle(None, None),
        {"enable_collateral_link_splitting": True},
        "collateral", "P1", [],
    ),
    "linked_property_splitting_off": (
        lambda: _linked_property_bundle(None, None),
        {"enable_collateral_link_splitting": False},
        "collateral", "P1", [(ERROR_MISSING_FIELD, ErrorSeverity.ERROR)],
    ),
    "fx_conversion_on": (
        _fx_undrawn_bundle, {"apply_fx_conversion": True},
        "guarantees", "G1", [(ERROR_ORPHAN_REFERENCE, ErrorSeverity.WARNING)],
    ),
    "fx_conversion_off": (
        _fx_undrawn_bundle, {"apply_fx_conversion": False}, "guarantees", "G1", [],
    ),
    "bank_a_solo": (
        lambda: _scoped_pipeline_bundle("guarantees"),
        {"reporting_entity": "BANK_A", "reporting_basis": ReportingBasis.INDIVIDUAL},
        "guarantees", "G1", [],
    ),
    "unscoped": (
        lambda: _scoped_pipeline_bundle("guarantees"),
        {"reporting_entity": None, "reporting_basis": None},
        "guarantees", "G1", [(ERROR_ORPHAN_REFERENCE, ErrorSeverity.ERROR)],
    ),
}  # fmt: skip


def _item_findings(
    errors: list[CalculationError], table: str, item: str
) -> list[tuple[str, ErrorSeverity, str]]:
    """Every (code, severity, message) naming ``item`` on ``table``, sorted, repeats kept."""
    return sorted(
        (e.code, e.severity, e.message)
        for e in errors
        if e.message.startswith(f"[{table}]") and e.exposure_reference == item
    )


@cache
def _file_path_findings(regime: str, case: str, path: str) -> tuple:
    """The item's findings on one entry path: ``file`` (ParquetLoader) or ``memory``.

    ``file`` writes the bundle to parquet at the registry's paths and loads it
    with ``ParquetLoader``, whose configless gate attaches its errors to the
    bundle (``engine/loader.py::_build_bundle``); ``run_with_data`` then runs the
    gate again with the configuration and keeps only the errors not already
    there (``engine/pipeline.py::_new_input_domain_errors``). ``memory`` runs
    ``run_with_data`` on the bundle alone.
    """
    build, settings, table, item, _ = _FILE_PATH_CASES[case]
    bundle = build()
    config = dataclasses.replace(_regime_config(regime), **settings)
    if path == "memory":
        result = PipelineOrchestrator().run_with_data(bundle, config)
        return tuple(_item_findings(result.errors, table, item))
    sources = DataSourceConfig.from_registry()
    with tempfile.TemporaryDirectory(prefix="p552_file_path_") as root:
        for source in dataclasses.fields(sources):
            frame = getattr(bundle, source.name.removesuffix("_file"), None)
            relative = getattr(sources, source.name)
            if not isinstance(frame, pl.LazyFrame) or relative is None:
                continue
            written = Path(root) / relative
            written.parent.mkdir(parents=True, exist_ok=True)
            frame.collect().write_parquet(written)
        result = PipelineOrchestrator().run_with_data(ParquetLoader(root).load(), config)
        return tuple(_item_findings(result.errors, table, item))


@pytest.mark.parametrize("regime", _REGIMES)
@pytest.mark.parametrize("case", sorted(_FILE_PATH_CASES))
class TestTheFilePathReportsWhatTheInMemoryPathReports:
    """The gate's configuration-dependent findings reach the file path exactly once.

    The file loader runs the gate with no configuration; the pipeline entry runs
    it again with one and keeps only the errors not already on the bundle. A
    finding whose existence or wording turns on the configuration (link
    splitting, FX conversion, the reporting scope) therefore comes from the
    configured call only, as DQ020 does. Before this a configless call that guessed the switch left its
    guess on the bundle beside the configured call's answer: two contradictory
    DQ001s for one item with splitting off, and a WARNING the configured call
    does not raise with FX conversion off.
    """

    def test_the_item_carries_each_finding_once(self, regime: str, case: str) -> None:
        *_, expected = _FILE_PATH_CASES[case]

        found = _file_path_findings(regime, case, "file")

        assert [(code, severity) for code, severity, _ in found] == expected

    def test_the_file_path_matches_the_in_memory_path(self, regime: str, case: str) -> None:
        assert _file_path_findings(regime, case, "file") == _file_path_findings(
            regime, case, "memory"
        )
