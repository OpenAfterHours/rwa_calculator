"""
Where a CRR estate is filed — the EBA's reporting framework 3.0, until PRA001.

Pipeline position:
    canonical.filing_target / canonical.build_canonical_return
        ->  module_for_basis / module_of_header / AXIS_MEMBERS
        ->  rwa_filer release 3.0.1 (COREP_OF_IND, COREP_OF_CON)

Key responsibilities:
- Name the taxonomy release and the reporting module a CRR return is filed on:
  the EBA's reporting framework 3.0 own-funds module of its consolidation
  basis — COREP_OF_IND for an individual return, COREP_OF_CON for a
  consolidated or sub-consolidated one. The PRA collected COREP on the EBA's
  3.0 taxonomy from 1 January 2022 until PRA001 replaces it on 1 January 2027.
- Say which member of an OPEN axis each of our sheets is, where the EBA lays a
  CRR template out on an open axis and our generator keys it by sheet.

This module is everything in the adapter that exists only because a CRR return
is filed on the EBA's taxonomy. It is temporary: the last CRR reference date is
31 December 2026. When that return and its resubmissions are behind the firm,
delete this module and the three branches of ``canonical`` that call it —
``docs/development/removing-the-eba-release.md`` is the checklist, and
``tests/contracts/test_eba_release_removal.py`` holds the list of every file
that names the release.

References:
- EBA reporting framework 3.0, taxonomy 3.0.1 (COREP_OF_IND, COREP_OF_CON)
- EBA dictionary 3.0.1, domains PL (``eba_dim:EAP``) and TA (``eba_dim:TSL``)
- docs/development/removing-the-eba-release.md
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from rwa_filer.model import ReturnHeader

# =============================================================================
# Constants
# =============================================================================

#: The taxonomy release our CRR estate is filed on: the EBA's reporting
#: framework 3.0 (the PRA's COR001 own-funds return until PRA001 replaces it on
#: 1 January 2027). Named, never left to rwa-filer's default, for the reason
#: ``canonical.FILING_TAXONOMY`` is.
CRR_FILING_TAXONOMY: Final = "3.0.1"
#: The EBA 3.0 own-funds module of each consolidation basis
#: (``ReportingBasis`` values). A sub-consolidated return is a consolidated
#: return of the sub-group.
CRR_FILING_MODULES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "individual": "COREP_OF_IND",
        "sub_consolidated": "COREP_OF_CON",
        "consolidated": "COREP_OF_CON",
    }
)

#: Where the EBA lays a CRR template out on an OPEN axis that our generator keys
#: by sheet: the member each sheet is. For a sheet-mapped template the key is the
#: published sheet code the sheet map gives; otherwise it is our sheet key.
#:
#: C 08.05 is filed on ``eba_dim:EAP``, whose seventeen members are the C 08.01
#: sheet axis in the same order and under the same labels: x755 "Total with own
#: estimates of LGD and/or conversion factors" is sheet 0001, through x771
#: "Retail - Other non-SME - with own estimates of LGD or conversion factors",
#: sheet 0017 (EBA dictionary 3.0.1, domain PL).
#:
#: C 08.06 is filed on ``eba_dim:TSL`` (domain TA): x129 project finance, x130
#: "Income-producing real estate and high volatility commercial real estate",
#: x131 object finance, x132 commodities finance. Our CRR IPRE sheet carries
#: HVCRE (``corep/c08_06_cells.py``), so it is the one member x130.
AXIS_MEMBERS: Final[Mapping[str, Mapping[str, str]]] = MappingProxyType(
    {
        "c08_05": MappingProxyType({f"{code:04d}": f"x{754 + code}" for code in range(1, 18)}),
        "c08_06": MappingProxyType(
            {
                "project_finance": "x129",
                "ipre": "x130",
                "object_finance": "x131",
                "commodities_finance": "x132",
            }
        ),
    }
)


# =============================================================================
# Public entry points
# =============================================================================


def module_for_basis(basis: str | None) -> str:
    """The module a CRR return on consolidation basis ``basis`` is filed under.

    Args:
        basis: A ``ReportingBasis`` value.

    Raises:
        ValueError: no basis was given, or it is not one a return is filed on.
    """
    if basis is None:
        raise ValueError(
            "A CRR return is filed on COREP_OF_IND or COREP_OF_CON: say whether it is "
            "individual or consolidated"
        )
    module = CRR_FILING_MODULES.get(str(basis))
    if module is None:
        raise ValueError(
            f"Unknown consolidation basis {basis!r}: expected one of "
            f"{', '.join(CRR_FILING_MODULES)}"
        )
    return module


def module_of_header(header: ReturnHeader) -> str:
    """The CRR module ``header`` names, checked against its consolidation basis.

    Raises:
        ValueError: the header's module is not one a CRR return is filed
            under, or contradicts the header's consolidation basis.
    """
    module = header.module.upper()
    modules = sorted(set(CRR_FILING_MODULES.values()))
    if module not in modules:
        raise ValueError(
            f"The CRR COREP estate is filed under {' or '.join(modules)}, not {header.module!r}"
        )
    basis = header.consolidation_basis
    expected = CRR_FILING_MODULES.get(basis) if basis is not None else None
    if expected is not None and expected != module:
        raise ValueError(f"A {basis} return is filed under {expected}, not {module}")
    return module
