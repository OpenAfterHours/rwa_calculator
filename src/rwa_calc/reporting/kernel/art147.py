"""
The Art. 147 class a leg reports under on the scope-of-use templates.

Pipeline position:
    sealed aggregator-exit ledger -> with_art147_class() -> the class-row
    predicates of C 08.07 / OF 08.07 (``corep/c08_07.py``), Pillar 3 CR6-A
    (``pillar3/cr6a.py``) and Pillar 3 CMS2 (``pillar3/cms2.py``)

Key responsibilities:
- Derive ``ART147_CLASS_COL``: the Art. 147(2) exposure class (sub)class a leg
  belongs to, in the ``ExposureClass`` vocabulary the three templates' row maps
  are keyed on.
- Route the two Standardised-Approach-only real-estate classes the loan-splitter
  emits (``residential_mortgage`` / ``commercial_mortgage``) to their OBLIGOR's
  Art. 147 class, which the classifier already derives (``exposure_class_irb``)
  and the splitter never rewrites.
- Leave every other leg on its raw ``exposure_class`` — the origination key the
  three templates used before (recorded in each module's docstring).
- Report, never guess, a real-estate leg whose obligor class is unknown.

WHY. The three templates row their figures by the Art. 147(2) classes — OF 08.07
and UKB CR6-A by the Art. 147B(1) ROLL-OUT classes, each defined as an Art. 147(2)
class or subclass — and their column 0020 / column b covers the Standardised
exposures as well as the IRB ones (PS1/26 Annex II ¶83 and column 0020; Annex
XXII UKB CR6-A ¶4 and column b; COREP Annex II §3.3.6). Art. 147 has no "secured
by real estate" class: a property-secured loan to a corporate is a corporate
exposure (CRR Art. 147(7); PS1/26 Art. 147(4A), with 147(4B)-(4D) choosing its
subclass), and a RETAIL exposure secured by RESIDENTIAL property is retail
subclass (d)(ii) (PS1/26 Art. 147(5B)). Keyed on the raw SA class, such a leg was
claimed by no row: it left every class row, and the OF 08.07 Total — the sum of
rows 0180-0250 — while staying in the book (P1.532).

FOR A NON-RETAIL OBLIGOR THE CLASS IS THE CLASSIFIER'S, NOT A NEW READING.
(A retail obligor's subclass is chosen from the security type instead: see RETAIL
OBLIGORS, BY REGIME below.) ``exposure_class_irb``
is what the classifier assigns for Art. 147 on every row, IRB or not: the entity
type's IRB class, the specialised-lending table override (Art. 147(4B) / CRR
Art. 147(8): ``sl_type`` present), the SME / retail / QRRE subtyping and the
Art. 147(5)(c) retail restoration (``engine/classify/subtypes.py::
sync_irb_exposure_class``). Reading it here keeps the scope-of-use rows on the same
Art. 147 answer the engine routed the obligor's IRB-eligible exposures on.

RETAIL OBLIGORS, BY REGIME. A retail obligor's secured leg is never QRRE (PS1/26
Art. 147(5A)(b) / CRR Art. 154(4)(b): unsecured). A residential leg is retail
secured by residential property in both regimes. A commercial leg differs: CRR's
retail rows are "secured by real estate property" (C 08.07 rows 0100 / 0110, UK
CR6-A row 4 — any immovable property), whereas PS1/26 Art. 147(5B) names
RESIDENTIAL property only, so under Basel 3.1 a commercial leg is "other retail"
(Art. 147(5C), roll-out class 147B(1)(h)).

References:
- CRR Art. 147(2), 147(7), 147(8); PS1/26 Art. 147(2), 147(4A)-(4D), 147(5A)-(5C),
  147B(1)
- COREP Annex II §3.3.6 (C 08.07); PS1/26 Annex II §3.3.10 ¶83-84 (OF 08.07)
- PS1/26 Annex XXII UKB CR6-A ¶4; PS1/26 Art. 456(1)(b) (UKB CMS2)
"""

from __future__ import annotations

import logging

import polars as pl
from watchfire import cites

from rwa_calc.domain.enums import ExposureClass

logger = logging.getLogger(__name__)

#: The derived discriminator the scope-of-use templates' class rows key on.
ART147_CLASS_COL: str = "art147_class"

#: The obligor's Art. 147 class, as the classifier sealed it.
OBLIGOR_IRB_CLASS_SOURCE: str = "exposure_class_irb"

#: The raw class the three templates keyed on before, and still do for every leg
#: outside ``SA_REAL_ESTATE_CLASSES``.
RAW_CLASS_SOURCE: str = "exposure_class"

#: The Standardised-Approach-only real-estate classes the loan-splitter emits
#: (``engine/re_split/``). No Art. 147(2) class corresponds to either.
SA_REAL_ESTATE_CLASSES: tuple[str, ...] = (
    ExposureClass.RESIDENTIAL_MORTGAGE.value,
    ExposureClass.COMMERCIAL_MORTGAGE.value,
)

#: The Art. 147(2)(d) retail subclasses an obligor can hold.
_RETAIL_OBLIGOR_CLASSES: tuple[str, ...] = (
    ExposureClass.RETAIL_MORTGAGE.value,
    ExposureClass.RETAIL_QRRE.value,
    ExposureClass.RETAIL_OTHER.value,
)


@cites("CRR Art. 147(7)")
@cites("PS1/26, paragraph 147")
@cites("PS1/26, paragraph 147B")
def with_art147_class(data: pl.DataFrame, framework: str) -> pl.DataFrame:
    """Add ``ART147_CLASS_COL`` — the Art. 147 class each leg reports under.

    A leg in one of ``SA_REAL_ESTATE_CLASSES`` takes its obligor's Art. 147 class
    (``exposure_class_irb``); a retail obligor's leg takes the retail subclass its
    security names (see the module docstring for the regime divergence). Every
    other leg keeps its raw ``exposure_class``.

    A real-estate leg whose obligor class is unknown — the carrier absent, or null
    on that leg — keeps its raw class, so it is claimed by no class row exactly as
    before, and a WARNING names the count: guessing a class would place money on
    a row the rule may not put it on. The warning fires only when such a leg
    exists, so it stays quiet on the synthetic frames that carry no class detail.

    Absent ``exposure_class``, no column is added: a tolerant ``equals`` term then
    matches nothing, which is what these templates did with no class before.
    """
    if RAW_CLASS_SOURCE not in data.columns:
        return data
    raw = pl.col(RAW_CLASS_SOURCE)
    is_real_estate_leg = raw.is_in(list(SA_REAL_ESTATE_CLASSES)).fill_null(value=False)
    if OBLIGOR_IRB_CLASS_SOURCE not in data.columns:
        _warn_unrouted(int(data.select(is_real_estate_leg.sum()).item()))
        return data.with_columns(raw.alias(ART147_CLASS_COL))
    obligor = pl.col(OBLIGOR_IRB_CLASS_SOURCE)
    commercial_retail_subclass = (
        ExposureClass.RETAIL_OTHER.value
        if framework == "BASEL_3_1"
        else ExposureClass.RETAIL_MORTGAGE.value
    )
    retail_secured_subclass = (
        pl.when(raw == ExposureClass.COMMERCIAL_MORTGAGE.value)
        .then(pl.lit(commercial_retail_subclass))
        .otherwise(pl.lit(ExposureClass.RETAIL_MORTGAGE.value))
    )
    art147_class = (
        pl.when(is_real_estate_leg & obligor.is_in(list(_RETAIL_OBLIGOR_CLASSES)))
        .then(retail_secured_subclass)
        .when(is_real_estate_leg & obligor.is_not_null())
        .then(obligor)
        .otherwise(raw)
    )
    unrouted = data.select((is_real_estate_leg & obligor.is_null()).sum()).item()
    _warn_unrouted(int(unrouted))
    return data.with_columns(art147_class.alias(ART147_CLASS_COL))


def _warn_unrouted(count: int) -> None:
    """Name the real-estate legs left on their raw class (no obligor class)."""
    if count:
        logger.warning(
            "%d SA real-estate leg(s) carry no obligor Art. 147 class (%s); they "
            "report on no class row of C 08.07 / CR6-A / CMS2",
            count,
            OBLIGOR_IRB_CLASS_SOURCE,
        )
