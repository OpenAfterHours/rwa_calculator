"""
Table-key vocabulary — which regulatory table key priced an SA row, and where.

Pipeline position:
    Declared here, bound into one ``pl.Enum`` dtype by :func:`table_key_dtype`,
    emitted beside ``risk_weight`` by the SA risk-weight ladder
    (``engine/sa/risk_weights.py`` through ``engine/sa/table_key_provenance.py``),
    carried to the aggregator exit on ``contracts/edges.py``, and read back by
    ``scripts/check_table_key_census.py``.

Key responsibilities:
- Name every SA site that prices a row off a CQS- or grade-keyed rulepack table
  (:class:`TableKeySite`), with the pack entry it reads and the column it reads
  it on.
- Give every (site, key) pair — and each site's residual, ``DEFAULT`` — one id,
  so a run-level census can say which keys the estate actually reaches.

Why the id is (site, key) and never (pack entry, key)
-----------------------------------------------------
Three traps, each measured (IMPLEMENTATION_PLAN.md P5.42):

- **The declared key is not the read column.** ``institution_rw_sovereign_derived``
  (CRR Art. 121(1) Table 5) declares ``key="cqs"`` in the pack, but the engine
  reads it on ``cp_sovereign_cqs``. A census keyed on the declared key counts a
  rated institution's own CQS 2 as reaching Table 5 CQS 2 — the exact escape
  (P1.316) this vocabulary exists to expose (`.claude/LESSONS.md` B3). Each site
  therefore names the column its branch reads (:attr:`TableKeySite.column`).
- **One table, several sites.** ``cgcb_risk_weights`` prices a rated sovereign
  on its own ``cqs``, prices an Art. 115(2)/(4) RGLA on its sovereign's
  ``cp_sovereign_cqs`` AND floors an unrated corporate on that same column
  (CRR Art. 122(2)); Table 5 prices an unrated institution
  AND an unrated non-named MDB (Art. 117(1)). A rated CQS 6 sovereign row says
  nothing about whether the Art. 122(2) site has ever seen a sovereign CQS, so
  the site is part of the id.
- **The residual is not a key.** A null sovereign CQS takes the Art. 121(2)
  100%, which equals Table 5 at CQS 3/4/5; a null SCRA grade takes Grade C's
  150%. A census keyed on the output weight could not tell them apart, so every
  site carries its own ``DEFAULT`` id and the engine never labels a residual row
  with a key it did not match.

``NOT_TABLE_KEYED`` is the one id outside the sites: the row's weight does not
depend on any instrumented table key. Either the ladder priced it on a branch
no site describes (a flat scalar, a real-estate formula, a site not yet in
scope), or a post-ladder step replaced the whole weight without reading it
(``engine/sa/table_key_provenance.py``, "What reached means here"). A null in
the column means the ladder did not run for the row at all — under CRR an IRB
row is never SA-weighted, and an equity holding is weighted by the equity
calculator in both regimes.

Why these sites and no others
-----------------------------
This is the first slice of P5.42: the SA long-term CQS tables at the base join,
the sovereign-derived tables (the Art. 115(2)/(4) RGLA-as-sovereign limb
included), the SCRA grade tables and the short-term CQS tables, in both regimes.
Keyed tables read elsewhere are NOT instrumented yet, so the census cannot see
their keys:

- the ECA/MEIP score table (Art. 137), the covered-bond unrated derivation
  (Art. 129(5)) and the Basel 3.1 SA specialised-lending table — ladder limbs,
  so a row they price reads ``NOT_TABLE_KEYED``;
- the guarantor-side tables (``engine/sa/guarantor_rw.py``) — a guaranteed
  leg's substitute weight, read after the ladder. The leg keeps the key its
  own ladder limb read (the benefit test reads that weight); the guarantor's
  key is recorded nowhere;
- the PS1/26 Art. 121(6) sovereign floor (``engine/sa/sovereign_floor.py``),
  which reads ``cgcb_risk_weights`` on ``cp_sovereign_cqs`` AFTER the ladder and
  floors an unrated institution at that cell. It is a floor, not a pricing
  site: the row keeps the key the ladder read, and the floor's own outcome is
  censused one level up, by ``scripts/check_branch_census.py``
  (``sa_risk_weight_branch_reason``);
- the real-estate limbs, which read CQS-keyed tables while every row they price
  reads ``NOT_TABLE_KEYED``: the CRR Art. 124(1)/125/126 residual
  (``engine/sa/crr_real_estate.py`` and ``engine/sa/re_residual_rw.py`` read
  ``corporate_risk_weights`` on ``cqs``), the Basel 3.1 Art. 124F/124H/124J
  weights (they read the CQS-join weight ``_cqs_risk_weight`` in
  ``engine/sa/risk_weights.py``) and the Basel 3.1 Art. 124H(3)(b)(i) corporate
  table (``build_corporate_guarantor_rw_expr("cqs", ...)`` in
  ``engine/sa/b31_risk_weight_tables.py``). No census-matrix real-estate row
  carries a rated ``cqs`` (measured 2026-11-30: every residential, commercial
  and retail mortgage row has a null ``cqs``), so these keys are an unexercised
  input domain as well as an uninstrumented one — the P1.316 escape class;
- the pre-ladder Art. 139(2) issue/issuer seniority comparison
  (``engine/sa/issuer_rating_seniority.py``), which reads the rated tables to
  choose which assessment applies, not to price the row.

Anchoring
---------
The keys are written here because ``domain`` may not import the rulebook
(arch_check check 12). ``tests/contracts/test_table_key_vocabulary.py`` holds
each site's keys to the pack entry it names, so the two cannot drift
(`.claude/LESSONS.md` B3).

References:
- IMPLEMENTATION_PLAN.md P5.42 — the input-domain census
- CRR Art. 114-122, 129, 131; PS1/26 Art. 114-122, 129 — the tables
- rwa_calc.domain.branch_reasons — the sibling vocabularies this mirrors
- .claude/LESSONS.md B3, B5, B8
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import polars as pl

#: The provenance column. Named here so the producer, the edge contract and the
#: census cannot disagree about what it is called.
SA_RW_TABLE_KEY = "sa_rw_table_key"

#: The ladder priced the row on a branch no :class:`TableKeySite` describes.
NOT_TABLE_KEYED = "not_table_keyed"

#: Suffix of a site's residual id: no key of the site's table matched.
DEFAULT_KEY = "DEFAULT"

#: The rated span of every CQS-keyed table, as the key VALUES the engine compares.
CQS_KEY_VALUES: tuple[int, ...] = (1, 2, 3, 4, 5, 6)

#: The PS1/26 Art. 121 SCRA grades, as the key VALUES ``cp_scra_grade`` carries.
SCRA_KEY_VALUES: tuple[str, ...] = ("A", "A_ENHANCED", "B", "C")


@dataclass(frozen=True, slots=True)
class TableKeySite:
    """One SA site that prices a row off a keyed rulepack table.

    Attributes:
        site: The site's name, regime-prefixed and article-led — the first half
            of every id it owns.
        pack: The rulepack the engine binds the entry from (``"crr"`` or
            ``"b31"``). Not always the regime: the Basel 3.1 ladder reads the
            CGCB, PSE, RGLA and MDB tables off the CRR pack.
        entry: The pack entry name the site reads.
        column: The column the site's branch actually reads the key on.
        key_values: The key values the site compares, in table order.
        citation: The article that defines the table at this site.
        lookup_class: For a base-join site, the ``_lookup_class`` whose rows the
            CQS table join prices; ``None`` for a ladder branch.
    """

    site: str
    pack: str
    entry: str
    column: str
    key_values: tuple[int | str, ...]
    citation: str
    lookup_class: str | None = None

    def key_id(self, value: int | str) -> str:
        """The id of one key of this site's table."""
        return f"{self.site}::{key_label(value)}"

    @property
    def default_id(self) -> str:
        """The id of this site's residual — no key matched."""
        return f"{self.site}::{DEFAULT_KEY}"

    @property
    def ids(self) -> tuple[str, ...]:
        """Every id this site owns: one per key, then its residual."""
        return (*(self.key_id(value) for value in self.key_values), self.default_id)


def key_label(value: int | str) -> str:
    """The id label of a key value: ``CQS<n>`` for a CQS, the grade itself otherwise."""
    return f"CQS{value}" if isinstance(value, int) else value


# ---------------------------------------------------------------------------
# CRR sites
# ---------------------------------------------------------------------------

CRR_ART_114_CGCB = TableKeySite(
    "crr_art114_cgcb", "crr", "cgcb_risk_weights", "cqs", CQS_KEY_VALUES,
    "CRR Art. 114(2) Table 1", lookup_class="CENTRAL_GOVT_CENTRAL_BANK",
)  # fmt: skip
CRR_ART_115_1B_RGLA_RATED = TableKeySite(
    "crr_art115_1b_rgla_rated", "crr", "rgla_risk_weights_own_rating", "cqs", CQS_KEY_VALUES,
    "CRR Art. 115(1)(b) Table 1B", lookup_class="RGLA",
)  # fmt: skip
CRR_ART_115_1A_RGLA_UNRATED = TableKeySite(
    "crr_art115_1a_rgla_unrated", "crr", "rgla_risk_weights_sovereign_derived",
    "cp_sovereign_cqs", CQS_KEY_VALUES, "CRR Art. 115(1)(a) Table 1A",
)  # fmt: skip
CRR_ART_115_2_RGLA_SOVEREIGN = TableKeySite(
    "crr_art115_2_rgla_sovereign", "crr", "cgcb_risk_weights", "cp_sovereign_cqs",
    CQS_KEY_VALUES, "CRR Art. 115(2)/(4) -> Art. 114(2) Table 1; DEFAULT is the devolved 0%",
)  # fmt: skip
CRR_ART_116_2_PSE_RATED = TableKeySite(
    "crr_art116_2_pse_rated", "crr", "pse_risk_weights_own_rating", "cqs", CQS_KEY_VALUES,
    "CRR Art. 116(2) Table 2A", lookup_class="PSE",
)  # fmt: skip
CRR_ART_116_1_PSE_UNRATED = TableKeySite(
    "crr_art116_1_pse_unrated", "crr", "pse_risk_weights_sovereign_derived",
    "cp_sovereign_cqs", CQS_KEY_VALUES, "CRR Art. 116(1) Table 2",
)  # fmt: skip
CRR_ART_117_1_MDB_RATED = TableKeySite(
    "crr_art117_1_mdb_rated", "crr", "institution_rw_crr", "cqs", CQS_KEY_VALUES,
    "CRR Art. 117(1) -> Art. 120(1) Table 3",
)  # fmt: skip
CRR_ART_117_1_MDB_UNRATED = TableKeySite(
    "crr_art117_1_mdb_unrated", "crr", "institution_rw_sovereign_derived",
    "cp_sovereign_cqs", CQS_KEY_VALUES, "CRR Art. 117(1) -> Art. 121(1) Table 5",
)  # fmt: skip
CRR_ART_120_1_INSTITUTION = TableKeySite(
    "crr_art120_1_institution", "crr", "institution_rw_crr", "cqs", CQS_KEY_VALUES,
    "CRR Art. 120(1) Table 3", lookup_class="INSTITUTION",
)  # fmt: skip
CRR_ART_120_2_INSTITUTION_SHORT_TERM = TableKeySite(
    "crr_art120_2_institution_short_term", "crr", "institution_short_term_rw_crr", "cqs",
    CQS_KEY_VALUES, "CRR Art. 120(2) Table 4",
)  # fmt: skip
CRR_ART_121_1_INSTITUTION_UNRATED = TableKeySite(
    "crr_art121_1_institution_unrated", "crr", "institution_rw_sovereign_derived",
    "cp_sovereign_cqs", CQS_KEY_VALUES, "CRR Art. 121(1) Table 5; DEFAULT is Art. 121(2)",
)  # fmt: skip
CRR_ART_122_1_CORPORATE = TableKeySite(
    "crr_art122_1_corporate", "crr", "corporate_risk_weights", "cqs", CQS_KEY_VALUES,
    "CRR Art. 122(1) Table 6", lookup_class="CORPORATE",
)  # fmt: skip
CRR_ART_122_2_CORPORATE_UNRATED = TableKeySite(
    "crr_art122_2_corporate_unrated", "crr", "cgcb_risk_weights", "cp_sovereign_cqs",
    CQS_KEY_VALUES, "CRR Art. 122(2): max(100%, the sovereign's Art. 114 weight)",
)  # fmt: skip
CRR_ART_129_4_COVERED_BOND = TableKeySite(
    "crr_art129_4_covered_bond", "crr", "covered_bond_risk_weights", "cqs", CQS_KEY_VALUES,
    "CRR Art. 129(4) Table 6A", lookup_class="COVERED_BOND",
)  # fmt: skip
CRR_ART_131_INSTITUTION_SHORT_TERM_ECAI = TableKeySite(
    "crr_art131_institution_short_term_ecai", "crr", "crr_short_term_ecai_risk_weights", "cqs",
    CQS_KEY_VALUES, "CRR Art. 131 Table 7",
)  # fmt: skip
CRR_ART_131_CORPORATE_SHORT_TERM_ECAI = TableKeySite(
    "crr_art131_corporate_short_term_ecai", "crr", "crr_short_term_ecai_risk_weights", "cqs",
    CQS_KEY_VALUES, "CRR Art. 131 Table 7",
)  # fmt: skip

# ---------------------------------------------------------------------------
# Basel 3.1 sites
# ---------------------------------------------------------------------------

B31_ART_114_CGCB = TableKeySite(
    "b31_art114_cgcb", "crr", "cgcb_risk_weights", "cqs", CQS_KEY_VALUES,
    "PS1/26 Art. 114(2) Table 1", lookup_class="CENTRAL_GOVT_CENTRAL_BANK",
)  # fmt: skip
B31_ART_115_1B_RGLA_RATED = TableKeySite(
    "b31_art115_1b_rgla_rated", "crr", "rgla_risk_weights_own_rating", "cqs", CQS_KEY_VALUES,
    "PS1/26 Art. 115(1)(b) Table 1B", lookup_class="RGLA",
)  # fmt: skip
B31_ART_115_1A_RGLA_UNRATED = TableKeySite(
    "b31_art115_1a_rgla_unrated", "crr", "rgla_risk_weights_sovereign_derived",
    "cp_sovereign_cqs", CQS_KEY_VALUES, "PS1/26 Art. 115(1)(a) Table 1A",
)  # fmt: skip
B31_ART_115_2_RGLA_SOVEREIGN = TableKeySite(
    "b31_art115_2_rgla_sovereign", "crr", "cgcb_risk_weights", "cp_sovereign_cqs",
    CQS_KEY_VALUES, "PS1/26 Art. 115(2)/(4) -> Art. 114(2) Table 1; DEFAULT is the devolved 0%",
)  # fmt: skip
B31_ART_116_2_PSE_RATED = TableKeySite(
    "b31_art116_2_pse_rated", "crr", "pse_risk_weights_own_rating", "cqs", CQS_KEY_VALUES,
    "PS1/26 Art. 116(2) Table 2A", lookup_class="PSE",
)  # fmt: skip
B31_ART_116_1_PSE_UNRATED = TableKeySite(
    "b31_art116_1_pse_unrated", "crr", "pse_risk_weights_sovereign_derived",
    "cp_sovereign_cqs", CQS_KEY_VALUES, "PS1/26 Art. 116(1) Table 2",
)  # fmt: skip
B31_ART_117_1_MDB_RATED = TableKeySite(
    "b31_art117_1_mdb_rated", "crr", "mdb_risk_weights_table_2b", "cqs", CQS_KEY_VALUES,
    "PS1/26 Art. 117(1) Table 2B", lookup_class="MDB",
)  # fmt: skip
B31_ART_120_1_INSTITUTION = TableKeySite(
    "b31_art120_1_institution", "b31", "institution_rw_b31_ecra", "cqs", CQS_KEY_VALUES,
    "PS1/26 Art. 120(1) Table 3", lookup_class="INSTITUTION",
)  # fmt: skip
B31_ART_120_2_INSTITUTION_SHORT_TERM = TableKeySite(
    "b31_art120_2_institution_short_term", "b31", "b31_ecra_short_term_risk_weights", "cqs",
    CQS_KEY_VALUES, "PS1/26 Art. 120(2)/(2A) Table 4",
)  # fmt: skip
B31_ART_120_2B_INSTITUTION_SHORT_TERM_ECAI = TableKeySite(
    "b31_art120_2b_institution_short_term_ecai", "b31", "b31_ecra_short_term_ecai_risk_weights",
    "cqs", CQS_KEY_VALUES[:5], "PS1/26 Art. 120(2B) Table 4A (CQS 4-6 share one weight)",
)  # fmt: skip
B31_ART_121_2_INSTITUTION_SCRA = TableKeySite(
    "b31_art121_2_institution_scra", "b31", "b31_scra_risk_weights", "cp_scra_grade",
    SCRA_KEY_VALUES, "PS1/26 Art. 121(2) Table 5; A_ENHANCED is Art. 121(5)",
)  # fmt: skip
B31_ART_121_3_INSTITUTION_SCRA_SHORT_TERM = TableKeySite(
    "b31_art121_3_institution_scra_short_term", "b31", "b31_scra_short_term_risk_weights",
    "cp_scra_grade", SCRA_KEY_VALUES, "PS1/26 Art. 121(3)/(4) Table 5A",
)  # fmt: skip
B31_ART_122_2_CORPORATE = TableKeySite(
    "b31_art122_2_corporate", "b31", "b31_corporate_risk_weights", "cqs", CQS_KEY_VALUES,
    "PS1/26 Art. 122(2) Table 6", lookup_class="CORPORATE",
)  # fmt: skip
B31_ART_122_3_CORPORATE_SHORT_TERM_ECAI = TableKeySite(
    "b31_art122_3_corporate_short_term_ecai", "b31", "b31_corporate_short_term_ecai_risk_weights",
    "cqs", CQS_KEY_VALUES, "PS1/26 Art. 122(3) Table 6A",
)  # fmt: skip
B31_ART_129_4_COVERED_BOND = TableKeySite(
    "b31_art129_4_covered_bond", "b31", "b31_covered_bond_risk_weights", "cqs", CQS_KEY_VALUES,
    "PS1/26 Art. 129(4) Table 7", lookup_class="COVERED_BOND",
)  # fmt: skip

#: The CQS-table join's sites per regime: the classes whose rows the join prices
#: when no earlier ladder branch claims them. CRR has no MDB site — every CRR
#: MDB row is claimed earlier (Art. 117(2) 0%, or Art. 117(1) institution
#: treatment), so the join's MDB rows are unreachable there.
CRR_BASE_JOIN_SITES: tuple[TableKeySite, ...] = (
    CRR_ART_114_CGCB,
    CRR_ART_115_1B_RGLA_RATED,
    CRR_ART_116_2_PSE_RATED,
    CRR_ART_120_1_INSTITUTION,
    CRR_ART_122_1_CORPORATE,
    CRR_ART_129_4_COVERED_BOND,
)
B31_BASE_JOIN_SITES: tuple[TableKeySite, ...] = (
    B31_ART_114_CGCB,
    B31_ART_115_1B_RGLA_RATED,
    B31_ART_116_2_PSE_RATED,
    B31_ART_117_1_MDB_RATED,
    B31_ART_120_1_INSTITUTION,
    B31_ART_122_2_CORPORATE,
    B31_ART_129_4_COVERED_BOND,
)

#: Every instrumented site, CRR first. THE registry: the vocabulary, the edge
#: dtype and the census all derive from it.
TABLE_KEY_SITES: tuple[TableKeySite, ...] = (
    CRR_ART_114_CGCB,
    CRR_ART_115_1B_RGLA_RATED,
    CRR_ART_115_1A_RGLA_UNRATED,
    CRR_ART_115_2_RGLA_SOVEREIGN,
    CRR_ART_116_2_PSE_RATED,
    CRR_ART_116_1_PSE_UNRATED,
    CRR_ART_117_1_MDB_RATED,
    CRR_ART_117_1_MDB_UNRATED,
    CRR_ART_120_1_INSTITUTION,
    CRR_ART_120_2_INSTITUTION_SHORT_TERM,
    CRR_ART_121_1_INSTITUTION_UNRATED,
    CRR_ART_122_1_CORPORATE,
    CRR_ART_122_2_CORPORATE_UNRATED,
    CRR_ART_129_4_COVERED_BOND,
    CRR_ART_131_INSTITUTION_SHORT_TERM_ECAI,
    CRR_ART_131_CORPORATE_SHORT_TERM_ECAI,
    B31_ART_114_CGCB,
    B31_ART_115_1B_RGLA_RATED,
    B31_ART_115_1A_RGLA_UNRATED,
    B31_ART_115_2_RGLA_SOVEREIGN,
    B31_ART_116_2_PSE_RATED,
    B31_ART_116_1_PSE_UNRATED,
    B31_ART_117_1_MDB_RATED,
    B31_ART_120_1_INSTITUTION,
    B31_ART_120_2_INSTITUTION_SHORT_TERM,
    B31_ART_120_2B_INSTITUTION_SHORT_TERM_ECAI,
    B31_ART_121_2_INSTITUTION_SCRA,
    B31_ART_121_3_INSTITUTION_SCRA_SHORT_TERM,
    B31_ART_122_2_CORPORATE,
    B31_ART_122_3_CORPORATE_SHORT_TERM_ECAI,
    B31_ART_129_4_COVERED_BOND,
)


def table_key_ids() -> list[str]:
    """Every id the column can carry, in category order: ``NOT_TABLE_KEYED`` first."""
    return [NOT_TABLE_KEYED, *(table_id for site in TABLE_KEY_SITES for table_id in site.ids)]


@cache
def table_key_dtype() -> pl.Enum:
    """The ``pl.Enum`` dtype of :data:`SA_RW_TABLE_KEY` — built once, shared by every caller.

    An Enum for the reason ``domain/branch_reasons.py`` gives: the census reads
    the DECLARED population off the dtype and the REACHED population off the
    data, so a key no row reaches is visible rather than merely absent.
    """
    return pl.Enum(table_key_ids())
