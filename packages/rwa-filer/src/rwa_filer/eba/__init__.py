"""
The EBA reporting framework 3.0 — everything this package holds for it, in one place.

Pipeline position:
    the EBA's taxonomy packages
        ->  eba.release_build  ->  taxonomy/data/<module>-3.0.1/ (the packs)
        ->  rwa_filer.release  ->  the same reader, writer and reports that
            serve the Bank of England's own releases

UK CRR firms file COREP own funds against the EBA's 3.0 taxonomy until the
return for 31 December 2026; from 1 January 2027 the Bank of England's own
taxonomy replaces it. Nothing here is needed after the last 2026 return, and
any resubmission of one, has been filed.

Key responsibilities:
- Hold every module that exists ONLY because of the EBA release: the compiler
  that reads the EBA's XBRL taxonomy (``linkbase_compiler``, ``rendering``,
  ``dictionary``) and the build that runs it (``release_build``).
- Be imported by nothing that validates or files a return. The packaged data
  is all a run reads; these modules run on an owner's machine, when the
  release is built.

References:
- EBA Reporting Framework 3.0 (https://www.eba.europa.eu/risk-and-data-analysis/reporting-frameworks)
- Bank of England, regulatory reporting for banks: "the PRA has implemented the
  EBA Taxonomy 3.0 for firms to use from 1 January 2022"
"""

from __future__ import annotations

from typing import Final

#: The EBA release this package is for, as ``releases.json`` names it.
EBA_RELEASE: Final = "3.0.1"
#: Who published it, as ``releases.json`` names them.
EBA_PUBLISHER: Final = "European Banking Authority"

__all__ = ["EBA_PUBLISHER", "EBA_RELEASE"]
