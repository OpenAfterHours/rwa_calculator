"""
The rules the EBA has switched off — its workbook's dates, as a release deny list.

Pipeline position:
    eba.workbook (each rule's "Deactivated on" / "Reactivated on" dates)
        ->  build_deny_list  ->  ``boe/data/deny/<release>.json``
        ->  rwa_filer.validate.execution (a switched-off rule is not run
            against a return, and is reported as switched off by the EBA)

The Bank of England publishes a deny list for its own taxonomy. For the EBA's
there is no separate UK list: the Bank and the FCA run the EBA's rules as the
EBA specifies them, deactivations included, and the EBA states its
deactivations in the validation-rule workbook itself.

Key responsibilities:
- Read the workbook's own rule: a rule "to be disregarded" has a date in the
  "Deactivated" column, and one with a date in "Reactivated on" — on the sheet
  of the release in question — applies again from that release on.
- Write one entry per switched-off rule and module, dated with the workbook's
  deactivation date, naming the EBA and its workbook as the source, in the
  format ``rwa_filer.boe.deny`` already reads.

References:
- EBA validation rules workbook, "Explanation" sheet: "Validation rules to be
  disregarded are identified by the presence of a date in the 'Deactivated'
  column"; "rules may be reactivated, indicated by a date in the 'Reactivated
  On' column ... at the individual version level"
- Bank of England, regulatory reporting — banking sector: "The Bank will
  implement any validation changes that relate to EBA Taxonomy 3.0"
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from rwa_filer.boe.deny import DENY_DEACTIVATED, DenyEntry, DenyList
from rwa_filer.eba import EBA_PUBLISHER
from rwa_filer.rules.importer import EBA_SHEET

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rwa_filer.eba.workbook import WorkbookRule

# =============================================================================
# Constants
# =============================================================================

#: How a report names who switched a rule off, and where that is recorded.
DENY_PUBLISHER: Final = f"the {EBA_PUBLISHER}"
DENY_DOCUMENT: Final = f'validation rules workbook, sheet "{EBA_SHEET}"'


# =============================================================================
# Public entry points
# =============================================================================


def build_deny_list(
    rules_by_module: Mapping[str, Mapping[str, WorkbookRule]],
    *,
    release: str,
    source: Mapping[str, Any],
) -> DenyList:
    """The deny list of an EBA release: every rule its workbook switches off.

    Args:
        rules_by_module: Module code -> the workbook rows of the rules the
            module runs.
        release: The release, as ``releases.json`` names it.
        source: Where the dates came from (the workbook's file name, SHA-256,
            sheet and publication date), recorded as given.
    """
    entries = [
        DenyEntry(
            rule_id=rule.rule_id,
            module=module,
            deny_type=DENY_DEACTIVATED,
            date_applied=rule.deactivated,
            publisher=DENY_PUBLISHER,
            document=DENY_DOCUMENT,
        )
        for module, rules in sorted(rules_by_module.items())
        for rule in rules.values()
        if is_switched_off(rule)
    ]
    entries.sort(key=lambda entry: (entry.rule_id, entry.module))
    return DenyList(release=release, entries=tuple(entries), source=dict(source))


def is_switched_off(rule: WorkbookRule) -> bool:
    """Whether the workbook says the rule is to be disregarded in this release."""
    return rule.deactivated is not None and rule.reactivated is None
