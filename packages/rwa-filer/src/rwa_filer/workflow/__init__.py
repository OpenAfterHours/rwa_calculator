"""
The preparer's workflow — adjusting, recording, signing off and comparing returns.

Pipeline position:
    CanonicalReturn  ->  adjustments.apply_adjustments  ->  filing.build_filing
        ->  ledger (what was done, by whom)  ->  signoff (who approved which file)
    two returns      ->  diff.diff_returns   (what changed since the last filing)
    two returns      ->  compare.compare_returns  (why they differ; explain.py groups
                         the differences into findings)

A filing is rarely the unedited output of a system. Someone corrects a cell,
someone approves the result, and after a resubmission someone has to say what
changed. This package makes each of those a recorded act rather than an edit:

Module map:
- ``adjustments`` — cell-level overrides, each with a stated reason, applied to
  a return with the before and after kept
- ``ledger``      — an append-only, hash-chained record of adjustments, builds
  and sign-offs; any later alteration of an entry is detectable
- ``signoff``     — an approval bound to the checksum of the file approved, and
  the check that a package on disk is still the one that was signed
- ``diff``        — two versions of a return, cell by cell
- ``compare``     — a return beside a baseline: every cell categorised, the
  material differences grouped into findings, and the verdict "equivalent"
- ``explain``     — how differences become findings, and which return the
  Bank's own rules point at for each
- ``scope``       — a comparison limited to the templates named: each return
  cut down to them, and the rules that read nothing else
- ``figure_search`` — the one figure behind several breaks, found from the rules
  and tried on the engine
- ``triage``      — every break of a return in groups, by what to do about each
- ``plain_names`` — templates, cells, rules and known issues in plain words
- ``acts``        — a build, a sign-off and a verification as one call each:
  what the ledger records for each, shared by the command line and the dashboard

What this is not: access control or a digital signature. Nothing here stops a
person who can write the files from writing them; it ensures that what was
done is recorded, and that a file changed after sign-off no longer verifies.
"""

from __future__ import annotations
