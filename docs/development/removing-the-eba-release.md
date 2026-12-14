# Removing the EBA 3.0 release

Filing a CRR return on the EBA's reporting framework 3.0 is temporary. PRA001
replaces it for reference dates from 1 January 2027, so the last return it files
is the one dated 31 December 2026. Everything that exists only for it was built
to be taken out by a list. This page is the procedure. The list itself is in
`tests/contracts/test_eba_release_removal.py`.

## When

Remove it once the 31 December 2026 return has been filed and you no longer
expect to resubmit a 2026 return. Until then a resubmission needs the release:
`rwa-filer` validates and writes a `COREP_OF_IND` or `COREP_OF_CON` return only
while release `3.0.1` is packaged.

An installed version keeps working after the removal. A firm that must resubmit
a 2026 return later can install the last `rwa-filer` version that shipped the
release.

## What is specific to the release

| Where | What |
| --- | --- |
| `packages/rwa-filer/src/rwa_filer/eba/` | The code that reads the EBA's publication: the taxonomy compiler, the translation of the EBA's validation rules into the rule book the engine runs, and the reading of the rules the EBA has switched off. Nothing that validates or files a return imports it. |
| `rwa_filer/taxonomy/data/corep_of_{ind,con}-3.0.1/`, `rwa_filer/boe/data/corep_of_{ind,con}-3.0.1.json`, `rwa_filer/boe/data/deny/3.0.1.json`, `rwa_filer/boe/data/issues/3.0.1.json` | What that code built: the two packs, the two rule books, the deny list and the (empty) issue register. |
| `rwa_filer/releases.json`, entry `3.0.1` | What makes the release resolvable. |
| `src/rwa_calc/reporting/filing/crr_eba.py` | The calculator's side: which module a CRR estate is filed on, and how its sheets map to the EBA's axis members. |
| `scripts/build_filer_eba_release.py` | The build command. |
| Tests, test builders, measurements and Arelle oracles | Listed in the test's `DELETE`. |

`tests/contracts/test_eba_release_removal.py` scans the repository for every
file that names the release, its modules or this code. Each one must be in
`DELETE` (removed outright) or `EDIT` (kept, with the change stated). The test
fails on a file that names the release and is on neither list, and on a listed
entry that no longer names it. The list is therefore complete on the day you use
it.

## Steps

Do the work on one branch. The order matters only for the two releases at the
end.

1. **Delete everything in `DELETE`.** Leave the test and this page until step 6.
2. **Remove the `3.0.1` entry from `packages/rwa-filer/src/rwa_filer/releases.json`.**
3. **Apply each `EDIT` entry.** Each states its own change. The one with code
   consequences in `rwa-filer` is `rwa_filer/taxonomy/pack.py`, which loses the
   `SOURCE_RENDERING` constant only the EBA packs carry. The one in `rwa-calc`
   is `src/rwa_calc/reporting/filing/canonical.py`: without
   `crr_eba`, `filing_target` has no return for a CRR run and raises
   `ValueError: No COREP return is filed for framework 'CRR'`, as it does for
   any framework it does not file. The callers already handle that:
   `export_filing_package` raises it, `/filing/status` answers 422 with the same
   text, and the filing page shows it as the reason there is no verdict. The
   `consolidation_basis` argument chooses nothing after this; remove it if no
   other return needs it.
4. **Re-bank the two goldens that list every packaged rule book.**

    ```bash
    uv run python packages/rwa-filer/tests/boe/test_grammar_golden.py
    uv run python packages/rwa-filer/tests/boe/test_rule_fingerprint.py
    ```

    In the fingerprint golden only the two EBA rule books' entries may go. In the
    grammar golden those entries go and the generated corpus moves, because it
    draws on every packaged cell. No Bank of England rule book entry may move in
    either. `git diff --stat` on the two files shows it.

5. **Run the gates.** The [validation gate](https://github.com/OpenAfterHours/rwa_calculator/blob/master/CLAUDE.md#validation-gate)
   in full, including `uv run pytest packages/rwa-filer -n auto --dist=loadfile`,
   both ratchets and `python scripts/check_wheel_install.py`. Neither ratchet
   measures a CRR filing, so neither baseline should move.
6. **Delete `tests/contracts/test_eba_release_removal.py` and this page**, and
   the links to this page. `uv run python scripts/check_doc_links.py --check`
   finds them.
7. **Retire plan items P2.121 to P2.123** in `IMPLEMENTATION_PLAN.md`. They track
   gaps in the CRR filing and have nothing left to fix once it is gone.
8. **Add a changelog entry to both packages**, then release `rwa-filer` first
   and `rwa-calc` after it. `python scripts/deploy.py --package all <version>`
   does both in order. See [Workspace and packages](workspace.md).

## What a dry run showed

These steps were tried on a scratch copy of the repository on 14 December 2026,
the day the release was completed. Use the result as the expected outcome.

- **After steps 1 and 2 and the `pack.py` edit**, the whole `rwa-filer` suite
  passed with no other change. The two re-banked goldens came back byte for
  byte as they were before the release was added.
- **After the `canonical.py` edit**, `ruff check` passed on the whole tree. In
  `rwa-calc`, eleven tests failed and nothing else: eight CRR filing cases in
  `tests/unit/api/test_export_filing_package.py`, two in
  `tests/integration/test_ui_app.py`, and the documentation link check for this
  page. All are on the list. The reporting acceptance suite, the oracle suite
  and the contract tests passed.
- A test that lists tracked files fails on a deleted file that is still in the
  index. Delete with `git rm`, or stage the deletions before running the tests.

## What stays

The release needed a few general capabilities in `rwa-filer`. They name no
publisher, they are tested on their own, and removing them would be a second
change with its own risk. Leave them.

| What | Where | Why it stays |
| --- | --- | --- |
| Rule-book keys `unsupported`, `gate` and `rows_where` | `rwa_filer.boe.catalogue`, `rwa_filer.boe.engine`; tests in `tests/boe/test_engine_rulebook_keys.py` | A rule book translated from any publisher's formulas can mark a rule it could not translate, say which tables must be filed for a rule to run, and restrict a rule to the rows that meet a condition. The Bank's rule books use none of them today. |
| `publisher` in `releases.json`, `shipped_releases(publisher=...)`, `release_publisher`, `DEFAULT_PUBLISHER` | `rwa_filer.release` | The checks on the Bank's own documents ask for the Bank's releases by publisher. With one publisher they select everything. |
| `applies_to` in `releases.json` | `rwa_filer.release` | A release can stop applying on a date. |
| `publisher` and `document` on a deny-list entry | `rwa_filer.boe.deny` | A report names who switched a rule off and in which document. Entries without them are the Bank's. |
| A register with no issue has no part in the issues document | `rwa_filer.boe.issues_document` | True of any release whose publisher has issued none. |
| The writer refuses a table with two open sheet dimensions | `rwa_filer.xbrl.writer` | A named refusal instead of a wrong file. No Bank table has two. |
| `formula_reach` is public | `rwa_filer.boe.formulas` | Used by the rule-book importer. Making it private again is optional. |
| The taxonomy compiler's building blocks are public names | `rwa_filer.taxonomy.compiler`, `rwa_filer.taxonomy._linkbase` | The EBA compiler shares them. They are the Bank compiler's own code, and it still uses every one. |
| The listings size the module column to the longest code | `rwa_filer.cli` | No Bank module code is long enough to need it today. |

## What does not change

The calculator still computes CRR and still generates the CRR COREP templates.
The older template-level engine still runs the EBA's rules on those templates
through `rwa_filer.rules` and `rwa_filer.validate`; its citations read
`3.0(3.0.1)`, the DPM version, and the test does not treat them as naming the
release. Remove that engine's CRR extract only when the calculator stops
computing CRR.

## Local downloads

The EBA's files are not in the repository. If you built the release, delete your
own copies: `.taxonomy/eba-3.0.1/` and any Arelle environment you kept for the
oracle comparison.
