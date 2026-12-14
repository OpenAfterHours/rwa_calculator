"""
The EBA reporting framework 3.0 — everything this package holds for it, in one place.

Pipeline position:
    the EBA's taxonomy packages and validation-rule workbook
        ->  eba.release_build
        ->  taxonomy/data/<module>-3.0.1/ (the packs),
            boe/data/<module>-3.0.1.json (the rule books),
            boe/data/deny/3.0.1.json (the rules the EBA has switched off)
        ->  rwa_filer.release  ->  the same reader, rule engine, writer and
            reports that serve the Bank of England's own releases

**This subpackage is temporary.** UK CRR firms file COREP own funds against
the EBA's 3.0 taxonomy until the return for 31 December 2026; from 1 January
2027 the Bank of England's own taxonomy replaces it. Nothing here is needed
once that last return, and any resubmission of one, has been filed. How to
take it out — this folder, the data it built and the handful of files outside
it that name the release — is ``docs/development/removing-the-eba-release.md``;
the list of those files is held complete by
``tests/contracts/test_eba_release_removal.py`` in the repository root.

Key responsibilities:
- Hold every module that exists ONLY because of the EBA release: the compiler
  that reads the EBA's XBRL taxonomy (``linkbase_compiler``, ``rendering``,
  ``dictionary``), the translation of the EBA's validation rules into the rule
  book the engine runs (``assertions``, ``xpath``, ``rulebook``), the reading
  of the EBA's rule workbook for the rules it has switched off (``workbook``,
  ``deactivations``), and the build that runs them all (``release_build``).
- Be imported by nothing that validates or files a return. The packaged data
  is all a run reads; these modules run on an owner's machine, when the
  release is built. What a translated rule book needs of the engine is generic
  and stays when this folder goes: the rule-book keys ``unsupported``,
  ``gate`` and ``rows_where`` (``rwa_filer.boe.catalogue``).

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
