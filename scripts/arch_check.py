"""
Architectural linter for RWA Calculator.

Checks machine-verifiable invariants from CLAUDE.md:
1. Every src/ module has `from __future__ import annotations`
2. No ABC imports (Protocol only)
3. No raw .collect().lazy() outside materialise.py (use materialise_edge)
4. No engine= passed to collect/collect_all (engine choice is config-driven)
5. No regulatory scalar literals OR float-rate collection literals (e.g. a
   {float: float} RW map) declared in engine/** — regulatory values live in a
   rulepack pack, read back via rwa_calc.rulebook.resolve
6. No input-domain string-enum collections declared in engine/** (must live in data/schemas.py)
7. No inline `"col" not in schema.names()` defaulting in engine/** (use
   ensure_columns against a ColumnSpec schema in data/schemas.py instead)
8. Every stage module in engine/** declares `logger = logging.getLogger(__name__)`
   and does not call `print()` or `logging.basicConfig()`.
9. Every `@cites(...)` decorator references an instrument allowed by
   `[tool.watchfire]` and a citation the rulebook index recognises. Parse
   failures, unknown instruments, unknown articles (any instrument), and
   version mismatches are fatal; AST-walker ``unresolved`` findings remain
   soft warnings.
10. Every non-exempt module under engine/ and data/schemas.py carries a
    `References:` block in its module docstring (the CLAUDE.md mandated
    shape). Pure reshape / format / IO helpers are listed in
    ``REFERENCES_REQUIRED_EXEMPT``.
11. Architecture-debt ratchet: measured defensive-surface metrics (engine
    `.fill_null(` sites, string-literal column-presence guards,
    `.collect_schema(` probes, max engine module LOC) may not INCREASE
    above the committed baseline in ``scripts/arch_metrics.json``, and the
    watchfire `@cites(` decorator count may not DECREASE below it.
    ``max_engine_module_loc`` doubles as the Phase-4 module-size
    mechanism: the documented target is a ~600-LOC engine-module ceiling,
    and the banked value (monotone decreasing) must keep falling toward
    it as Phase 5+ shrinks the remaining big modules.
    Regenerate after an improvement with
    ``python scripts/arch_check.py --update-baseline``.
12. Import direction: contracts/ imports nothing above domain/data;
    engine/ never imports api/ui/reporting/analysis; reporting/ never
    imports api/ui; data/ and domain/ import nothing above themselves.
    Known legacy inversions are allowlisted in
    ``IMPORT_DIRECTION_ALLOWLIST`` and retired by the architecture
    migration phases (docs/plans/target-architecture-migration.md).
    Engine/** additionally must NOT import ``rwa_calc.data.tables`` at all
    (hard ban, no allowlist — ``check_no_engine_data_tables_imports``): the
    Phase 5 migration relocated every regulatory table module into engine/
    with values sourced from the rulepack packs, so the former shrink-only
    ``engine_data_tables_import_edges`` ratchet reached zero (S13-k) and is
    now zero-tolerance.
13. No bare ``pl.LazyFrame()`` / ``pl.DataFrame().lazy()`` sentinels in
    engine/** — optional frames are ``None`` (migration Phase 2).
14. No Polars namespace registrations anywhere under src/ —
    ``register_(lazyframe|dataframe|expr|series)_namespace`` is extinct
    (migration Phase 4); calculator logic is plain typed functions
    composed via ``.pipe(fn, config)``. No allowlist.
15. The stage registry (``engine/registry.py``) is literal: its module
    body is the docstring, imports, the module logger, and assignments
    whose value is a literal tuple of ``StageSpec(...)`` calls with
    literal/name/attribute arguments — no conditionals, loops,
    comprehensions, or function defs.
16. Stage anatomy: every ``StageSpec.fn`` in the registry is
    ``<stage module>.run`` resolved from ``rwa_calc.engine.stages``, and
    the stage module (single module or package ``__init__``) binds a
    top-level ``run``. Stage packages without a registry slot are pinned
    in ``STAGE_PACKAGES_WITHOUT_RUN`` (shrink-only).
17. No ``config.is_crr`` / ``config.is_basel_3_1`` branching in engine/** —
    regime-dependent behaviour reads a cited rulepack ``Feature`` instead,
    so the divergence is stated once, in the pack, with a citation.
18. No pure re-export shells under engine/ — a module with no defs whose
    body is only imports (plus docstring / ``__future__`` / ``__all__`` /
    the module logger). When an implementation moves into a stage package,
    the old path is deleted and its importers repointed, never kept as a
    thin alias. Allowlist ``REEXPORT_SHELL_ALLOWLIST`` is empty by design.
19. No operator-supplied string may construct a path in scripts/ — not via a
    ``type=Path`` argparse argument, and not via ``Path(sys.argv[...])``,
    ``Path(os.environ...)`` or ``Path(os.getenv(...))``. SonarCloud's
    ``pythonsecurity:S8707`` taint analysis treats argv AND the environment as
    attacker-controlled, and the resulting arbitrary-file-read finding fails
    the ``new_security_rating`` quality gate. Select a fixed ``Path`` from a
    literal via ``choices=`` (or by indexing a literal mapping with a NAME),
    or read the standard location directly, and let callers needing another
    location import the function. The check covered only the ``type=Path``
    spelling until `scripts/pytest_timings.py` reached CI with the other two
    and failed the gate; the taint engine does not care which spelling
    produced the string. Allowlist ``CLI_PATH_ARG_ALLOWLIST`` is empty by
    design.
20. Guard reachability in the contracts layer: every public function in
    ``contracts/validation.py`` (the input contract, guard-shaped in whole)
    and every guard-NAMED public function elsewhere under ``contracts/``
    (``validate_`` / ``check_`` / ``assert_`` / ``require_`` / ``ensure_``)
    must be transitively reachable from production code under ``src/``. A
    written, unit-tested guard that no production path invokes is not a
    guard — it reads as coverage while customer data flows past it.
    Allowlist ``GUARD_REACHABILITY_ALLOWLIST`` is empty by design, and
    ``CONTRACTS_GUARD_SURFACE`` pins the population so the check cannot be
    satisfied by deleting or privatising the guard it measures.
21. No nested Polars window expressions in engine/ — a ``.over()`` may not
    appear inside the INPUT of another ``.over()``. Polars evaluates a
    window's input inside the outer group-by context, so the inner window
    re-runs once per outer group and per-row cost becomes a function of row
    count. Compute the inner result as its own column in a preceding
    ``with_columns`` and read it back with ``pl.col()``. Detection follows
    local-name bindings within one function body (the shipped defect bound
    the nested expression to a local first), resolving each name to the last
    binding that ENDS STRICTLY BEFORE the outer ``.over()``'s own line so a
    self-rebinding statement cannot make a window find itself. No allowlist.
22. One bundle key per publisher sheet code: every ``SheetCode`` in
    ``reporting/filing/sheet_maps.py`` maps to AT MOST ONE of our bundle
    keys. ``resolve_sheet_codes`` returns every key a scoped code addresses,
    so a second key makes the supervisory rule evaluator aggregate the
    publisher's reference across two of our sheets and assert against a
    figure that appears in no submitted workbook — which converts a wrong
    sheet axis into a PASSING rule rather than a break (PR #497). Where
    several internal classes belong to one regulatory class the generator
    fans them onto one key, so the sheet is the class TOTAL the z-axis asks
    for. The reverse shape — several z-codes onto one of our keys — is the
    legitimately-finer IRB axis and stays legal; ``resolve_sheet_codes``
    already enforces closure over it. The gate reads a SOURCE SHAPE — a
    ``SheetCode(...)`` call, or any call passing ``bundle_keys=``, written
    anywhere in the module — so it is not a completeness claim; the live-map
    half is limb 1 of
    ``tests/contracts/test_sheet_index_bundle_key_cardinality.py``, which
    reads ``SHEET_INDEX_MAPS`` itself and holds whatever syntax built it. No
    allowlist.
23. The workspace member is standalone: nothing under
    ``packages/rwa-filer/src/rwa_filer`` imports ``rwa_calc`` — not as an
    ``import`` / ``from`` statement, and not through
    ``importlib.import_module("rwa_calc...")`` / ``__import__("rwa_calc...")``.
    rwa-filer is released on its own and must install and run with rwa-calc
    absent; the dependency points one way only (rwa-calc depends on rwa-filer,
    through one adapter). The shared workspace environment makes ``rwa_calc``
    importable from everywhere, so an inverted import would pass every test
    in this repo and break only for a user who installed the wheel alone —
    which is why this reads the SOURCE, and why CI additionally runs the
    member's tests in an environment that holds it alone. The member also
    meets the package-wide source rules that are not specific to rwa-calc's
    layering: checks 1, 2 and 14. A missing or empty member directory is a
    violation, not a skip. No allowlist.

Checks 5, 6, 7 enforce the data/engine separation. Check 8 enforces the
observability contract (see docs/specifications/observability.md). Check 9
keeps the watchfire citation matrix honest. Check 10 prevents drift in the
module-docstring citation contract (see docs/development/citation-tracking.md).
Checks 11 and 12 are migration-plan Phase 0 guards, check 13 a Phase 2
guard, and checks 14-16 and 18 the Phase 4 uniform-stage-model guards (see
docs/plans/target-architecture-migration.md) — check 18 closes out the
migration by banning the back-compat shells the earlier slices left behind.
Check 20 is Phase 0 of docs/plans/test-space-correctness-proposal.md.
Checks 21 and 22 are graduated LESSONS: a trap that reached production and
was mechanically checkable from the source is now a check rather than prose.
Check 23 is the workspace guard (docs/development/workspace.md).
Rare intentional exceptions are listed in the ALLOWLIST dicts below; adding
a new entry there should be a deliberate, reviewed decision.

Usage:
    python scripts/arch_check.py [path] [--update-baseline]
    # path defaults to src/rwa_calc/; --update-baseline rewrites
    # scripts/arch_metrics.json from the current measured state

Exit codes:
    0 = all checks pass
    1 = violations found
"""

from __future__ import annotations

import ast
import json
import re
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

# The abstraction layer itself is allowed to use raw collect patterns.
# ``polars_engine.py`` (contracts/) names the Polars engine the materialising
# collects run on: from Polars 2.0 the default engine is streaming, which runs
# the pipeline's deep plans several times slower. It lives in contracts/ so the
# input gate (contracts/validation.py) can use it as well as engine/materialise.py.
COLLECT_ALLOWLIST = {"materialise.py", "polars_engine.py"}

_PATH_AGGREGATOR_SCHEMAS = "engine/aggregator/_schemas.py"
_PATH_UTILS = "engine/utils.py"
_PATH_COLLAPSE = "engine/aggregator/_collapse.py"

# Existing module-level regulatory-like scalars in engine/** that were
# deliberately kept in place (see PR notes next to each). New entries require
# explicit regulatory justification — regulatory values otherwise belong in
# src/rwa_calc/data/tables/.
REGULATORY_SCALAR_ALLOWLIST: dict[str, set[str]] = {
    # CRR Art. 62(d) 0.6% T2 credit cap — candidate for relocation to data/tables/
    _PATH_AGGREGATOR_SCHEMAS: {"T2_CREDIT_CAP_RATE"},
    "engine/equity/calculator.py": {
        "_CIU_THIRD_PARTY_MULTIPLIER",  # Art. 132b(2) 20% uplift multiplier
        "_RW_TO_PERCENT",  # audit formatting constant (not regulatory)
    },
    # Inverse standard-normal at 0.999 used by IRB formulas (mathematical, not reg)
    "engine/irb/formulas.py": {"G_999"},
    # Numerical epsilons for parallel-run reconciliation — mathematical
    # tolerances (float exactness / zero-division guards), not regulatory values.
    _PATH_COLLAPSE: {"_EAD_ZERO_GUARD"},
    # Float-dust threshold on facility headroom (a difference of sums is one ulp
    # from zero where the inputs make it zero; escape log 2026-11-24). Mirrors
    # reporting/filing/canonical.py's _SAME_FIGURE_* pair — mathematical, not
    # regulatory.
    "engine/hierarchy/facility_undrawn.py": {
        "_HEADROOM_DUST_RELATIVE",
        "_HEADROOM_DUST_ABSOLUTE",
    },
}

# Module-level float-rate COLLECTION literals (e.g. a ``{float: float}`` RW map)
# that are genuinely engine-internal and NOT regulatory tables. Empty by default
# — regulatory rate tables belong in a rulepack pack (read back via
# ``rwa_calc.rulebook.resolve``); adding an entry here is a deliberate, reviewed
# decision (mirrors REGULATORY_SCALAR_ALLOWLIST for the scalar case).
NUMERIC_TABLE_ALLOWLIST: dict[str, set[str]] = {}

# Existing engine-side string collections that are internal approach/column/driver
# identifiers, not input-domain validation enums. Adding a new entry should be a
# deliberate, reviewed decision — input-domain validation enums belong in
# src/rwa_calc/data/schemas.py.
VALIDATION_ENUM_ALLOWLIST: dict[str, set[str]] = {
    # ApproachType enum values + aggregator fallback labels (internal routing)
    _PATH_AGGREGATOR_SCHEMAS: {"IRB_APPROACHES", "SA_APPROACHES", "EQUITY_APPROACHES"},
    # Art. 231 allocation column mapping (PR #249 — retained as engine config).
    # COLLATERAL_VALUE_CARRIERS is the same kind of thing: the per-leg collateral
    # VALUATION column names on both reporting bases, named once so the producer
    # (collateral.py) and the guarantee leg-split (guarantees.py) cannot drift —
    # they did drift the moment the market-value basis was added, silently
    # reintroducing an N-per-leg double count. Engine-internal output column
    # names, not an input-domain validation enum. FUNDED_SUBSTITUTION_CARRIERS and
    # OTHER_FUNDED_PROTECTION_CARRIERS (P1.493) are the same kind of thing: the
    # risk-weight-substituting funded-protection columns the guarantee leg-split
    # keeps whole on ``__REM`` and off every guarantor leg, named once so the
    # split and the SA protection-order step read one list.
    "engine/crm/expressions.py": {
        "CRM_ALLOC_COLUMNS",
        "COLLATERAL_VALUE_CARRIERS",
        "FUNDED_SUBSTITUTION_CARRIERS",
        "OTHER_FUNDED_PROTECTION_CARRIERS",
    },
    # Nullable-partition-key registry for the partition_by_nullable helper.
    # These are engine-internal column names tightly coupled to the helper's
    # AST-level contract test; keeping them in `data/schemas.py` would split
    # the rule from the code that enforces it.
    _PATH_UTILS: {"NULLABLE_PARTITION_KEYS"},
    # Two-site coupling marker for QRRE-related facility columns. Same
    # rationale as NULLABLE_PARTITION_KEYS: these are engine-internal column
    # names that document a within-package coupling between
    # facility_undrawn._undrawn_select_expressions and
    # enrich.propagate_facility_qrre_columns; the constant exists to make the
    # coupling explicit and is pinned by
    # tests/unit/test_p6_26_qrre_coupling_constant.py. Moving it to
    # data/schemas.py would split the rule from the code that enforces it.
    "engine/hierarchy/__init__.py": {"_FACILITY_QRRE_COUPLED_COLUMNS"},
    # Per-row money columns the securitisation residual multiplier scales.
    # These are engine-internal column names (the calculators' own output
    # columns), not input-domain validation enums. Pinned to the aggregator
    # because moving them to data/schemas.py would split the rule from the
    # code that enforces it.
    "engine/aggregator/_securitisation.py": {"MONEY_COLS"},
    # Per-leg carrier classification for the RE loan-splitter. Same rationale
    # as MONEY_COLS and COLLATERAL_VALUE_CARRIERS: these are engine-internal
    # OUTPUT column names, not an input-domain validation enum. The splitter
    # runs after the CRM processor, so any money carrier it does not rewrite is
    # inherited whole by every emitted leg and double-counts in COREP C 07.00
    # / Pillar 3 CR4 — naming the allocated sets once is what stops the
    # classification drifting away from the code that applies it, and moving
    # them to data/schemas.py would split the rule from its enforcement.
    "engine/re_split/carriers.py": {
        "_PRORATA_CARRIERS",
        "_RE_COLLATERAL_CARRIERS",
        "_RESIDENTIAL_ONLY_CARRIERS",
        "_COMMERCIAL_ONLY_CARRIERS",
    },
}

# Engine modules permitted a direct regime-boolean read — ``config.is_crr`` /
# ``config.is_basel_3_1`` as an attribute or the ``getattr`` form. Regime-
# specific behaviour should read a cited rulepack Feature (``pack.feature(...)``)
# so the regime seam stays in the rulebook; these are the sanctioned exceptions
# (check 17). New entries require explicit justification.
REGIME_BOOL_ALLOWLIST: dict[str, str] = {
    # CRR-only EUR->GBP threshold sync: CRR thresholds are EUR-denominated and
    # converted via eur_gbp_rate; Basel 3.1 thresholds are GBP-native (PS1/26).
    # A genuine regime asymmetry with no rulepack Feature analogue.
    "engine/pipeline.py": "CRR-only EUR/GBP threshold-sync regime asymmetry",
    # No-pack bootstrap fallback (unit-test path); production always threads the
    # resolved rulepack and reads its Features. Retired when the pack becomes a
    # mandatory argument on these entry points. (engine/hierarchy/facility_undrawn.py
    # was retired by P1.452: the MOF waterfall now reads the ``firb_uses_sa_ccf``
    # Feature off the run's pack.)
    "engine/crm/haircuts.py": "no-pack bootstrap fallback (pack-mandatory pending)",
}

_REGIME_BOOL_ATTRS = frozenset({"is_crr", "is_basel_3_1"})

# Pack Citations whose article is legitimately outside watchfire's bundled
# credit-risk index — a documented soft-warn (not a fatal gap), keyed by
# (instrument, article). Mirrors the PS / PRA pending-index soft policy of
# check 9. New entries require explicit regulatory justification.
PACK_CITATION_SOFT_ALLOWLIST: dict[tuple[str, str], str] = {
    ("CRR", "128"): (
        "high-risk exposure class omitted from UK CRR by SI 2021/1078; "
        "Basel 3.1 re-introduces it via PS1/26 (the b31 pack carries the PS citation)"
    ),
    ("CRR", "274"): "SA-CCR alpha — outside watchfire's bundled credit-risk index",
    ("CRR", "378"): (
        "CRR Title V (Settlement Risk) Art. 378 DvP multiplier ladder — not in "
        "watchfire's bundled credit-risk index (UK CRR retains it unchanged)"
    ),
    ("CRR", "379"): (
        "CRR Title V (Settlement Risk) Art. 379 non-DvP free-delivery RW — not in "
        "watchfire's bundled credit-risk index (UK CRR retains it unchanged)"
    ),
    ("CRR", "158"): (
        "Art. 158 (IRB expected-loss amounts) omitted from UK CRR by SI 2021/1078; "
        "the slotting EL rates follow EU CRR / PRA PS1/26 Art. 158(6) Table B"
    ),
    ("CRR", "279b"): (
        "SA-CCR supervisory duration (Art. 279b) — not in watchfire's bundled "
        "credit-risk index (UK CRR retains it unchanged)"
    ),
    ("CRR", "279c"): (
        "SA-CCR maturity-factor formulae (Art. 279c) — not in watchfire's bundled "
        "credit-risk index (UK CRR retains it unchanged)"
    ),
    ("CRR", "277a"): (
        "SA-CCR IR cross-bucket correlations (Art. 277a) — not in watchfire's "
        "bundled credit-risk index (UK CRR retains it unchanged)"
    ),
}

# Engine modules exempt from the check-8 "must declare a module logger" rule.
# These are utility / helper modules (not stage implementations) — they do not
# need their own logger. New stage implementations (loader, classifier,
# calculators, aggregator, etc.) MUST declare `logger = logging.getLogger(__name__)`.
LOGGER_REQUIRED_EXEMPT: set[str] = {
    # Supporting / helper modules that do not correspond to a pipeline stage.
    "engine/ccf.py",
    _PATH_UTILS,
    "engine/crm/collateral.py",
    "engine/crm/expressions.py",
    "engine/crm/guarantees.py",
    "engine/crm/haircuts.py",
    "engine/crm/life_insurance.py",
    "engine/crm/provisions.py",
    "engine/crm/simple_method.py",
    # Pure parameter module: derives the RE-split secured-LTV cap records from
    # the rulepack. No pipeline-stage telemetry (the stage is stage.py).
    "engine/re_split/params.py",
    # Pure expression-builder module: compiles the guarantor / entity SA-RW
    # when/then chains from the rulepack. No pipeline-stage telemetry.
    "engine/sa/guarantor_rw.py",
    # Pure pack-bound CRR / B31 SA risk-weight table/builder modules (relocated
    # from data/tables in Phase 5 / S13-i + S13-j). DataFrame + expression
    # builders, no pipeline-stage telemetry.
    "engine/sa/crr_risk_weight_tables.py",
    "engine/sa/b31_risk_weight_tables.py",
    # Pure pack-bound CRM supervisory-haircut table/function module (relocated
    # from data/tables in Phase 5 / S13-k). FCCM lookups + DataFrame builders,
    # no pipeline-stage telemetry.
    "engine/crm/haircut_tables.py",
    "engine/supporting_factors.py",
    "engine/irb/adjustments.py",
    "engine/irb/formulas.py",
    "engine/irb/guarantee.py",
    "engine/irb/stats_backend.py",
    "engine/aggregator/_crm_reporting.py",
    "engine/aggregator/_el_summary.py",
    "engine/aggregator/_equity_prep.py",
    "engine/aggregator/_floor.py",
    _PATH_AGGREGATOR_SCHEMAS,
    "engine/aggregator/_summaries.py",
    "engine/aggregator/_supporting_factors.py",
    "engine/aggregator/_utils.py",
    # Pure reshape helper: collapses guarantee/RE sub-rows to a key grain for
    # parallel-run reconciliation. No pipeline-stage telemetry.
    _PATH_COLLAPSE,
}

# Modules exempt from the check-10 "must declare a References: block" rule.
# Reshape / format / IO helpers under engine/ that carry no per-function
# regulatory citations — adding a References block would either duplicate the
# parent stage's citations or invent ones. New stage / calculator / aggregator
# modules under engine/ and the data/schemas.py module MUST carry a
# `References:` block in their module docstring.
REFERENCES_REQUIRED_EXEMPT: set[str] = {
    "engine/aggregator/_summaries.py",
    "engine/aggregator/_utils.py",
    _PATH_COLLAPSE,  # pure sub-row collapse helper, no citations
    "engine/aggregator/_equity_prep.py",
    _PATH_AGGREGATOR_SCHEMAS,
    _PATH_UTILS,
    "engine/fx_rate_sync.py",
    "engine/materialise.py",
    "engine/loader.py",
    "engine/irb/stats_backend.py",
}

# Files where an inline `"col" not in schema.names()` check is a legitimate
# non-defaulting pattern (early-exit guard, optional-output-column detection,
# combined warning+default emission). New entries require explicit justification
# — schema-driven defaults otherwise belong in ensure_columns + ColumnSpec.
SCHEMA_DEFAULTS_ALLOWLIST: set[str] = {
    # Early-exit guards (netting / parent-facility detection, CRM output check)
    # — not defaulting.
    "engine/crm/collateral.py",
    "engine/crm/simple_method.py",
    # Combined warning + default emission for PD / LGD under IRB — the warning
    # is part of the data-quality contract and doesn't fit ensure_columns.
    "engine/irb/calculator.py",
    # `ead_final` derivation (fair_value → carrying_value → ead → 0.0) — this
    # is a multi-source fallback, not a simple default.
    "engine/equity/calculator.py",
}

# ---------------------------------------------------------------------------
# Check 11 — architecture-debt ratchet (migration plan Phase 0)
# ---------------------------------------------------------------------------

# Committed baseline for the defensive-surface metrics. Counts may not
# increase (and @cites may not decrease) relative to this file. After an
# improvement, rewrite it with `python scripts/arch_check.py --update-baseline`
# and commit the change alongside the improvement.
RATCHET_BASELINE_PATH = Path(__file__).resolve().parent / "arch_metrics.json"

# Metrics where the measured value may not INCREASE above the baseline.
# ``max_engine_module_loc`` is also the Phase-4 module-size mechanism: the
# documented target is a ~600-LOC engine-module ceiling, and the banked value
# (monotone decreasing) must keep falling toward it as Phase 5+ shrinks the
# remaining big modules. Do not add a separate hard ceiling while modules
# above 600 LOC remain — the ratchet IS the enforcement.
RATCHET_MAX_METRICS = (
    "engine_fill_null_sites",
    "engine_presence_guard_sites",
    "engine_collect_schema_sites",
    "engine_eager_collect_sites",
    "max_engine_module_loc",
    # Phase 7 Sn (§9): the reporting estate is ratcheted the same way —
    # module-size ceiling (one-module-per-template stays enforced by shrink),
    # the multi-candidate pick() ladder census (>2 args; the surviving
    # ladders encode RECORDED regime-divergent sources and may not grow),
    # and the per-template test-file ceiling (the test_corep.py straggler
    # may not re-accrete).
    "max_reporting_module_loc",
    "reporting_multi_candidate_picks",
    "max_reporting_test_file_loc",
)

# Metrics where the measured value may not DECREASE below the baseline.
RATCHET_MIN_METRICS = ("cites_decorators",)

# Check 12 — import direction. Maps a top-level package under src/rwa_calc/
# to the rwa_calc module prefixes it must never import (runtime OR
# TYPE_CHECKING — the layering is conceptual, not just a runtime-cycle rule).
IMPORT_DIRECTION_RULES: dict[str, tuple[str, ...]] = {
    "contracts": (
        "rwa_calc.api",
        "rwa_calc.ui",
        "rwa_calc.reporting",
        "rwa_calc.engine",
        "rwa_calc.analysis",
        "rwa_calc.rulebook",
    ),
    "engine": ("rwa_calc.api", "rwa_calc.ui", "rwa_calc.reporting", "rwa_calc.analysis"),
    # Phase 6 residue R3, closed at Phase 7 Sn (§9): analysis sits below api/ui.
    "analysis": ("rwa_calc.api", "rwa_calc.ui"),
    # The regime seam (migration Phase 4 v0 / Phase 5): sits between
    # contracts and engine — wraps config + data tables, never engine code.
    "rulebook": (
        "rwa_calc.api",
        "rwa_calc.ui",
        "rwa_calc.reporting",
        "rwa_calc.engine",
        "rwa_calc.analysis",
    ),
    "reporting": ("rwa_calc.api", "rwa_calc.ui"),
    "data": (
        "rwa_calc.api",
        "rwa_calc.ui",
        "rwa_calc.reporting",
        "rwa_calc.engine",
        "rwa_calc.contracts",
        "rwa_calc.analysis",
        "rwa_calc.rulebook",
    ),
    "domain": (
        "rwa_calc.api",
        "rwa_calc.ui",
        "rwa_calc.reporting",
        "rwa_calc.engine",
        "rwa_calc.contracts",
        "rwa_calc.data",
        "rwa_calc.analysis",
        "rwa_calc.rulebook",
    ),
}

# ---------------------------------------------------------------------------
# Checks 14-16 — Phase 4 uniform-stage-model guards
# ---------------------------------------------------------------------------

# Check 14: the Polars namespace pattern is extinct (Phase 4, Slice 7).
_NAMESPACE_REGISTRATION_PATTERN = re.compile(
    r"register_(?:lazyframe|dataframe|expr|series)_namespace"
)

# Checks 15/16: the literal stage registry and the stages package root.
_REGISTRY_REL_PATH = ("engine", "registry.py")
_STAGES_IMPORT_PACKAGE = "rwa_calc.engine.stages"

# Check 16: stage packages under engine/stages/ that deliberately expose no
# top-level ``run`` because they are not (yet) registry stages. Shrink-only:
# an entry is deleted when its package gains a registry slot, and a stale
# entry (package gone, or now exposing ``run``) is itself a violation.
#
# Empty by design since the S1 move made engine/stages/ the wiring layer and
# only the wiring layer: every module there is one registry stage's ``run``
# adapter, and the domains they drive are peer packages under engine/. The one
# entry this ever held was ``fx``, which was pinned precisely because it is not
# a stage — it has no ``run`` and no registry slot — and it now lives at
# engine/fx/ with the other domains. A new entry means a domain has reappeared
# inside the wiring folder; that needs a justification comment, not a pin.
STAGE_PACKAGES_WITHOUT_RUN: set[str] = set()

# Modules under engine/ permitted to be pure re-export shells (check 18). A
# shell is a module with no defs whose only statements are imports plus a
# module logger — the shape left behind when an implementation moves to a stage
# package and the old path is kept "for back-compat". Four such shells
# (classifier / hierarchy / re_splitter / fx_converter) were deleted after they
# were found masking a vacuous test: a guard that read `module.__file__` was
# scanning the empty shell instead of the real implementation. Empty by design
# — a new entry needs a justification comment.
REEXPORT_SHELL_ALLOWLIST: set[str] = set()

# Check 19 — pre-existing `type=Path` CLI arguments in scripts/, as a SHRINK-ONLY
# baseline. Entries may be removed, never added: a new one is a new
# pythonsecurity:S8707 sink and a failing security quality gate.
#
# These nine predate the check. They are debt, not exemptions — each is a script
# that will read whatever file its caller names. Three sibling instances have
# already been closed by removing the argument rather than guarding it
# (injection_ratchet.py, coverage_report.py's bank(), check_distribution.py), and
# commit a5d34c0d records why the guard route does not work: a resolve-then-contain
# helper was written twice, was correct both times, and the taint engine reported
# the finding regardless — once relocating it, once multiplying it 5 -> 6.
#
# Draining this list means, per script, either selecting a constant Path from a
# literal mapping via `choices=`, or reading the fixed location and letting
# callers that need another one import the function.
CLI_PATH_ARG_ALLOWLIST: dict[str, set[str]] = {
    "coverage_report.py": {"--out"},
    "defect_injection.py": {"--out"},
    "impact_report.py": {"--out", "--baseline", "--current", "--json", "--markdown"},
    "parity_gate.py": {"--out", "--baseline"},
}

# ---------------------------------------------------------------------------
# Check 20 — guard reachability in the contracts layer (Phase 0 of
# docs/plans/test-space-correctness-proposal.md)
# ---------------------------------------------------------------------------

_CONTRACTS_SUBPACKAGE = "contracts"

# ``contracts/validation.py`` IS the input contract, so every public function
# in it is guard-shaped by construction and is measured in whole. Elsewhere in
# the layer the population is scoped by NAME shape rather than by path: the
# failure mode check 20 closes is "we wrote a guard and never wired it", which
# a future ``contracts/checks.py`` would reproduce exactly, so hard-coding the
# module would let the next instance straight through.
#
# What is deliberately NOT measured is the rest of the layer's public surface —
# the ``create_empty_*`` bundle factories, the ``*_error`` / ``*_warning``
# constructors, ``edge_columns_from_specs``. Ten of those are unreachable today,
# so covering them would give this check a ten-entry allowlist on the day it
# ships, and a gate born allowlisted teaches people to allowlist. They are also
# a different category: a dead constructor is untidy, whereas a dead guard reads
# as coverage. Widening to them is a decision about whether they are public API,
# and it should be taken on its own terms.
_INPUT_CONTRACT_MODULE = "validation.py"
GUARD_NAME_PREFIXES = ("validate_", "check_", "assert_", "require_", "ensure_")

# Guards that are DELIBERATELY unreachable from production, keyed
# ``<module>.py::<function>`` with the reason. **Empty by design.**
#
# Seeding it with the validators that are unreachable today would make the
# check vacuous on arrival — the ``caught-and-parked`` escape class in
# docs/development/escape-log.md, where a gate fires, the finding is filed, and
# the wrong behaviour ships anyway. There are exactly two correct responses to
# an unreachable guard: wire it into a production path, or delete it. An entry
# here has to argue that a guard which never runs is nonetheless right to keep,
# which is a hard argument to make honestly. Stale entries are themselves
# violations, so the list can only be drained.
GUARD_REACHABILITY_ALLOWLIST: dict[str, str] = {}

# The pinned guard population of the contracts layer.
#
# Reachability on its own is satisfiable by REMOVING the thing it measures:
# rename ``validate_pd_range`` to ``_validate_pd_range`` and it leaves the
# population; delete it and the violation leaves with it. This project has
# shipped that shape before — four back-compat shells silently disarmed a
# regression guard that read ``module.__file__`` (check 18) — so the population
# is pinned rather than inferred.
#
# The pin is a FLOOR, not a census: a NEW guard needs no entry (check 20 already
# covers it while it exists), but a pinned name that stops being a public
# module-level function in its module is a violation. Deleting a guard is a
# legitimate outcome — docs/plans/test-space-correctness-proposal.md prescribes
# exactly that for ``validate_raw_data_bundle`` and
# ``validate_resolved_hierarchy_bundle`` — it just has to be deliberate, so the
# pin is deleted in the same commit and a reviewer sees which guard went away.
#
# REMOVED 2026-08-12, in the same change-set that added this check, and recorded
# here because that is the whole point of the pin. Five of the ten unreachable
# validators were DELETED rather than wired, so the reachability limb went green
# as they disappeared and the pin is the only thing that noticed:
# ``validate_schema``, ``validate_schema_to_errors``, ``validate_required_columns``
# (declared-vs-actual schema drift and missing-required-column guards) and
# ``validate_raw_data_bundle``, ``validate_resolved_hierarchy_bundle`` (the two
# the proposal named). Verified before dropping the pins: the definitions and
# their private helpers are gone, and no reference to any of the five survives
# anywhere under src/ or tests/, so this is a completed removal rather than a
# half-migration. The estate is now shipping no declared-schema-drift check at
# all; if that is to come back it comes back as a wired guard.
# REMOVED 2026-08-12 (Phase 1 of the same proposal): ``validate_pd_range``,
# ``validate_lgd_range``, ``validate_ccf_modelled`` and
# ``validate_non_negative_amounts``. Unlike the five above these were REACHABLE
# — Phase 0 wired them — so this is a supersession, not the removal of dead
# code. Each was a one-column interval predicate with its bound baked into a
# default argument; all four are now expressed as ``NumericDomain``
# declarations on the columns themselves (``data/schemas.py``) and read
# generically by ``validation.py::_validate_declared_domains``. Keeping them
# alive as delegates of the generic reader would have re-created the
# per-column hard-coding Phase 1 exists to remove, so they went rather than
# becoming decoration. What replaced them is strictly wider: 75 declared
# domains across 20 tables against the previous four columns, open/closed
# bounds those default arguments could not express, and its own two-way
# ratchet (``scripts/check_input_domains.py``) so the population cannot
# quietly shrink.
CONTRACTS_GUARD_SURFACE: frozenset[str] = frozenset(
    {
        "edges.py::require_brand",
        "validation.py::scrub_non_finite_values",
        "validation.py::validate_aggregated_bundle",
        "validation.py::validate_bundle_values",
        "validation.py::validate_collateral_links",
        "validation.py::validate_column_values",
        "validation.py::validate_duplicate_keys",
        "validation.py::validate_referential_integrity",
    }
)

# Known legacy inversions, allowlisted until the migration phase that retires
# them lands (docs/plans/target-architecture-migration.md). New entries
# require explicit justification.
IMPORT_DIRECTION_ALLOWLIST: dict[str, set[str]] = {
    # TYPE_CHECKING-only: CalculationResponse return type on ResultExporter /
    # report-generator protocols; CollateralLinkAllocation on the CRM
    # protocol. Retired by Phase 4 (protocol diet) / Phase 7 (reporting input
    # = sealed aggregator exit contract). ResolvedRulepack is the Phase 5
    # ``pack`` argument on CRMProcessorProtocol.get_crm_unified_bundle — the
    # rulepack type is genuinely part of the stage contract; revisited when the
    # rulebook data subtree (model/resolve, which never import contracts) is
    # re-layered below contracts (Phase 5 / S11 config split).
    "contracts/protocols.py": {
        "rwa_calc.api.models",
        "rwa_calc.engine.crm.link_allocation",
        "rwa_calc.rulebook.resolve",
    },
}


def _is_excluded(py_file: Path) -> bool:
    """Skip __init__.py (re-export modules) and ui/marimo/ (different execution model)."""
    if py_file.name == "__init__.py":
        return True
    parts = py_file.parts
    return bool("ui" in parts and "marimo" in parts)


def check_future_annotations(path: Path) -> list[str]:
    """Every .py file with code must have `from __future__ import annotations`."""
    violations = []
    for py_file in sorted(path.rglob("*.py")):
        if _is_excluded(py_file):
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not text.strip():
            continue
        # Only check files that contain imports, defs, or classes
        has_code = any(
            line.strip().startswith(("import ", "from ", "def ", "class ", "@"))
            for line in text.split("\n")
            if not line.strip().startswith("#")
        )
        if not has_code:
            continue
        if "from __future__ import annotations" not in text:
            violations.append(f"  {py_file}: missing `from __future__ import annotations`")
    return violations


def check_no_abc(path: Path) -> list[str]:
    """No ABC imports -- use Protocol instead."""
    violations = []
    pattern = re.compile(r"^\s*(from\s+abc\s+import|import\s+abc\b)")
    for py_file in sorted(path.rglob("*.py")):
        try:
            lines = py_file.read_text(encoding="utf-8").split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        for i, line in enumerate(lines, 1):
            if pattern.match(line):
                violations.append(f"  {py_file}:{i}: ABC import -- use Protocol instead")
    return violations


def check_no_collect_lazy(path: Path) -> list[str]:
    """No .collect().lazy() outside materialise.py -- use materialise_edge()."""
    violations = []
    pattern = re.compile(r"\.collect\(\)\s*\.lazy\(\)")
    for py_file in sorted(path.rglob("*.py")):
        if py_file.name in COLLECT_ALLOWLIST:
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for i, line in enumerate(text.split("\n"), 1):
            stripped = line.strip()
            if stripped.startswith(("#", '"""', "'''")):
                continue
            if pattern.search(line):
                violations.append(f"  {py_file}:{i}: .collect().lazy() -- use materialise_edge()")
    return violations


def check_no_engine_arg(path: Path) -> list[str]:
    """No engine= in collect calls -- engine choice is config-driven via materialise.py."""
    violations = []
    pattern = re.compile(r"(\.collect|collect_all)\([^)]*engine\s*=")
    for py_file in sorted(path.rglob("*.py")):
        if py_file.name in COLLECT_ALLOWLIST:
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for i, line in enumerate(text.split("\n"), 1):
            stripped = line.strip()
            if stripped.startswith(("#", '"""', "'''")):
                continue
            if pattern.search(line):
                violations.append(f"  {py_file}:{i}: engine= in collect -- use materialise.py")
    return violations


# ---------------------------------------------------------------------------
# Data/engine separation checks (PRs #244, #246, #247, #248, #249)
# ---------------------------------------------------------------------------


def _is_upper_const_name(name: str) -> bool:
    """True when name is UPPER_SNAKE_CASE (leading underscores allowed)."""
    stripped = name.lstrip("_")
    if not stripped:
        return False
    if not any(c.isalpha() for c in stripped):
        return False
    return stripped == stripped.upper()


def _iter_module_assignments(tree: ast.Module) -> Iterator[tuple[int, str, ast.AST]]:
    """Yield (lineno, target_name, value_node) for top-level `NAME = value` assigns."""
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and stmt.value is not None:
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name):
                    yield stmt.lineno, tgt.id, stmt.value
        elif (
            isinstance(stmt, ast.AnnAssign)
            and stmt.value is not None
            and isinstance(stmt.target, ast.Name)
        ):
            yield stmt.lineno, stmt.target.id, stmt.value


def _constant_is_reg_scalar(value: object) -> bool:
    """True when a bare numeric literal qualifies as a regulatory scalar."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value not in (0, 1, -1)
    return False


def _unaryop_is_reg_scalar(node: ast.UnaryOp) -> bool:
    """True when a UnaryOp wrapping a numeric literal qualifies as a regulatory scalar."""
    if not isinstance(node.operand, ast.Constant):
        return False
    val = node.operand.value
    if isinstance(val, bool):
        return False
    if isinstance(val, (int, float)):
        return val not in (0, 1)
    return False


def _call_is_reg_scalar(node: ast.Call) -> bool:
    """True when a Call is a typical regulatory-scalar wrapper (Decimal / float / int)."""
    fn = node.func
    fn_name: str | None = None
    if isinstance(fn, ast.Name):
        fn_name = fn.id
    elif isinstance(fn, ast.Attribute):
        fn_name = fn.attr
    if fn_name == "Decimal":
        return True
    return bool(fn_name in {"float", "int"} and len(node.args) == 1 and not node.keywords)


def _rhs_is_regulatory_scalar(node: ast.AST) -> bool:
    """True when the RHS looks like a hardcoded regulatory scalar literal.

    Covers:
    - bare numeric literals (int/float) other than the trivial 0, 1, -1
    - Decimal("...") / Decimal(...) calls
    - float(...) / int(...) calls with a single argument (typical alias pattern)
    """
    if isinstance(node, ast.Constant):
        return _constant_is_reg_scalar(node.value)
    if isinstance(node, ast.UnaryOp):
        return _unaryop_is_reg_scalar(node)
    if isinstance(node, ast.Call):
        return _call_is_reg_scalar(node)
    return False


def _rhs_is_str_collection(node: ast.AST) -> bool:
    """True when the RHS is a non-trivial all-string-literal collection.

    Matches:
    - list/tuple/set literal with >= 2 string-literal elements
    - dict with >= 2 string-literal keys AND all string-literal values
    - frozenset(...)/set(...)/tuple(...)/list(...) wrapping such a collection
    """
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        elts = node.elts
        if len(elts) < 2:
            return False
        return all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in elts)
    if isinstance(node, ast.Dict):
        if len(node.keys) < 2:
            return False
        keys_ok = all(
            k is not None and isinstance(k, ast.Constant) and isinstance(k.value, str)
            for k in node.keys
        )
        vals_ok = all(isinstance(v, ast.Constant) and isinstance(v.value, str) for v in node.values)
        return keys_ok and vals_ok
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"frozenset", "set", "tuple", "list"}
        and len(node.args) == 1
    ):
        return _rhs_is_str_collection(node.args[0])
    return False


def _node_is_reg_float_literal(node: ast.AST) -> bool:
    """True when an AST node is a non-trivial float literal (a rate/RW/LGD value).

    Restricted to floats (the rate-table signal); integer literals are excluded
    because module-level int tuples in engine are CQS orderings / counts, not
    regulatory values. 0.0 / 1.0 / -1.0 are trivial and ignored.
    """
    if isinstance(node, ast.Constant):
        return isinstance(node.value, float) and node.value not in (0.0, 1.0, -1.0)
    if isinstance(node, ast.UnaryOp) and isinstance(node.operand, ast.Constant):
        val = node.operand.value
        return isinstance(val, float) and val not in (0.0, 1.0, -1.0)
    return False


def _rhs_is_numeric_collection(node: ast.AST) -> bool:
    """True when the RHS is a non-trivial collection LITERAL holding raw float
    rate values as keys / values / elements (e.g. a ``{float: float}`` RW map).

    This catches the regulatory-table class that checks 5/6 miss (scalars /
    string collections). Pack-derived collections (``dict(pack.lookup(...))``),
    dataclass-valued maps (values are ``Call`` nodes), dtype schemas (values are
    attributes) and string/enum maps are NOT matched — none hold raw float
    literals directly. Such tables belong in a rulepack pack, read back via
    ``rwa_calc.rulebook.resolve``.
    """
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        if len(node.elts) < 2:
            return False
        return any(_node_is_reg_float_literal(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        if len(node.keys) < 2:
            return False
        in_keys = any(k is not None and _node_is_reg_float_literal(k) for k in node.keys)
        in_vals = any(_node_is_reg_float_literal(v) for v in node.values)
        return in_keys or in_vals
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"frozenset", "set", "tuple", "list"}
        and len(node.args) == 1
    ):
        return _rhs_is_numeric_collection(node.args[0])
    return False


def _iter_engine_files(path: Path) -> Iterator[Path]:
    """Yield every .py file under `<path>/engine/`, skipping __init__.py."""
    engine_root = path / "engine"
    if not engine_root.exists():
        return
    for py_file in sorted(engine_root.rglob("*.py")):
        if py_file.name == "__init__.py":
            continue
        yield py_file


def check_no_regulatory_scalars_in_engine(path: Path) -> list[str]:
    """Module-level regulatory scalar literals belong in data/tables/, not engine/**."""
    violations: list[str] = []
    for py_file in _iter_engine_files(path):
        rel = py_file.relative_to(path).as_posix()
        allowed = REGULATORY_SCALAR_ALLOWLIST.get(rel, set())
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for lineno, name, value in _iter_module_assignments(tree):
            if not _is_upper_const_name(name):
                continue
            if name in allowed:
                continue
            if _rhs_is_regulatory_scalar(value):
                violations.append(
                    f"  {py_file}:{lineno}: {name} -- regulatory scalar in engine/ "
                    "(move to a rulepack pack or allowlist in arch_check.py)"
                )
    return violations


def check_no_numeric_tables_in_engine(path: Path) -> list[str]:
    """Module-level float-rate COLLECTION literals belong in a rulepack pack.

    Sibling of check 5 (scalars) / check 6 (string collections) for the
    regulatory-table class those miss: a module-level ``{float: float}`` /
    list-of-floats literal (e.g. the former ``LIFE_INSURANCE_RW_MAP`` Art. 232
    map). Regulatory rate tables live in ``rulebook/packs`` and are read back via
    ``rwa_calc.rulebook.resolve``; pack-derived / dataclass-valued / dtype /
    string collections are not matched (they hold no raw float literals).
    """
    violations: list[str] = []
    for py_file in _iter_engine_files(path):
        rel = py_file.relative_to(path).as_posix()
        allowed = NUMERIC_TABLE_ALLOWLIST.get(rel, set())
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for lineno, name, value in _iter_module_assignments(tree):
            if not _is_upper_const_name(name):
                continue
            if name in allowed:
                continue
            if _rhs_is_numeric_collection(value):
                violations.append(
                    f"  {py_file}:{lineno}: {name} -- regulatory float-rate table in engine/ "
                    "(move to a rulepack pack and read it back via resolve, or allowlist)"
                )
    return violations


def _line_triggers_schema_default(
    line: str, pattern: re.Pattern[str], exempt_marker: re.Pattern[str]
) -> bool:
    """True when a line is a real inline-schema-default violation (post-exemption)."""
    stripped = line.strip()
    if stripped.startswith(("#", '"""', "'''")):
        return False
    if exempt_marker.search(line):
        return False
    return bool(pattern.search(line))


def check_no_inline_schema_defaults(path: Path) -> list[str]:
    """No inline `"col" not in schema.names()` / `"col" not in df.columns` in engine/**.

    The schema-driven replacement is ``ensure_columns(lf, <SCHEMA>)`` where
    ``<SCHEMA>`` is a ``dict[str, ColumnSpec]`` from ``data/schemas.py`` (or an
    ad-hoc fragment). Exemptions:

    - Per-file: listed in ``SCHEMA_DEFAULTS_ALLOWLIST`` (for files that are
      systematically exempt, e.g. early-exit guards throughout).
    - Per-line: append ``# arch-exempt: <reason>`` to the line to document why
      the inline pattern is the right tool (derivation, multi-source fallback,
      etc.).
    """
    violations: list[str] = []
    pattern = re.compile(
        r'"[^"]+"\s+not\s+in\s+(?:\w+\.collect_schema\(\)\.names\(\)|\w+\.names\(\)|\w+\.columns)'
    )
    exempt_marker = re.compile(r"#\s*arch-exempt\b")
    for py_file in _iter_engine_files(path):
        rel = py_file.relative_to(path).as_posix()
        if rel in SCHEMA_DEFAULTS_ALLOWLIST:
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for i, line in enumerate(text.split("\n"), 1):
            if _line_triggers_schema_default(line, pattern, exempt_marker):
                violations.append(
                    f"  {py_file}:{i}: inline `not in schema.names()` -- "
                    "use ensure_columns against a ColumnSpec schema "
                    "(or append '# arch-exempt: <reason>' if intentional)"
                )
    return violations


def check_no_validation_enums_in_engine(path: Path) -> list[str]:
    """Module-level string-enum collections belong in data/schemas.py, not engine/**."""
    violations: list[str] = []
    for py_file in _iter_engine_files(path):
        rel = py_file.relative_to(path).as_posix()
        allowed = VALIDATION_ENUM_ALLOWLIST.get(rel, set())
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for lineno, name, value in _iter_module_assignments(tree):
            if not _is_upper_const_name(name):
                continue
            if name in allowed:
                continue
            if _rhs_is_str_collection(value):
                violations.append(
                    f"  {py_file}:{lineno}: {name} -- string-literal collection in engine/ "
                    "(move to src/rwa_calc/data/schemas.py or allowlist in arch_check.py)"
                )
    return violations


def _regime_bool_violation(node: ast.AST) -> str | None:
    """Return the offending regime-bool attr for an AST node, else None.

    Catches ``<expr>.is_crr`` / ``<expr>.is_basel_3_1`` attribute reads and the
    ``getattr(<expr>, "is_crr"|"is_basel_3_1"[, ...])`` form.
    """
    if isinstance(node, ast.Attribute) and node.attr in _REGIME_BOOL_ATTRS:
        return node.attr
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 2
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value in _REGIME_BOOL_ATTRS
    ):
        return f"getattr(..., {node.args[1].value!r})"
    return None


def check_no_regime_bool_in_engine(path: Path) -> list[str]:
    """engine/** must not branch on ``config.is_crr`` / ``config.is_basel_3_1``.

    Regime-specific behaviour reads a cited rulepack Feature
    (``pack.feature(...)``), keeping the regime seam in the rulebook rather than
    scattering ``is_crr`` / ``is_basel_3_1`` checks through the engine. Catches
    both attribute reads and the ``getattr`` form; sanctioned exceptions
    (dual-run validation, genuine regime asymmetries, no-pack bootstrap
    fallbacks) are listed in REGIME_BOOL_ALLOWLIST.
    """
    violations: list[str] = []
    for py_file in _iter_engine_files(path):
        rel = py_file.relative_to(path).as_posix()
        if rel in REGIME_BOOL_ALLOWLIST:
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for node in ast.walk(tree):
            offending = _regime_bool_violation(node)
            if offending is not None:
                violations.append(
                    f"  {py_file}:{getattr(node, 'lineno', '?')}: reads {offending} -- "
                    "regime branching belongs in a rulepack Feature (pack.feature(...)); "
                    "allowlist in arch_check.py only for a genuine asymmetry / bootstrap"
                )
    return violations


def _check_logger_declared(
    py_file: Path, rel: str, text: str, logger_pattern: re.Pattern[str]
) -> list[str]:
    """Return a violation if a non-exempt engine module lacks the module logger."""
    if rel in LOGGER_REQUIRED_EXEMPT or logger_pattern.search(text):
        return []
    return [
        f"  {py_file}: stage module must declare "
        "`logger = logging.getLogger(__name__)` "
        "(or be added to LOGGER_REQUIRED_EXEMPT if it is a helper module)"
    ]


def _check_no_print_or_basic_config(
    py_file: Path,
    text: str,
    print_pattern: re.Pattern[str],
    basic_config_pattern: re.Pattern[str],
) -> list[str]:
    """Return per-line violations for `print(` and `logging.basicConfig(` usage."""
    violations: list[str] = []
    for i, line in enumerate(text.split("\n"), 1):
        stripped = line.strip()
        if stripped.startswith(("#", '"""', "'''")):
            continue
        if print_pattern.search(line):
            violations.append(f"  {py_file}:{i}: `print(` in engine/ — use a module logger")
        if basic_config_pattern.search(line):
            violations.append(
                f"  {py_file}:{i}: `logging.basicConfig(` in engine/ — "
                "use rwa_calc.observability.configure_logging at the entry point"
            )
    return violations


def check_engine_logger_contract(path: Path) -> list[str]:
    """Every non-exempt engine module declares a module logger and avoids
    `print()` / `logging.basicConfig()`.

    Stage modules are expected to emit their operational telemetry through a
    logger — see docs/specifications/observability.md. Helper modules under
    engine/ that do not correspond to a pipeline stage are listed in
    ``LOGGER_REQUIRED_EXEMPT``.
    """
    violations: list[str] = []
    logger_pattern = re.compile(
        r"^\s*logger\s*=\s*logging\.getLogger\(__name__\)\s*$", re.MULTILINE
    )
    print_pattern = re.compile(r"(?<![\w.])print\s*\(")
    basic_config_pattern = re.compile(r"logging\.basicConfig\s*\(")

    for py_file in _iter_engine_files(path):
        rel = py_file.relative_to(path).as_posix()
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        violations.extend(_check_logger_declared(py_file, rel, text, logger_pattern))
        violations.extend(
            _check_no_print_or_basic_config(py_file, text, print_pattern, basic_config_pattern)
        )
    return violations


def check_module_references(path: Path) -> list[str]:
    """Every non-exempt module under engine/ and data/schemas.py carries a
    ``References:`` block in its module docstring.

    The CLAUDE.md docstring contract requires every regulatory module to cite
    the CRR / PRA PS1/26 / BCBS articles it implements. Reshape, format, and
    IO helpers that legitimately have no per-function regulatory citations are
    listed in ``REFERENCES_REQUIRED_EXEMPT``. The check is a literal token
    grep (``References:``) so existing protocol-only References blocks (e.g.
    ``loader.py``-style) remain valid — strict citation-form enforcement is
    the job of watchfire (check 9) on the ``@cites(...)`` decorators.
    """
    violations: list[str] = []
    targets = list(_iter_engine_files(path))
    schemas = path / "data" / "schemas.py"
    if schemas.exists():
        targets.append(schemas)
    for py_file in targets:
        rel = py_file.relative_to(path).as_posix()
        if rel in REFERENCES_REQUIRED_EXEMPT:
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        docstring = ast.get_docstring(tree) or ""
        if "References:" not in docstring:
            violations.append(
                f"  {py_file}: module docstring missing `References:` block "
                "(cite CRR / PS1/26 articles, or add to "
                "REFERENCES_REQUIRED_EXEMPT in scripts/arch_check.py if a "
                "pure helper)"
            )
    return violations


# ---------------------------------------------------------------------------
# Check 11 — architecture-debt ratchet (migration plan Phase 0)
# ---------------------------------------------------------------------------

_FILL_NULL_PATTERN = re.compile(r"\.fill_null\(")
_COLLECT_SCHEMA_PATTERN = re.compile(r"\.collect_schema\(")
# String-literal membership test — `"col" in cols` / `"col" not in df.columns`.
# An approximation of "column-presence guard" (also catches dict-key probes),
# but a *consistent* one: the ratchet tracks the trend, not the exact census.
_PRESENCE_GUARD_PATTERN = re.compile(r"""["'][\w .-]+["']\s+(?:not\s+)?in\s+""")
_CITES_PATTERN = re.compile(r"@cites\(")
# Raw eager collects in engine/** (excl. collect_schema). Phase 1 discipline:
# stage-edge collects live in materialise.py; the remaining engine sites are
# small-lookup collects whose census is the allowlist — it may not grow.
_EAGER_COLLECT_PATTERN = re.compile(r"\.collect\(\)|collect_all\(")


def _count_pattern_lines(text: str, pattern: re.Pattern[str]) -> int:
    """Count pattern occurrences, skipping comment-only lines."""
    code_lines = _code_line_numbers(text)
    count = 0
    for lineno, line in enumerate(text.split("\n"), 1):
        if code_lines is not None and lineno not in code_lines:
            continue
        if line.strip().startswith("#"):
            continue
        count += len(pattern.findall(line))
    return count


def _code_line_numbers(text: str) -> set[int] | None:
    """Line numbers carrying actual code tokens (not docstrings/comments).

    A docstring or comment that *mentions* ``.collect()`` or ``.fill_null(``
    must not move the ratchet metrics. Lines whose only tokens are STRING /
    COMMENT / whitespace are excluded; a line like ``"col" in cols`` still
    qualifies because ``in`` and ``cols`` are code tokens on the same line.
    Returns None (count all lines) when tokenisation fails.
    """
    import io
    import tokenize

    non_code = {
        tokenize.COMMENT,
        tokenize.STRING,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENCODING,
        tokenize.ENDMARKER,
    }
    code_lines: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in non_code:
                continue
            for lineno in range(tok.start[0], tok.end[0] + 1):
                code_lines.add(lineno)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    return code_lines


def check_no_engine_data_tables_imports(path: Path) -> list[str]:
    """Check 12 (hard ban) — engine/** must not import ``rwa_calc.data.tables``.

    The Phase 5 migration relocated every regulatory table module out of
    ``data/tables`` into ``engine/`` (values sourced from the rulepack packs via
    ``rwa_calc.rulebook.resolve``), so ``data/tables`` holds no engine-facing
    code. This was a shrink-only ratchet (``engine_data_tables_import_edges``)
    until the count reached zero in S13-k; it is now a zero-tolerance ban with
    no allowlist. A new ``from rwa_calc.data.tables[...] import ...`` in
    engine/** is a regression — read the cited rulepack pack instead.

    Module-level AND inline (in-function) imports both count (``ast.walk`` sees
    every node).
    """
    violations: list[str] = []
    for py_file in _iter_engine_files(path):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (
                    node.module == "rwa_calc.data.tables"
                    or node.module.startswith("rwa_calc.data.tables.")
                )
            ):
                violations.append(
                    f"  {py_file}:{node.lineno}: engine/ imports {node.module} — "
                    "data/tables is retired; read the rulepack pack via "
                    "rwa_calc.rulebook.resolve instead (check 12 hard ban)"
                )
    return violations


def _measure_ratchet_metrics(path: Path) -> dict[str, int]:
    """Measure the defensive-surface metrics over `path` (the package root)."""
    fill_null = presence = collect_schema = eager_collects = max_loc = 0
    for py_file in _iter_engine_files(path):
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        fill_null += _count_pattern_lines(text, _FILL_NULL_PATTERN)
        presence += _count_pattern_lines(text, _PRESENCE_GUARD_PATTERN)
        collect_schema += _count_pattern_lines(text, _COLLECT_SCHEMA_PATTERN)
        if py_file.name != "materialise.py":
            eager_collects += _count_pattern_lines(text, _EAGER_COLLECT_PATTERN)
        max_loc = max(max_loc, text.count("\n") + 1)

    cites = 0
    for py_file in sorted(path.rglob("*.py")):
        if _is_excluded(py_file):
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        cites += _count_pattern_lines(text, _CITES_PATTERN)

    max_reporting_loc = 0
    multi_picks = 0
    reporting_dir = path / "reporting"
    if reporting_dir.is_dir():
        for py_file in sorted(reporting_dir.rglob("*.py")):
            if py_file.name == "__init__.py":
                continue
            try:
                text = py_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            max_reporting_loc = max(max_reporting_loc, text.count("\n") + 1)
            multi_picks += _count_multi_candidate_picks(text)

    # Phase 7 Sn (§9): the per-template test files may not re-accrete into a
    # single-file xdist straggler. Walked from the repo root next to src/.
    max_reporting_test_loc = 0
    tests_dir = path.parent.parent / "tests" / "unit" / "reporting"
    if tests_dir.is_dir():
        for py_file in sorted(tests_dir.rglob("*.py")):
            try:
                text = py_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            max_reporting_test_loc = max(max_reporting_test_loc, text.count("\n") + 1)

    return {
        "engine_fill_null_sites": fill_null,
        "engine_presence_guard_sites": presence,
        "engine_collect_schema_sites": collect_schema,
        "engine_eager_collect_sites": eager_collects,
        "max_engine_module_loc": max_loc,
        "cites_decorators": cites,
        "max_reporting_module_loc": max_reporting_loc,
        "reporting_multi_candidate_picks": multi_picks,
        "max_reporting_test_file_loc": max_reporting_test_loc,
    }


def _count_multi_candidate_picks(text: str) -> int:
    """Count ``pick(cols, a, b, ...)`` calls carrying MORE than one candidate.

    The surviving multi-candidate ladders in reporting/ encode RECORDED
    regime-divergent sources (e.g. ``lgd_floored``/``lgd_input``) and
    test-boundary tolerance — they may not grow (Phase 7 Sn §9 scope-down:
    ratcheted shrink-only, not banned outright).
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return 0
    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name in ("pick", "_pick") and len(node.args) > 2:  # noqa: PLR2004
            count += 1
    return count


def write_ratchet_baseline(path: Path) -> dict[str, int]:
    """Measure and persist the ratchet baseline. Returns the metrics written."""
    metrics = _measure_ratchet_metrics(path)
    payload: dict[str, object] = {
        "_comment": (
            "Architecture-debt ratchet baseline (arch_check check 11). "
            "Counts may not increase (cites_decorators may not decrease). "
            "Regenerate after an improvement with: "
            "python scripts/arch_check.py --update-baseline"
        ),
        **metrics,
    }
    RATCHET_BASELINE_PATH.write_text(
        json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    return metrics


def check_ratchet_metrics(path: Path) -> list[str]:
    """Defensive-surface metrics may not regress vs scripts/arch_metrics.json.

    See docs/plans/target-architecture-migration.md (Phase 0). The baseline is
    a committed file; improvements are banked by rewriting it via
    ``--update-baseline`` in the same commit as the improvement.

    ``max_engine_module_loc`` is also the Phase-4 module-size mechanism: the
    documented target is a ~600-LOC engine-module ceiling, and the banked
    value (monotone decreasing) must keep falling toward it as Phase 5+
    shrinks the remaining big modules.
    """
    if not (path / "engine").is_dir():
        return []  # not the package root (e.g. a subpath run) — skip
    if not RATCHET_BASELINE_PATH.exists():
        return [
            f"  missing {RATCHET_BASELINE_PATH} — generate it with "
            "`python scripts/arch_check.py --update-baseline` and commit it"
        ]
    try:
        baseline = json.loads(RATCHET_BASELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"  unreadable {RATCHET_BASELINE_PATH}: {exc}"]

    current = _measure_ratchet_metrics(path)
    violations: list[str] = []
    improvements: list[str] = []
    for metric in RATCHET_MAX_METRICS:
        base = baseline.get(metric)
        if not isinstance(base, int):
            violations.append(f"  baseline missing/invalid metric {metric!r}")
            continue
        if current[metric] > base:
            violations.append(
                f"  {metric}: {current[metric]} > baseline {base} — defensive "
                "surface grew; remove the regression (preferred) or justify a "
                "baseline bump in review"
            )
        elif current[metric] < base:
            improvements.append(metric)
    for metric in RATCHET_MIN_METRICS:
        base = baseline.get(metric)
        if not isinstance(base, int):
            violations.append(f"  baseline missing/invalid metric {metric!r}")
            continue
        if current[metric] < base:
            violations.append(
                f"  {metric}: {current[metric]} < baseline {base} — the "
                "citation matrix may never shrink (restore @cites or justify "
                "a baseline rewrite in review)"
            )
        elif current[metric] > base:
            improvements.append(metric)
    if improvements and not violations:
        print(
            "[NOTE] ratchet metrics improved "
            f"({', '.join(improvements)}) — bank it: "
            "`python scripts/arch_check.py --update-baseline`"
        )
    return violations


# ---------------------------------------------------------------------------
# Check 12 — import direction (migration plan Phase 0)
# ---------------------------------------------------------------------------


def _resolve_relative_import(module_parts: tuple[str, ...], node: ast.ImportFrom) -> str | None:
    """Resolve a relative ImportFrom to an absolute dotted module name."""
    if node.level == 0:
        return node.module
    if node.level > len(module_parts):
        return None
    base = module_parts[: len(module_parts) - node.level]
    if node.module:
        return ".".join((*base, node.module))
    return ".".join(base) if base else None


def _iter_imported_modules(
    tree: ast.Module, module_parts: tuple[str, ...]
) -> Iterator[tuple[int, str]]:
    """Yield (lineno, absolute_module_name) for every import in the tree."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            resolved = _resolve_relative_import(module_parts, node)
            if resolved:
                yield node.lineno, resolved


def check_import_direction(path: Path) -> list[str]:
    """Layer imports must point downward (IMPORT_DIRECTION_RULES).

    Applies to runtime AND ``TYPE_CHECKING`` imports — the layering is
    conceptual, not just a runtime-cycle rule. Known legacy inversions are
    allowlisted in ``IMPORT_DIRECTION_ALLOWLIST`` with the migration phase
    that retires them.
    """
    violations: list[str] = []
    for py_file in sorted(path.rglob("*.py")):
        rel_parts = py_file.relative_to(path).parts
        layer = rel_parts[0] if len(rel_parts) > 1 else None
        if layer not in IMPORT_DIRECTION_RULES:
            continue
        rel = py_file.relative_to(path).as_posix()
        banned = IMPORT_DIRECTION_RULES[layer]
        allowed = IMPORT_DIRECTION_ALLOWLIST.get(rel, set())
        # rwa_calc.<layer>.<subpath> — for resolving relative imports
        module_parts = ("rwa_calc", *rel_parts[:-1], py_file.stem)
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for lineno, module in _iter_imported_modules(tree, module_parts):
            for prefix in banned:
                if module == prefix or module.startswith(prefix + "."):
                    if module in allowed or prefix in allowed:
                        continue
                    violations.append(
                        f"  {py_file}:{lineno}: {layer}/ imports {module} — "
                        "layering points downward (see check 12; allowlist "
                        "requires a migration-phase justification)"
                    )
    return violations


def check_no_empty_frame_sentinels(path: Path) -> list[str]:
    """No bare ``pl.LazyFrame()`` / ``pl.DataFrame().lazy()`` sentinels in engine/**.

    Migration Phase 2: optional frames are ``None`` — an empty-LazyFrame
    sentinel conflates "absent input" with "zero-row result", forcing every
    consumer to guess which it has (the root of the presence-guard debt).
    A genuine zero-row frame produced by a filter is fine; what this bans is
    *constructing* an empty frame to stand in for a missing one.
    """
    violations = []
    pattern = re.compile(r"pl\.LazyFrame\(\s*\)|pl\.DataFrame\(\s*\)\s*\.lazy\(\)")
    engine_root = path / "engine"
    if not engine_root.exists():
        return []
    for py_file in sorted(engine_root.rglob("*.py")):
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        code_lines = _code_line_numbers(text)
        for i, line in enumerate(text.split("\n"), 1):
            if code_lines is not None and i not in code_lines:
                continue
            if pattern.search(line):
                violations.append(
                    f"  {py_file}:{i}: empty-LazyFrame sentinel -- optional frames are None"
                )
    return violations


# ---------------------------------------------------------------------------
# Checks 14-16 — Phase 4 uniform-stage-model guards
# ---------------------------------------------------------------------------


def check_no_polars_namespace_registrations(path: Path) -> list[str]:
    """No Polars namespace registrations anywhere under the target path.

    The namespace pattern (``@pl.api.register_lazyframe_namespace`` and
    siblings) was retired in migration Phase 4 (Slice 7) — calculator logic
    is plain typed functions composed via ``.pipe(fn, config)``. The scan
    covers the whole package (not just engine/) so the pattern cannot
    migrate to analysis/ui. No allowlist.
    """
    violations: list[str] = []
    for py_file in sorted(path.rglob("*.py")):
        try:
            text = py_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        code_lines = _code_line_numbers(text)
        for i, line in enumerate(text.split("\n"), 1):
            if code_lines is not None and i not in code_lines:
                continue
            if _NAMESPACE_REGISTRATION_PATTERN.search(line):
                violations.append(
                    f"  {py_file}:{i}: Polars namespace registration -- the pattern is "
                    "extinct (Phase 4); write plain typed functions composed via .pipe()"
                )
    return violations


def _registry_path(path: Path) -> Path:
    """The literal stage registry under the target package root."""
    return path.joinpath(*_REGISTRY_REL_PATH)


def _is_module_logger_assign(stmt: ast.stmt) -> bool:
    """True for the canonical ``logger = logging.getLogger(__name__)`` line."""
    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
        return False
    target = stmt.targets[0]
    return isinstance(target, ast.Name) and target.id == "logger"


def _stage_spec_element_violation(node: ast.AST) -> str | None:
    """Reason a registry tuple element is not a literal StageSpec call, or None."""
    if not isinstance(node, ast.Call):
        return "element is not a StageSpec(...) call"
    func = node.func
    func_name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    if func_name != "StageSpec":
        return f"call to {func_name!r} -- only StageSpec(...) elements are allowed"
    for arg in [*node.args, *(kw.value for kw in node.keywords)]:
        if not isinstance(arg, (ast.Constant, ast.Name, ast.Attribute)):
            return "StageSpec argument must be a literal, name, or attribute reference"
    return None


def check_registry_is_literal(path: Path) -> list[str]:
    """``engine/registry.py`` stays a literal, diff-reviewable stage list.

    Migration Phase 4: the module body may contain only the module
    docstring, imports, the module logger assignment, and assignments whose
    value is a literal tuple/list of ``StageSpec(...)`` calls with
    literal/name/attribute arguments. Conditionals, loops, comprehensions,
    function/class defs and any other computation make the stage order
    non-grep-able and are banned.
    """
    if not (path / "engine").is_dir():
        return []  # not the package root (e.g. a subpath run) — skip
    registry = _registry_path(path)
    if not registry.exists():
        return [f"  missing {registry} -- the literal stage registry is mandatory (Phase 4)"]
    try:
        tree = ast.parse(registry.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        return [f"  unreadable {registry}: {exc}"]

    violations: list[str] = []
    for idx, stmt in enumerate(tree.body):
        if (
            idx == 0
            and isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            continue  # module docstring
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        if _is_module_logger_assign(stmt):
            continue
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
            if isinstance(stmt.value, (ast.Tuple, ast.List)):
                for elt in stmt.value.elts:
                    reason = _stage_spec_element_violation(elt)
                    if reason:
                        violations.append(f"  {registry}:{elt.lineno}: {reason}")
                continue
            violations.append(
                f"  {registry}:{stmt.lineno}: assignment value must be a literal "
                "tuple of StageSpec(...) calls"
            )
            continue
        violations.append(
            f"  {registry}:{stmt.lineno}: {type(stmt).__name__} not allowed in the "
            "literal stage registry (docstring/imports/logger/StageSpec tuple only)"
        )
    return violations


def _registry_stage_aliases(tree: ast.Module) -> dict[str, str]:
    """Map registry import aliases to stage module names under engine/stages/."""
    aliases: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == _STAGES_IMPORT_PACKAGE:
            for alias in stmt.names:
                aliases[alias.asname or alias.name] = alias.name
    return aliases


def _module_binds_run(py_file: Path) -> bool:
    """True when the module defines a top-level ``run`` or binds one via import."""
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return False
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == "run":
            return True
        if isinstance(stmt, ast.ImportFrom) and any(
            (alias.asname or alias.name) == "run" for alias in stmt.names
        ):
            return True
    return False


def _stage_spec_fn_violations(
    registry: Path, tree: ast.Module, aliases: dict[str, str], stages_root: Path
) -> list[str]:
    """Pin every StageSpec.fn in the registry to an engine/stages/ ``run``."""
    violations: list[str] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "StageSpec"
        ):
            continue
        fn_arg = (
            node.args[1]
            if len(node.args) > 1
            else next((kw.value for kw in node.keywords if kw.arg == "fn"), None)
        )
        if fn_arg is None:
            violations.append(f"  {registry}:{node.lineno}: StageSpec has no fn argument")
            continue
        if not (
            isinstance(fn_arg, ast.Attribute)
            and fn_arg.attr == "run"
            and isinstance(fn_arg.value, ast.Name)
        ):
            violations.append(
                f"  {registry}:{node.lineno}: StageSpec.fn must be `<stage module>.run`"
            )
            continue
        stage_name = aliases.get(fn_arg.value.id)
        if stage_name is None:
            violations.append(
                f"  {registry}:{node.lineno}: {fn_arg.value.id!r} is not imported from "
                f"{_STAGES_IMPORT_PACKAGE} -- stage fns live under engine/stages/"
            )
            continue
        single = stages_root / f"{stage_name}.py"
        stage_file = single if single.exists() else stages_root / stage_name / "__init__.py"
        if not stage_file.exists():
            violations.append(
                f"  {registry}:{node.lineno}: stage module engine/stages/{stage_name} not found"
            )
        elif not _module_binds_run(stage_file):
            violations.append(
                f"  {stage_file}: stage module must define or re-export a top-level `run`"
            )
    return violations


def _stage_package_run_violations(stages_root: Path) -> list[str]:
    """Every stage package exposes ``run`` unless pinned (shrink-only allowlist).

    Since the S1 move there are no packages under engine/stages/ at all — it
    holds one flat ``run`` adapter module per registry stage — so the glob
    below finds nothing and this returns empty. That emptiness is the
    invariant, not an accident: the branch is retained because it is the one
    executable statement of "engine/stages/ is the wiring layer and only the
    wiring layer", and it fires the moment a package REAPPEARS here without a
    ``run``.

    It guards a reversal, not an accident. The packages S1 moved out were put
    under ``stages/`` deliberately — Phase 4 made each stage package the single
    home of its component, and CLAUDE.md instructed importing
    ``HierarchyResolver`` from ``engine.stages.hierarchy``. That convention was
    followed correctly; this review reversed it, for the reasons in
    docs/plans/architecture-review-2026-08-29.md §2. So the risk this check
    covers is not carelessness but the opposite: someone following the earlier,
    still widely-documented rule and recreating the layout on purpose. Do not
    weaken it on the grounds that the mistake looks implausible.
    """
    violations: list[str] = []
    for pkg_init in sorted(stages_root.glob("*/__init__.py")):
        pkg_name = pkg_init.parent.name
        exposes_run = _module_binds_run(pkg_init)
        if pkg_name in STAGE_PACKAGES_WITHOUT_RUN:
            if exposes_run:
                violations.append(
                    f"  {pkg_init}: stale STAGE_PACKAGES_WITHOUT_RUN entry {pkg_name!r} "
                    "-- the package now exposes `run`; delete the entry"
                )
            continue
        if not exposes_run:
            violations.append(
                f"  {pkg_init}: stage package must expose `run` from its __init__ "
                "(or be pinned in STAGE_PACKAGES_WITHOUT_RUN)"
            )
    for entry in sorted(STAGE_PACKAGES_WITHOUT_RUN):
        if not (stages_root / entry / "__init__.py").exists():
            violations.append(
                f"  stale STAGE_PACKAGES_WITHOUT_RUN entry {entry!r} -- no such "
                "package under engine/stages/; delete the entry"
            )
    return violations


def check_stage_anatomy(path: Path) -> list[str]:
    """Registry stage fns are ``engine/stages/<stage>.run``; stages expose ``run``.

    Migration Phase 4 mechanical pins:
    - every ``StageSpec`` fn argument is ``<alias>.run`` where ``<alias>`` is
      imported from ``rwa_calc.engine.stages`` in the registry;
    - the referenced stage module (single module ``stages/<name>.py`` or
      package ``stages/<name>/__init__.py``) binds a top-level ``run``;
    - every package directly under ``engine/stages/`` exposes ``run`` from
      its ``__init__`` unless pinned in ``STAGE_PACKAGES_WITHOUT_RUN``
      (shrink-only; stale entries are violations).

    A missing or unparseable registry is check 15's violation — this check
    skips silently rather than double-reporting.
    """
    if not (path / "engine").is_dir():
        return []  # not the package root (e.g. a subpath run) — skip
    registry = _registry_path(path)
    if not registry.exists():
        return []
    try:
        tree = ast.parse(registry.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return []

    stages_root = path / "engine" / "stages"
    violations = _stage_spec_fn_violations(
        registry, tree, _registry_stage_aliases(tree), stages_root
    )
    if stages_root.is_dir():
        violations.extend(_stage_package_run_violations(stages_root))
    return violations


def check_no_reexport_shells(path: Path) -> list[str]:
    """No pure re-export shells under engine/ — delete the module, move the imports.

    When an implementation moves into a stage package it is tempting to leave
    the old module behind as a thin alias so existing imports keep working. The
    result is a file that reads like a stage but holds nothing: two names for
    one thing, and a docstring that describes code living elsewhere.

    The concrete harm is not stylistic. ``engine/hierarchy.py`` survived as such
    a shell, and a regression guard that scanned ``hierarchy_module.__file__``
    for a forbidden marker silently began scanning the 28-line shell instead of
    the implementation — passing unconditionally. A shell also absorbs the
    module-logger requirement (check 8) with a logger that can never emit.

    A module is a shell when it declares no function or class, imports at least
    one name, and every other top-level statement is the module docstring, a
    ``__future__`` import, ``__all__``, or the module logger. Modules that also
    define constants (e.g. ``engine/registry.py``) are not shells.
    """
    violations: list[str] = []
    for py_file in _iter_engine_files(path):
        rel = py_file.relative_to(path).as_posix()
        if rel in REEXPORT_SHELL_ALLOWLIST:
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        if not _is_reexport_shell(tree):
            continue
        violations.append(
            f"{rel}: pure re-export shell (no defs, only imports). Delete it and "
            f"import from the real module; add to REEXPORT_SHELL_ALLOWLIST only "
            f"with a justification."
        )
    return violations


def check_no_cli_path_arguments(path: Path) -> list[str]:
    """No operator-supplied string builds a path in scripts/ — remove the source, don't guard it.

    SonarCloud's ``pythonsecurity:S8707`` treats ``argv`` as attacker-controlled,
    so any command-line string used to construct a path is an arbitrary-file-read
    sink. It is a MAJOR vulnerability, which takes ``new_security_rating`` to C
    against a required A and **fails the quality gate** — the finding cannot be
    excluded under Automatic Analysis (see ``.sonarcloud.properties``).

    This check exists because the lesson did not survive as prose. Three separate
    scripts shipped the same construct and each was fixed the same way:
    ``injection_ratchet.py``, ``coverage_report.py``'s ``bank()``, and
    ``check_distribution.py``. Commit ``a5d34c0d`` is the important record — a
    resolve-then-contain guard was written twice, was *correct* both times
    (``--scorecard /etc/passwd`` was genuinely rejected), and the taint engine
    reported the finding anyway, once moving it and once multiplying it. So the
    remedy is structural: do not accept the path.

    Two patterns satisfy this. Select a constant ``Path`` from a literal mapping
    via ``choices=`` (``--ladder {legacy,full}``), or read the fixed location
    directly and let callers needing another one import the function and pass it.
    Both leave nothing for a later edit to get subtly wrong.

    **The check itself had this gap.** It detected only the ``type=Path``
    spelling, so ``scripts/pytest_timings.py`` reached CI with
    ``Path(sys.argv[1])`` and ``Path(os.environ.get("PERF_OUT", ...))`` and
    failed the quality gate on a high-severity finding. The environment is an
    operator input exactly as argv is, and the taint engine does not care which
    spelling produced the string — so both are now flagged, via
    :func:`_operator_input_in_path_call`.

    Scans ``scripts/`` regardless of the target path, since that is where this
    project's CLI surface lives.
    """
    del path  # this check is scoped to scripts/, not the analysed target
    scripts_dir = Path(__file__).resolve().parent
    violations: list[str] = []

    for py_file in sorted(scripts_dir.glob("*.py")):
        allowed = CLI_PATH_ARG_ALLOWLIST.get(py_file.name, set())
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if _is_add_argument_call(node):
                flag = _add_argument_flag(node)
                if flag in allowed:
                    continue
                for keyword in node.keywords:
                    if keyword.arg == "type" and _names_path(keyword.value):
                        violations.append(
                            f"scripts/{py_file.name}: add_argument({flag}) uses type=Path. "
                            f"An operator-supplied string must not construct a path "
                            f"(pythonsecurity:S8707 — fails the security quality gate). "
                            f"Use choices= over a literal Path mapping, or read the fixed "
                            f"location and let callers import the function."
                        )
                continue
            source = _operator_input_in_path_call(node)
            if source is not None and source not in allowed:
                violations.append(
                    f"scripts/{py_file.name}:{node.lineno}: Path(...) is built from "
                    f"{source}. An operator-supplied string must not construct a path "
                    f"(pythonsecurity:S8707 — fails the security quality gate). Index a "
                    f"literal mapping of constant Paths by NAME, or read the fixed "
                    f"location and let callers import the function."
                )
    return violations


#: The operator-controlled sources check 19 refuses to see inside a ``Path(...)``.
#: ``type=Path`` was the only spelling detected until a plugin reached CI with
#: ``Path(sys.argv[1])`` and ``Path(os.environ.get(...))``; the taint engine does
#: not care which spelling produced the string.
_OPERATOR_INPUT_ATTRS: dict[str, str] = {"argv": "sys.argv", "environ": "os.environ"}
_OPERATOR_INPUT_FUNCS: dict[str, str] = {"getenv": "os.getenv"}


def _operator_input_in_path_call(node: ast.AST) -> str | None:
    """Name the operator input a ``Path(...)`` call derives from, if any.

    Returns the source (``sys.argv`` / ``os.environ`` / ``os.getenv``) so the
    message can say which one, or ``None`` when the call is safe. Walks the whole
    argument subtree, so an intermediate ``.get(...)``, index or ``or`` default
    does not hide the source.
    """
    if not (isinstance(node, ast.Call) and _names_path(node.func)):
        return None
    for arg in node.args:
        for inner in ast.walk(arg):
            if isinstance(inner, ast.Attribute) and inner.attr in _OPERATOR_INPUT_ATTRS:
                return _OPERATOR_INPUT_ATTRS[inner.attr]
            if isinstance(inner, ast.Call):
                func = inner.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
                if name in _OPERATOR_INPUT_FUNCS:
                    return _OPERATOR_INPUT_FUNCS[name]
    return None


def _is_add_argument_call(node: ast.AST) -> bool:
    """True for a ``....add_argument(...)`` call."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "add_argument"
    )


def _add_argument_flag(node: ast.Call) -> str:
    """Return the argument's flag string for the message, or '?' when absent."""
    for arg in node.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
    return "?"


def _names_path(node: ast.expr) -> bool:
    """True for ``Path`` or ``pathlib.Path`` used as an argparse ``type=``."""
    if isinstance(node, ast.Name):
        return node.id == "Path"
    return isinstance(node, ast.Attribute) and node.attr == "Path"


def _is_reexport_shell(tree: ast.Module) -> bool:
    """True when a module's body is imports and nothing of substance."""
    imports = 0
    for node in tree.body:
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            return False
        if isinstance(node, ast.Import | ast.ImportFrom):
            if not (isinstance(node, ast.ImportFrom) and node.module == "__future__"):
                imports += 1
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # module docstring
        if _is_module_logger(node) or _is_dunder_all(node):
            continue
        return False  # a real module-level statement — not a shell
    return imports > 0


def _is_module_logger(node: ast.stmt) -> bool:
    """True for ``logger = logging.getLogger(__name__)``."""
    if not isinstance(node, ast.Assign) or len(node.targets) != 1:
        return False
    target = node.targets[0]
    if not isinstance(target, ast.Name) or target.id != "logger":
        return False
    call = node.value
    return (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "getLogger"
    )


def _is_dunder_all(node: ast.stmt) -> bool:
    """True for an ``__all__ = [...]`` assignment."""
    return (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "__all__"
    )


# ---------------------------------------------------------------------------
# Check 20 — guard reachability in the contracts layer (correctness proposal
# Phase 0)
# ---------------------------------------------------------------------------

# Per contracts module: (module-level functions, production entry points,
# names reachable from those entry points).
GuardReachability = tuple[dict[str, ast.stmt], set[str], set[str]]


def _contracts_root(path: Path) -> Path:
    """The contracts layer under the target package root."""
    return path / _CONTRACTS_SUBPACKAGE


def _module_level_functions(tree: ast.Module) -> dict[str, ast.stmt]:
    """Map name -> node for every module-level ``def`` / ``async def``."""
    return {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _referenced_names(tree: ast.AST, names: frozenset[str]) -> set[str]:
    """Names from ``names`` appearing as a CODE reference anywhere in ``tree``.

    AST-based rather than a regex over the text, because the two differ in
    exactly the cases that decide this check. A name written in a docstring, a
    comment or an ``__all__`` string list is not a reference — describing a
    validator is not calling it, and re-exporting it is not either. Covers the
    bare form (``validate_pd_range(...)``, ``@require_brand``: an ``ast.Name``
    load) and the qualified form (``validation.validate_pd_range(...)``: an
    ``ast.Attribute``), while ``from ... import validate_pd_range`` produces an
    ``ast.alias`` and correctly does not count.
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in names:
            found.add(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in names:
            found.add(node.attr)
    return found


def _reachable_from(entry: set[str], calls: dict[str, set[str]]) -> set[str]:
    """Transitive closure of the intra-module call graph from the entry set."""
    reached: set[str] = set()
    stack = list(entry)
    while stack:
        current = stack.pop()
        if current in reached:
            continue
        reached.add(current)
        stack.extend(calls.get(current, ()))
    return reached


def _parse_package(path: Path) -> dict[Path, ast.Module]:
    """Parse every module under the package root once; skip unparseable files."""
    trees: dict[Path, ast.Module] = {}
    for py_file in sorted(path.rglob("*.py")):
        try:
            trees[py_file] = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
    return trees


def measure_guard_reachability(path: Path) -> dict[Path, GuardReachability]:
    """Measure contracts-layer reachability under the package root.

    Returns one entry per non-``__init__`` module under ``contracts/`` holding
    ``(functions, entry_points, reachable)``:

    - ``functions`` — every module-level function, name -> AST node;
    - ``entry_points`` — those referenced in code by some OTHER module under
      the package root;
    - ``reachable`` — the transitive closure over intra-module calls from
      those entry points.

    This is the single implementation of the analysis. The census script
    ``scripts/validator_reachability.py`` reads it from here rather than
    keeping its own copy, and the dependency points diagnostic -> gate and
    never the other way: the gate runs in CI and under the contract tests, and
    must keep working if the census script is renamed, broken or deleted.

    **Known bound, in the safe direction.** The closure is taken per module, so
    a guard called only from a dead function in a DIFFERENT module counts as
    reachable. That under-reports violations and never invents one; a
    whole-package call graph is the upgrade if the layer ever grows one.
    """
    trees = _parse_package(path)
    contracts_root = _contracts_root(path)
    modules = [
        module
        for module in trees
        if module.is_relative_to(contracts_root) and module.name != "__init__.py"
    ]
    functions_by_module = {module: _module_level_functions(trees[module]) for module in modules}
    all_names = frozenset(name for functions in functions_by_module.values() for name in functions)
    if not all_names:
        return {}

    referenced_by: dict[str, set[Path]] = {}
    for py_file, tree in trees.items():
        for name in _referenced_names(tree, all_names):
            referenced_by.setdefault(name, set()).add(py_file)

    results: dict[Path, GuardReachability] = {}
    for module, functions in functions_by_module.items():
        if not functions:
            continue
        names = frozenset(functions)
        calls = {name: _referenced_names(node, names) for name, node in functions.items()}
        entry = {name for name in names if referenced_by.get(name, set()) - {module}}
        results[module] = (functions, entry, _reachable_from(entry, calls))
    return results


def is_measured_guard(module: Path, name: str) -> bool:
    """True for a public function check 20 measures.

    The input-contract module is measured in whole; everywhere else in the
    layer the guard shape is the name (``GUARD_NAME_PREFIXES``). Public
    because ``scripts/validator_reachability.py`` reports on the same
    population and must not re-derive it.
    """
    if name.startswith("_"):
        return False
    if module.name == _INPUT_CONTRACT_MODULE:
        return True
    return name.startswith(GUARD_NAME_PREFIXES)


def check_guard_reachability(path: Path) -> list[str]:
    """Every guard in ``contracts/`` is reachable from production code in src/.

    This project's dominant failure mode, named in its own escape log, is to
    build the instrument and stop before wiring it — three escape-log entries
    are classed ``gate-not-run`` for exactly that. The input contract is the
    fifth measured instance: 10 of the 14 public validators in
    ``contracts/validation.py`` (402 lines, every one carrying green unit
    tests) could not be reached from any production path, so a feed sending
    PD = 1.5 to mean "1.5%" returned an RWA understated by 99.9%, silently, on
    every run. Green unit tests over unreachable code read as coverage.

    A guard is reachable when some other module under the package root
    references it in code, or when a reachable sibling in the same module
    calls it. Re-export does not count: a name listed in
    ``contracts/__init__.py`` or in ``__all__`` is exported, not invoked.

    Two responses to a violation are correct — wire it into a production path,
    or delete it. ``GUARD_REACHABILITY_ALLOWLIST`` is for the case where an
    unreachable guard is genuinely right to keep, and is empty by design; a
    stale entry (no longer public, or reachable again) is itself a violation,
    so the list can only be drained.

    Deleting a guard would satisfy the reachability rule too, which is the
    shape of gate this repo has been fooled by before. ``CONTRACTS_GUARD_
    SURFACE`` closes that: a pinned name that stops being a public
    module-level function fails the check whether it was deleted, privatised,
    or moved to another module — and losing the whole file fails it as well.
    """
    contracts_root = _contracts_root(path)
    if not contracts_root.is_dir():
        return []  # not the package root (e.g. a subpath run) — skip
    measured = measure_guard_reachability(path)
    if not measured:
        return [
            f"  {contracts_root}: no contracts module holds a module-level function -- "
            "the input contract is mandatory (check 20); if it moved, repoint "
            "_CONTRACTS_SUBPACKAGE / _INPUT_CONTRACT_MODULE in arch_check.py"
        ]

    violations: list[str] = []
    live: set[str] = set()
    reachable_keys: set[str] = set()
    for module, (functions, _entry, reachable) in sorted(measured.items()):
        for name, node in sorted(functions.items()):
            if not is_measured_guard(module, name):
                continue
            key = f"{module.name}::{name}"
            live.add(key)
            if name in reachable:
                reachable_keys.add(key)
                continue
            if key in GUARD_REACHABILITY_ALLOWLIST:
                continue
            violations.append(
                f"  {module}:{node.lineno}: {name} -- guard unreachable from production "
                "(nothing else under src/ calls it, directly or transitively). Wire it "
                "into a production path or delete it; a guard nothing runs still reads "
                "as coverage"
            )
    violations.extend(_guard_surface_violations(contracts_root, live, reachable_keys))
    return violations


def _guard_surface_violations(
    contracts_root: Path, live: set[str], reachable: set[str]
) -> list[str]:
    """Pin the measured population, and keep the allowlist drainable.

    Three ways check 20 could otherwise be defused without anyone deciding to:
    delete or privatise a pinned guard (the population shrinks and the
    violation goes with it), or leave an allowlist entry behind after the
    guard it excused has been wired or removed.
    """
    violations: list[str] = []
    for key in sorted(CONTRACTS_GUARD_SURFACE - live):
        violations.append(
            f"  {contracts_root}: {key} -- pinned in CONTRACTS_GUARD_SURFACE but no longer "
            "a public module-level function there. Check 20 may not be satisfied by "
            "deleting, privatising or relocating the guard it measures; if the removal is "
            "deliberate, delete the pin in the same commit so a reviewer sees it"
        )
    for key in sorted(set(GUARD_REACHABILITY_ALLOWLIST) - live):
        violations.append(
            f"  {contracts_root}: stale GUARD_REACHABILITY_ALLOWLIST entry {key!r} -- no "
            "such public guard; delete the entry"
        )
    for key in sorted(set(GUARD_REACHABILITY_ALLOWLIST) & reachable):
        violations.append(
            f"  {contracts_root}: stale GUARD_REACHABILITY_ALLOWLIST entry {key!r} -- it is "
            "now reachable from production; delete the entry (the list only shrinks)"
        )
    return violations


# ---------------------------------------------------------------------------
# Check 21 — no nested Polars window expressions in engine/
# ---------------------------------------------------------------------------

#: Scope-introducing nodes. A name bound inside one of these is not a binding
#: of the enclosing scope, so the resolver stops at their boundary.
_NESTED_SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def check_no_nested_window_expressions(path: Path) -> list[str]:
    """No Polars ``.over()`` inside the INPUT of another ``.over()`` in engine/.

    The rule: an expression whose windowed input itself contains a window is a
    violation. Compute the inner result as its own column in a preceding
    ``with_columns`` and read it back with ``pl.col()``.

    The mechanism: Polars evaluates a window function's input inside the OUTER
    group-by context, so an inner window re-runs once per outer group. Cost
    stops being a function of row count alone and becomes a function of row
    count times group count — invisible on a fixture, catastrophic on a book.

    The escape this closes: commit ``8ec7d302`` (P1.320) put a
    ``cum_sum().over([cp, fac])`` ordinal and a ``max().over([cp, fac])`` group
    limit into the input of ``.sum().over(cp)`` in
    ``engine/classify/subtypes.py``. The classify stage went from 0.5 s to
    5.6 s at 374k rows and shipped that way from v0.3.27 to v0.3.32 with every
    correctness gate green: nothing in the estate measured how the classifier
    scales, and the benchmark job is deselected from both the dev loop and the
    CI test job.

    Source-order binding rule, and why it is not optional: the shipped defect
    binds the nested expression to a LOCAL first and only then windows it, so
    the scan must follow local names — but a resolver that follows them
    without respecting source order makes a window find ITSELF.
    ``engine/supporting_factors.py`` is the production instance: its single
    window sits in a statement that REBINDS the frame name
    (``exposures = exposures.with_columns(... .over(...) ...)``) and the
    window's receiver reaches that same name through a chain of local bindings
    (``drawn_in_e_star`` -> ``drawn_expr`` -> ``has_drawn`` -> ``names`` ->
    ``schema`` -> ``exposures``). So a name resolves only to the last binding
    that ENDS STRICTLY BEFORE the outer ``.over()`` call's own line.

    Only the window's INPUT (the receiver chain) is scanned, not its partition
    arguments — the input is what Polars re-evaluates per group, and it is the
    shape the remedy moves out.
    """
    engine_root = path / "engine"
    if not engine_root.exists():
        return []

    violations: list[str] = []
    for py_file in sorted(engine_root.rglob("*.py")):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for scope in _iter_expression_scopes(tree):
            nodes = _scope_owned_nodes(scope)
            bindings = _local_name_bindings(nodes)
            violations.extend(_nested_window_violations(py_file, nodes, bindings))
    return violations


def _nested_window_violations(
    py_file: Path,
    nodes: list[ast.AST],
    bindings: dict[str, list[tuple[int, int, ast.AST]]],
) -> list[str]:
    """One message per ``.over()`` in ``nodes`` whose input reaches another window."""
    violations: list[str] = []
    for call in nodes:
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        attribute = call.func
        if attribute.attr != "over":
            continue
        line = attribute.end_lineno or call.lineno
        if not _window_input_contains_window(attribute.value, bindings, line):
            continue
        violations.append(
            f"  {py_file}:{line}: nested Polars window -- this .over()'s input contains "
            "another .over(), which Polars re-evaluates once per outer group. Compute "
            "the inner result as its own column in a preceding with_columns and read it "
            "back with pl.col()"
        )
    return violations


def _iter_expression_scopes(tree: ast.Module) -> Iterator[ast.AST]:
    """Yield the module and every function/lambda body as its own name scope."""
    yield tree
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            yield node


def _scope_owned_nodes(scope: ast.AST) -> list[ast.AST]:
    """Every descendant of ``scope`` that is not inside a nested scope."""
    owned: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_NODES):
            continue
        owned.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return owned


def _local_name_bindings(nodes: list[ast.AST]) -> dict[str, list[tuple[int, int, ast.AST]]]:
    """Map each locally assigned name to its ``(end_line, end_col, value)`` bindings.

    ``end_line`` / ``end_col`` are the end of the whole binding statement, which
    is what the source-order rule compares against: a statement still being
    evaluated when the outer window runs cannot be that window's input. Each
    list is in ``_scope_owned_nodes`` collection order, which is NOT source
    order — see ``_resolve_binding``.
    """
    bindings: dict[str, list[tuple[int, int, ast.AST]]] = {}
    for node in nodes:
        if isinstance(node, ast.Assign):
            targets: list[ast.expr] = list(node.targets)
            value: ast.expr | None = node.value
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
            targets, value = [node.target], node.value
        else:
            continue
        if value is None:
            continue
        end_line = node.end_lineno or node.lineno
        end_col = node.end_col_offset or 0
        for target in targets:
            if isinstance(target, ast.Name):
                bindings.setdefault(target.id, []).append((end_line, end_col, value))
    return bindings


def _is_over_call(node: ast.AST) -> bool:
    """True for a ``<expr>.over(...)`` call node."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "over"
    )


def _window_input_contains_window(
    receiver: ast.AST,
    bindings: dict[str, list[tuple[int, int, ast.AST]]],
    outer_line: int,
) -> bool:
    """True when ``receiver`` reaches a ``.over()`` call, following local names.

    A name resolves to the last binding that ENDS STRICTLY BEFORE
    ``outer_line`` — see ``check_no_nested_window_expressions`` for the trap
    that rule exists to avoid. ``seen`` makes a self-referential binding
    (``exposures = exposures.with_columns(...)``) terminate.
    """
    seen: set[int] = set()
    stack: list[ast.AST] = [receiver]
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if _is_over_call(node):
            return True
        if isinstance(node, ast.Name):
            bound = _resolve_binding(node.id, bindings, outer_line)
            if bound is not None:
                stack.append(bound)
            continue
        stack.extend(ast.iter_child_nodes(node))
    return False


def _resolve_binding(
    name: str,
    bindings: dict[str, list[tuple[int, int, ast.AST]]],
    outer_line: int,
) -> ast.AST | None:
    """The last value bound to ``name`` by a statement ending before ``outer_line``.

    "Last" is the greatest SOURCE POSITION, taken with ``max``, because
    ``_local_name_bindings`` collects in ``_scope_owned_nodes`` order and that
    is a stack walk rather than a source-order walk: reading ``candidates[-1]``
    would resolve a rebound name to whichever binding the walk happened to
    reach last, which both misses a window arriving on a later binding and
    invents one on a name whose earlier windowed value has since been
    materialised into a column.
    """
    candidates = [b for b in bindings.get(name, []) if b[0] < outer_line]
    if not candidates:
        return None
    return max(candidates, key=lambda binding: (binding[0], binding[1]))[2]


# ---------------------------------------------------------------------------
# Check 22 — one bundle key per publisher sheet code
# ---------------------------------------------------------------------------

#: Where the publisher z-axis (sheet) index maps live. Scanned as a DIRECTORY
#: rather than as one named module, so moving ``sheet_maps.py`` WITHIN that package
#: keeps it measured.
#:
#: What the population pin below catches is the maps being emptied, or
#: ``SheetCode`` being renamed. It does NOT catch the ``filing/`` PACKAGE
#: moving: ``root.is_dir()`` is then False and the scan has nothing to walk. So
#: a run against the package root treats a missing directory as a violation
#: rather than a skip, and only a genuine subpath run may skip.
_SHEET_MAP_SUBPACKAGE = ("reporting", "filing")
#: The package root, so a full run cannot silently take the subpath skip branch.
_PACKAGE_ROOT_NAME = "rwa_calc"
_SHEET_CODE_CTOR = "SheetCode"
#: ``bundle_keys`` is the third POSITIONAL parameter of ``SheetCode`` — and the
#: keyword is read on a call to ANYTHING, because ``replace(entry,
#: bundle_keys=(...))`` widens a z-code without ever naming the constructor.
#: That is not a hypothetical shape: ``scope.py`` imports ``replace`` and
#: already uses it on its sibling frozen dataclass (``_bindings_for`` ->
#: ``replace(binding, columns=...)``), so it is the nearest in-file precedent a
#: future widening would copy.
_BUNDLE_KEYS_ARG = "bundle_keys"
_BUNDLE_KEYS_POSITION = 2


def check_sheet_code_single_bundle_key(path: Path) -> list[str]:
    """Every publisher sheet code addresses at most ONE of our bundle keys.

    A ``SheetCode`` carrying two or more ``bundle_keys`` is an undeclared
    assertion that our sheet axis is FINER than the publisher's z-axis, and the
    supervisory rule evaluator has no way to honour it: ``resolve_sheet_codes``
    returns EVERY key for a scoped code, so the rule is evaluated against the
    SUM of those sheets — a figure that appears in no submitted workbook.

    The escape this closes: before PR #497, ``_C07_SHEETS`` z0008 held
    ``("corporate", "corporate_sme")``, z0009 ``("retail_other",
    "retail_qrre")`` and z0010 the three mortgage classes — our internal
    ``ExposureClass`` values rather than the Art. 112(1) classes the C 07.00
    z-axis indexes. The live EBA ERROR rule ``v4240_i`` therefore compared
    C 02.00 row 0130 against the sum of two of our sheets, and PASSED. The
    multi-key map did not merely fail to catch the wrong sheet axis: it
    CONVERTED it into a passing rule, which is why a faithful pre/post
    comparison of the whole supervisory register was identical in both states
    (27 broken / 4 uncovered / 188 vacuous either way).

    The remedy is never to widen the map. Where several internal classes belong
    to one regulatory class, the GENERATOR fans them onto one key so the sheet
    is the class TOTAL the z-axis asks for — ``templates.C07_00_SA_SHEET_MAP``
    does exactly that for ``real_estate``.

    The REVERSE shape stays legal, and must: several z-codes mapping onto one of
    our keys (``_C08_SHEETS`` z0013/z0014 -> ``retail_mortgage``) is the
    genuinely-finer Art. 147(2)(d) IRB axis, and ``resolve_sheet_codes`` already
    refuses any scope that is not CLOSED under that mapping.

    **Scope, stated honestly — this gate guards the SOURCE SHAPE, not the
    estate, and "no allowlist" is not a completeness claim.** It reads two
    shapes anywhere in a module (module scope, a builder function's body, a
    class body): a call to ``SheetCode``, and a call to ANYTHING that passes
    ``bundle_keys=``. A ``bundle_keys`` that is not a literal tuple of strings
    is itself a violation, because an invariant that cannot be read off the
    source cannot be gated here. The one shape it does not see is an import
    ALIAS constructed positionally (``SC = SheetCode``; ``SC(code, label, (a,
    b), src)``), which is not this file's idiom.

    What guards the ESTATE is limb 1 of
    ``tests/contracts/test_sheet_index_bundle_key_cardinality.py``, which reads
    the live ``SHEET_INDEX_MAPS`` at pytest time and therefore holds whatever
    syntax built it. The division is deliberate: the test guards the data, this
    gate guards the shape the data is written in, and a widened z-code has to
    get past both.

    There is no allowlist and none is owed: a code understood but with no
    analogue in our output carries an EMPTY tuple — a skip, never a zero —
    which is the only other legal cardinality.
    """
    root = path.joinpath(*_SHEET_MAP_SUBPACKAGE)
    if not root.is_dir():
        if path.name == _PACKAGE_ROOT_NAME:
            return [
                f"  {root} does not exist -- check 22 has lost its population. The "
                "sheet-index maps moved out of reporting/filing/; re-point "
                "_SHEET_MAP_SUBPACKAGE at them. A full-package run may not take the "
                "subpath skip: an unmeasured invariant reads exactly like a satisfied one."
            ]
        return []  # a genuine subpath run (arch_check.py src/rwa_calc/engine) — skip

    violations: list[str] = []
    measured = 0
    for py_file in sorted(root.rglob("*.py")):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for context, call in _iter_sheet_code_calls(tree):
            measured += 1
            violations.extend(_sheet_code_violations(py_file, context, call))

    if not measured:
        return [
            f"  no {_SHEET_CODE_CTOR}(...) / {_BUNDLE_KEYS_ARG}= call found under "
            f"{root} -- check 22 has lost its population. Re-point "
            f"_SHEET_MAP_SUBPACKAGE / {_SHEET_CODE_CTOR} at the sheet-index maps: "
            "an unmeasured invariant reads exactly like a satisfied one."
        ]
    return violations


def _iter_sheet_code_calls(tree: ast.Module) -> Iterator[tuple[str, ast.Call]]:
    """Every sheet-code construction in a module, labelled by where it is written.

    Walks the WHOLE tree rather than only top-level assignment values, because
    ``scope.py`` already derives two of its own maps inside helpers
    (``derive_variant_columns``, ``_bindings_for``) — a ``_C09_SHEETS =
    _build(...)`` is the natural next step and would otherwise be invisible.
    """
    for context, node in _labelled_nodes(tree, ""):
        if not isinstance(node, ast.Call):
            continue
        keyed = any(keyword.arg == _BUNDLE_KEYS_ARG for keyword in node.keywords)
        if _callee_name(node) == _SHEET_CODE_CTOR or keyed:
            yield context or "<module scope>", node


def _labelled_nodes(node: ast.AST, label: str) -> Iterator[tuple[str, ast.AST]]:
    """Every node under ``node``, labelled with the dotted path of enclosing names.

    The label is what puts a map name — ``_C07_SHEETS``, or
    ``_build_sheets.entries`` — into the failure message, which is the whole
    point of naming the map rather than only the line.
    """
    yield label, node
    for child in ast.iter_child_nodes(node):
        name = _binding_name(child)
        yield from _labelled_nodes(child, f"{label}.{name}" if name and label else name or label)


def _binding_name(node: ast.AST) -> str | None:
    """The name a node binds — an assignment target, or a def/class name."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    if isinstance(node, ast.Assign):
        return next((t.id for t in node.targets if isinstance(t, ast.Name)), None)
    return None


def _callee_name(call: ast.Call) -> str | None:
    """The bare name a call invokes, through an attribute access if needed."""
    func = call.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)


def _sheet_code_violations(py_file: Path, context: str, call: ast.Call) -> list[str]:
    """Reject a sheet code that addresses more than one of our bundle keys."""
    positional = (
        call.args[_BUNDLE_KEYS_POSITION]
        if _callee_name(call) == _SHEET_CODE_CTOR and len(call.args) > _BUNDLE_KEYS_POSITION
        else None
    )
    keys_node = next(
        (keyword.value for keyword in call.keywords if keyword.arg == _BUNDLE_KEYS_ARG),
        positional,
    )
    code = _sheet_code_id(call)
    keys = _literal_bundle_keys(keys_node)
    if keys is None:
        return [
            f"  {py_file}:{call.lineno}: {context} sheet code {code} does not declare "
            f"{_BUNDLE_KEYS_ARG} as a literal tuple of strings, so the one-key invariant "
            "cannot be read off the source. Keep the sheet-index maps literal -- a map "
            "assembled at runtime is checkable only by the live-map limb of "
            "tests/contracts/test_sheet_index_bundle_key_cardinality.py."
        ]
    if len(keys) <= 1:
        return []
    return [
        f"  {py_file}:{call.lineno}: {context} sheet code {code} maps to "
        f"{len(keys)} bundle keys ({', '.join(keys)}). resolve_sheet_codes returns "
        "EVERY key for a scoped code, so the rule evaluator aggregates the publisher's "
        "reference across all of them and asserts against a figure that appears in no "
        "submitted workbook -- a wrong sheet axis then reads as a PASSING rule instead "
        "of a break (PR #497: C 07.00 z0008 held corporate + corporate_sme, and the "
        "live EBA ERROR rule v4240_i passed against the sum of the two sheets). Fan "
        "the internal classes onto ONE key in the generator so the sheet is the class "
        "TOTAL the z-axis asks for, as C07_00_SA_SHEET_MAP does for real_estate; never "
        "widen the map."
    ]


def _sheet_code_id(call: ast.Call) -> str:
    """The z-code a call names, or the source of the entry it widens.

    ``replace(_C07_SHEETS[7], bundle_keys=...)`` names no code at all, so the
    expression is unparsed instead: ``<_C07_SHEETS[7]>`` sends the reader to the
    entry, where a bare ``<unknown>`` would leave them counting tuple positions.
    """
    named = (keyword.value for keyword in call.keywords if keyword.arg == "code")
    for node in [*call.args[:1], *named]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return repr(node.value)
        if isinstance(node, ast.expr):
            return f"<{ast.unparse(node)[:60]}>"
    return "<unknown>"


def _literal_bundle_keys(node: ast.AST | None) -> tuple[str, ...] | None:
    """The literal ``bundle_keys`` tuple, or ``None`` when it is not statically known."""
    if node is None:
        return None
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError):
        return None
    if not isinstance(value, (tuple, list)) or not all(isinstance(key, str) for key in value):
        return None
    return tuple(value)


# ── Check 23: the workspace member is standalone ───────────────────────────────
#: The uv workspace member that is released on its own (``rwa-filer`` on PyPI).
#: Anchored on this file rather than the working directory so the check reads
#: the same tree however it is invoked.
FILER_PACKAGE_ROOT = (
    Path(__file__).resolve().parent.parent / "packages" / "rwa-filer" / "src" / "rwa_filer"
)
#: The one import the member may never make. The dependency arrow points from
#: rwa-calc to rwa-filer; the reverse would make the "standalone" package
#: unusable without the calculator installed beside it.
_FILER_FORBIDDEN_IMPORT = "rwa_calc"
#: Call names that import a module from a STRING, so a dynamic import cannot
#: route around the statement scan.
_DYNAMIC_IMPORT_CALLS = frozenset({"import_module", "__import__"})


def check_filer_is_standalone(path: Path) -> list[str]:
    """Nothing under the rwa-filer member imports ``rwa_calc``.

    The shape of the failure this prevents: every job in this repo but one runs
    in the shared workspace environment, where ``rwa_calc`` is importable from
    anywhere. An ``rwa_filer`` module that reached back into the calculator
    would therefore pass lint, types and the whole test suite here, ship in the
    rwa-filer wheel, and raise ``ModuleNotFoundError`` for the first user who
    installed that wheel without rwa-calc. Reading the source is the only gate
    that does not depend on which environment happens to be active.

    The member is also held to the package-wide source rules that are not
    specific to rwa-calc's layering — ``from __future__ import annotations``
    (check 1), no ABC imports (check 2) and no Polars namespace registrations
    (check 14). The layering checks (3-8, 10-13, 15-22) describe rwa-calc's
    pipeline and have no meaning there.

    A missing or empty member directory is a violation rather than a skip, for
    the reason check 22 gives: an unmeasured invariant reads exactly like a
    satisfied one. Only a genuine subpath run (``arch_check.py
    src/rwa_calc/engine``) skips.
    """
    if path.name != _PACKAGE_ROOT_NAME:
        return []  # a genuine subpath run — the member is not what was asked about

    root = FILER_PACKAGE_ROOT
    modules = sorted(root.rglob("*.py")) if root.is_dir() else []
    if not modules:
        return [
            f"  {root} holds no Python module -- check 23 has lost its population. "
            "The rwa-filer workspace member moved or was emptied; re-point "
            "FILER_PACKAGE_ROOT at it."
        ]

    violations: list[str] = []
    for py_file in modules:
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            violations.append(
                f"  {py_file}: unreadable ({exc.__class__.__name__}) -- cannot be gated"
            )
            continue
        violations.extend(
            f"  {py_file}:{line}: imports {name!r} -- rwa-filer is standalone and must "
            "never import rwa_calc (the dependency points from rwa-calc to rwa-filer)"
            for line, name in _forbidden_filer_imports(tree)
        )

    violations.extend(check_future_annotations(root))
    violations.extend(check_no_abc(root))
    violations.extend(check_no_polars_namespace_registrations(root))
    return violations


def _forbidden_filer_imports(tree: ast.Module) -> Iterator[tuple[int, str]]:
    """Yield ``(line, module)`` for every way a module names ``rwa_calc`` to import it."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_forbidden_module(alias.name):
                    yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module and _is_forbidden_module(node.module):
                yield node.lineno, node.module
        elif isinstance(node, ast.Call) and _callee_name(node) in _DYNAMIC_IMPORT_CALLS:
            for arg in node.args[:1]:
                if (
                    isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                    and _is_forbidden_module(arg.value)
                ):
                    yield node.lineno, arg.value


def _is_forbidden_module(dotted: str) -> bool:
    """Whether a dotted module path is ``rwa_calc`` or anything beneath it."""
    return dotted == _FILER_FORBIDDEN_IMPORT or dotted.startswith(f"{_FILER_FORBIDDEN_IMPORT}.")


def check_watchfire_citations() -> tuple[list[str], list[str]]:
    """Run `watchfire check` via its Python API.

    Returns ``(fatal, warnings)`` where ``fatal`` blocks the gate (parse
    failures, unknown instruments, unknown articles in any instrument, and
    version mismatches) and ``warnings`` is the soft bucket (AST-walker
    ``unresolved`` cases only — citations the walker couldn't statically
    resolve, not citations that failed index lookup).

    The watchfire 0.3.0 index covers PS1/26 (4,498 PS rows) in addition to
    CRR, so PS / PRA Rulebook citations are no longer downgraded to
    warnings the way they were when the index was sparse.
    """
    try:
        from watchfire.checks import run_check
        from watchfire.config import load_config
    except ImportError as exc:
        return ([f"  watchfire not importable: {exc}"], [])

    config = load_config(Path.cwd())
    report = run_check(config)

    fatal: list[str] = []
    warnings: list[str] = []
    for r in report.results:
        location = f"  {r.file}:{r.line}: {r.function}: {r.kind}: {r.message}"
        if r.kind == "unresolved":
            warnings.append(location)
        else:
            fatal.append(location)

    return fatal, warnings


def check_pack_citations() -> tuple[list[str], list[str]]:
    """Validate every resolved-rulepack Citation via watchfire (parse + index).

    The pack-data analogue of :func:`check_watchfire_citations` (which sees only
    ``@cites`` decorators). Every rulepack entry carries a ``Citation``; after
    the Phase 5 table-move the pack is the regulatory value-home, so its
    citations must be as well-formed and index-covered as the engine's
    decorators. Returns ``(fatal, warnings)``: parse failures, unknown
    instruments and uncovered articles are fatal — except the documented
    ``PACK_CITATION_SOFT_ALLOWLIST`` (articles legitimately outside watchfire's
    bundled credit-risk index), which degrade to soft warnings.
    """
    from datetime import date

    try:
        from watchfire import parse_citation
        from watchfire.config import load_config
        from watchfire.index import covers, load_index
    except ImportError as exc:
        return ([f"  watchfire not importable: {exc}"], [])

    try:
        from rwa_calc.rulebook.audit import pack_citation_index
    except ImportError as exc:
        return ([f"  rwa_calc.rulebook.audit not importable: {exc}"], [])

    index = load_index()
    instruments = set(load_config(Path.cwd()).instruments)
    # Citations are date-invariant; any valid date resolves the same entry set.
    citations = pack_citation_index(date(2026, 1, 1))

    fatal: list[str] = []
    warnings: list[str] = []
    for citation_str, entries in citations.items():
        location = f"  rulepack {citation_str!r} (entries: {', '.join(entries)})"
        try:
            citation = parse_citation(citation_str)
        except Exception as exc:  # noqa: BLE001 — watchfire raises CitationParseError
            fatal.append(f"{location}: parse_failure: {exc}")
            continue
        if citation.instrument not in instruments:
            fatal.append(f"{location}: unknown_instrument: {citation.instrument!r}")
            continue
        if not covers(index, citation):
            reason = PACK_CITATION_SOFT_ALLOWLIST.get((citation.instrument, citation.article or ""))
            if reason is None:
                fatal.append(
                    f"{location}: unknown_article: {citation.instrument} "
                    f"{citation.article} not in the bundled index"
                )
            else:
                warnings.append(f"{location}: unknown_article (soft): {reason}")
    return fatal, warnings


def _run_checks(
    target: Path,
    checks: list[tuple[str, Callable[[Path], list[str]]]],
) -> list[tuple[str, list[str]]]:
    """Run each (name, fn) pair against `target`, returning (name, violations) for failures."""
    all_violations: list[tuple[str, list[str]]] = []
    for name, fn in checks:
        v = fn(target)
        if v:
            all_violations.append((name, v))
    return all_violations


def _print_watchfire_warnings(watchfire_warnings: list[str], leading_blank: bool) -> None:
    """Print the watchfire [WARN] block. When `leading_blank`, emit a blank line first."""
    if not watchfire_warnings:
        return
    if leading_blank:
        print()
    print(
        f"[WARN] watchfire: {len(watchfire_warnings)} soft finding(s) "
        "(PS / PRA Rulebook citations pending upstream index)"
    )
    for w in watchfire_warnings:
        print(w)


def main() -> int:
    argv = sys.argv[1:]
    update_baseline = "--update-baseline" in argv
    positional = [a for a in argv if not a.startswith("--")]
    target = Path(positional[0]) if positional else Path("src/rwa_calc")
    if not target.exists():
        print(f"Error: {target} does not exist")
        return 1

    if update_baseline:
        metrics = write_ratchet_baseline(target)
        print(f"arch_check: wrote ratchet baseline {RATCHET_BASELINE_PATH}")
        for k, v in metrics.items():
            print(f"  {k}: {v}")

    checks: list[tuple[str, Callable[[Path], list[str]]]] = [
        ("from __future__ import annotations", check_future_annotations),
        ("No ABC imports (use Protocol)", check_no_abc),
        ("No .collect().lazy() (use materialise_edge)", check_no_collect_lazy),
        ("No engine= in collect (use materialise.py)", check_no_engine_arg),
        (
            "No regulatory scalars in engine/ (use a rulepack pack)",
            check_no_regulatory_scalars_in_engine,
        ),
        (
            "No regulatory float-rate tables in engine/ (use a rulepack pack)",
            check_no_numeric_tables_in_engine,
        ),
        (
            "No validation string-enums in engine/ (use data/schemas.py)",
            check_no_validation_enums_in_engine,
        ),
        (
            "No config.is_crr/is_basel_3_1 in engine/ (use a rulepack Feature)",
            check_no_regime_bool_in_engine,
        ),
        (
            "No inline `not in schema.names()` in engine/ (use ensure_columns)",
            check_no_inline_schema_defaults,
        ),
        (
            "Engine modules declare a logger + no print()/basicConfig()",
            check_engine_logger_contract,
        ),
        (
            "Engine + data/schemas.py modules carry a `References:` docstring block",
            check_module_references,
        ),
        (
            "Architecture-debt ratchet vs scripts/arch_metrics.json",
            check_ratchet_metrics,
        ),
        (
            "Engine does not import rwa_calc.data.tables (hard ban; read the pack)",
            check_no_engine_data_tables_imports,
        ),
        (
            "Import direction points downward (contracts/engine/reporting/data/domain)",
            check_import_direction,
        ),
        (
            "No empty-LazyFrame sentinels in engine/ (optional frames are None)",
            check_no_empty_frame_sentinels,
        ),
        (
            "No Polars namespace registrations (plain typed functions + .pipe)",
            check_no_polars_namespace_registrations,
        ),
        (
            "Stage registry is literal (engine/registry.py)",
            check_registry_is_literal,
        ),
        (
            "Stage anatomy: registry fns are engine/stages/<stage>.run",
            check_stage_anatomy,
        ),
        (
            "No pure re-export shells in engine/ (delete the module, move the imports)",
            check_no_reexport_shells,
        ),
        (
            "No type=Path CLI arguments in scripts/ (pythonsecurity:S8707)",
            check_no_cli_path_arguments,
        ),
        (
            "Contracts guards are reachable from production (wire it, or delete it)",
            check_guard_reachability,
        ),
        (
            "No nested Polars window expressions in engine/ "
            "(compute the inner window as its own column)",
            check_no_nested_window_expressions,
        ),
        (
            "One bundle key per publisher sheet code (reporting/filing)",
            check_sheet_code_single_bundle_key,
        ),
        (
            "rwa-filer is standalone (never imports rwa_calc)",
            check_filer_is_standalone,
        ),
    ]

    all_violations = _run_checks(target, checks)

    watchfire_fatal, watchfire_warnings = check_watchfire_citations()
    if watchfire_fatal:
        all_violations.append(
            (
                "watchfire: malformed or unknown citations",
                watchfire_fatal,
            )
        )

    pack_fatal, pack_warnings = check_pack_citations()
    if pack_fatal:
        all_violations.append(
            (
                "rulepack: malformed or unknown pack citations",
                pack_fatal,
            )
        )
    soft_warnings = watchfire_warnings + pack_warnings

    if not all_violations:
        print("arch_check: all checks passed")
        _print_watchfire_warnings(soft_warnings, leading_blank=True)
        return 0

    print("arch_check: VIOLATIONS FOUND\n")
    for name, violations in all_violations:
        print(f"[FAIL] {name}")
        for v in violations:
            print(v)
        print()

    _print_watchfire_warnings(soft_warnings, leading_blank=False)
    if soft_warnings:
        print()

    total = sum(len(v) for _, v in all_violations)
    print(f"Total: {total} violation(s)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
