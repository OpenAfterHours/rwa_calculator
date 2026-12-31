# Changelog

All notable changes to `rwa-filer` are recorded here. The package is versioned
and released independently of `rwa-calc`; its release tags are prefixed
`rwa-filer-v`.

## [Unreleased]

### Added
- (Next release changes will go here)

### Changed
- (Next release changes will go here)

---

## [0.1.23] - 2026-12-31

### Added
- **The dashboard starts on Home.** One page takes the place of the landing page and **Open a return**. It lists five things to do (check a return, start from a blank workbook, compare two versions, look up a rule, connect an agent), and below them the returns this version checks, or the ones open now. [Home](https://openafterhours.github.io/rwa_calculator/rwa-filer/dash/#home)
- **The details of a file are shown before it is validated.** Home reads the file you add. An XBRL file or a workbook shows the module, entity, reference date and currency it states, and any of them can be changed. A CSV or Parquet file has fields for them, and **Validate** waits until the three it needs are there. **More options** holds the rest.
- **Reporting units show as soon as a CSV or Parquet file is added.** The columns and the codes in the file are lists to choose from. A `reporting_unit` column, and a `Group` code in it, are chosen for you.
- **A sample return** to try the dashboard with: a made-up PRA001 return with three reporting units and two figures typed wrong on purpose. It is in the package, as `rwa_filer.sample.SAMPLE_PATH`.
- **A blank workbook can be downloaded from Home**, the one `rwa-filer template` writes. It needs the `excel` extra.
- **A return can be dropped anywhere on the page**, on Home and when opening a second file to compare. Only the small file button took a dropped file before. The box lights up while a file is over the page, and says why if it cannot take what was dropped: more than one file, or a kind it does not open. Choosing a file by clicking works as before, with or without JavaScript.

### Changed
- **The progress page draws the return while the rules run**, one square for each figure. The part that is lit is the share of the rules evaluated. It does not show which figures are wrong, because that is known only at the end. The page follows the work without reloading, and moves on when it ends. [While a return is validated](https://openafterhours.github.io/rwa_calculator/rwa-filer/dash/#home)
- A return that is refused keeps its uploaded file on the form, so it does not have to be chosen again.

---

## [0.1.22] - 2026-12-31

### Changed
- **A rounding difference between two templates no longer blocks a return.** Some cells of different templates are one figure in the taxonomy, and the return was blocked (`STR007`) when they differed by as little as a penny, whatever accuracy the figures were stated to. They may now differ by what their stated accuracy allows, as the regulator's own rules allow (Filing Manual rule 2.18): 1,000 for amounts in thousands, 1 for amounts in units, 0.01 for amounts in pence, nothing for exact amounts. A CSV file with no `decimals` column is taken to be in thousands, so state the accuracy (`decimals`, or `--monetary-decimals`) to hold the cells closer together. The new Warning `STR016` names each cell, the value the file holds and the difference, in `validate`, `build`, `ReturnValidation.advisories` and the dashboard. The published rules are run on the value filed. This applies to every module, CRR and Basel 3.1. [One figure in two templates](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#one-figure-in-two-templates)

---

## [0.1.21] - 2026-12-31

### Added
- **`rwa-filer ui` starts the dashboard**, with the same options as `rwa-filer dash`. It is the same word as `rwa-calc ui`, so both packages open their interface the same way. `rwa-filer dash` still works. The dashboard's page titles and the line the command prints now say `rwa-filer`.

---

## [0.1.20] - 2026-12-30

### Security
- **The dashboard needs Starlette 1.11.0 or later.** Earlier versions have a denial-of-service fault in how they read an uploaded form (CVE-2026-155725), and `rwa-filer dash` reads uploads that way. The minimum was 0.40.0, so an existing environment could keep an affected version. Upgrading `rwa-filer` now upgrades Starlette with it.

---

## [0.1.19] - 2026-12-22

A review of the package against the Bank of England's XBRL Filing Manual
(v1.0.1), the published taxonomy and the reference processor, Arelle. Every item
under Fixed is a case where a figure or a fault could reach a filed file unseen.

### Added
- **An amount in its currency of denomination is filed in that currency.** Some cells, such as the MRL003 columns for an instrument's amounts "in currency of issuance", are reported in the currency the row names (Filing Manual rule 3.1). They were written in the reporting currency, and read back as if they were in it. The unit of such a fact is now the row's own currency, and a row that names none is the new structure finding `STR013`. [Findings](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#findings)
- **Two warnings about figures that can be filed but look wrong.** `STR014`: a percentage over 1,250%, which may have been multiplied by 100. `STR015`: a cell that takes one of a list of choices holds a taxonomy member that is not on its list, which an XBRL processor refuses. Neither blocks a build. `validate` and `build` print them, `ReturnValidation.advisories` holds them, and the dashboard marks the cells and lists them under **To double-check**, with what to do about each. A reference date outside the taxonomy release (`STR011`), which the dashboard did not show, is listed there too.
- **The reader checks the Filing Manual rules it can see in a file**, and names the rule each `XBR003` breaks. New: filing indicators missing, repeated or in a context with dimensions (1.6); `xml:base`, a missing, repeated or relative `schemaRef`, a `linkbaseRef` (2.1 to 2.4); `xsi:schemaLocation`, XInclude and a standalone declaration (1.14, 1.15, 2.6); a period with a time or a duration (2.10, 2.13); other content in a scenario (2.15); a numeric fact with no `decimals` or too low an accuracy (2.17, 2.18); units and footnotes (2.21 to 2.25); more than one reporting currency (3.1). A SHOULD is a Warning. The Bank's own sample files raise no Error. [Reading an XBRL file](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#reading-an-xbrl-file)
- **The dashboard says which figure is wrong.** When several published rules that fail agree on the value one figure should have, and the return meets them all with that value in it, the breaks are listed as one figure to correct: what is reported, what the checks point to, and a form to correct it in draft. A figure is never named on the strength of one rule, or where another figure would explain the same breaks. The search runs on the return's own rules and stops at a fixed limit, and the page says when it did.
- **A map of the return.** The dashboard draws every reported sheet to its own shape, marks the cells each break read, and joins a wrong figure to the cells it disagrees with.
- **One filter for every view.** *Filter by rule or cell* finds a rule by its code or its name, and a cell by its address, its label or its value, and stays on across Fix, Templates and Map. Breaks can also be shown by what to do about them: to correct, not accepted, to look into, to double-check, rule looks wrong, to explain.
- Every published rule has a plain name, read from its own expression (`Rows add up to “Total exposures”`), beside the publisher's text. Templates, sheets and known issues have short names too.
- `rwa_filer.workflow.triage` groups the breaks of a validation by what to do about each. `rwa_filer.workflow.plain_names` holds the names.

### Changed
- **`STR012` covers every number, not only money.** A percentage stated below 4 decimals and a count below 0 are findings too (Filing Manual rule 2.18). The accuracy the rules are run with is now the one the file states: a count is written, and judged, at `decimals` 0.
- **`STR008` checks an FRN and the currency.** An FRN has six or seven digits, and a currency must be a code ISO 4217 lists, not any three letters.
- **`STR006` covers more values that cannot be filed as given:** a date that is not `YYYY-MM-DD`, a cell holding both a number and text, and text with a character no XML file can hold (it gave a file no processor could open).
- **The zip threshold is 10,000,000 bytes**, not 10 MiB, so a file between the two is zipped as the Bank requires. A zip left by an earlier build of the same name is rewritten with the new file, whether or not `--zip` is given.
- **A refused build says so when an earlier build's file is still in the folder**, naming the file, so it is not submitted for the new figures.
- The writer puts the filing indicators before the facts, as the Bank's sample files do.
- **The dashboard is laid out as Fix, Templates, Map and File.** Fix replaces the Overview and lists what is left to do, the figures to correct first. Templates replaces the Cell inspector: it lists the return's templates, leaves out rows and columns with nothing in them until asked, and shows the breaks of the cell, the sheet or the whole return beside the sheet. File replaces Build & sign off and opens with whether the return is ready and the steps left. The Break queue (now *Every rule*), Investigate, Revision review (now *Compare two returns*), Referee and the taxonomy reference are under *More*. [The dashboard guide](https://openafterhours.github.io/rwa_calculator/rwa-filer/dash/) describes each page.
- The figure a return reports in two templates is corrected in both at once.
- In a template's address, `rule=` takes the place of `focus=`. A bookmark with `focus=` opens the sheet with every break marked.
- The new layout of the dashboard changes no verdict, rule outcome, evidence file or written instance.

### Fixed
- **A decimal comma is no longer read as thousands.** In a CSV, `1234,56` was read as 123,456, `0,125` as 125 and `1,2345` as 12,345. A comma is a thousands separator only where it groups the digits in threes; any other text stays text and is `STR006`.
- **A `decimals` that is not a whole number stops the file.** `2.0`, `INF` or a typing error was ignored, and the figure was filed at the default accuracy. `INF` and `2.0` are now read, and anything else is refused, naming the rows. A column given twice under two spellings (`value` and `Value`) is refused by name.
- **An infinite or not-a-number value is reported, not dropped.**
- **Nothing entered in a workbook is dropped in silence.** A line of figures with no row code, and a number under a heading that had lost its code, were left out of the return. They are now `STR002`, named by their line or column. A formula with no saved result, as programs that write workbooks without calculating leave behind, was read as a blank or as zero; it now stops the file, naming the cells. So does a worksheet that has lost its table code or `Row` marker, which was skipped, and a sheet that understates its own extent is read whole. [The workbook](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#the-workbook)
- **A cell reported twice is no longer settled in silence.** An adjustments file made any duplicated cell in the return into one, keeping the last copy. Two spellings of one sheet (`8` and `0008`) or one member (`GB` and `eba_GA:GB`) were not seen as the same cell. `compare` could call two returns equivalent when one of them held a cell twice with different values.
- **An adjustments file is read by the same rules as a return**, so a decimal comma, a stated accuracy or a code without its zeros means the same in both.
- **`compare` matches cells by what they are, not how they are written.** The same return with codes written `10` and `0010`, or with open rows named differently, was reported as different.
- **Three PRA001 rules now give Arelle's verdict** (`boe_b0198`, `boe_b0917`, `boe_b0919`). The engine compared a number with a true/false value where the Bank's formula stops with a type error, and evaluated a joined rule from the side that is not reported. It passed `boe_b0198` where the gateway's formula gives no answer, and broke `boe_b0919` twice for a trading desk reported in one table only, where the gateway breaks it once.
- **The reader resolves each name in the scope that declares it.** A file that declares a namespace prefix again inside one context had its later facts read under the wrong namespace and reported as `XBR001`.
- **The reader refuses a file that is not UTF-8** (rule 1.4). A UTF-16 file could carry a document type past the check that refuses one. A filing indicator written `filed="0"` is now read as not filed.
- **A reason holding a line separator no longer breaks the audit ledger.** Text pasted from Word can carry one (U+2028), and the ledger then could not be read, verified or extended.

---

## [0.1.18] - 2026-12-17

### Added
- **The dashboard files a return under an FCA Firm Reference Number.** The Open and Compare forms have an **Identifier scheme** beside the entity identifier: LEI (`http://standards.iso.org/iso/17442`) or FRN (`http://www.fca.org.uk/register`), the two the Bank of England's XBRL Filing Manual allows a bank (rule 2.8). Left at its default, a fact table is filed under the LEI and a workbook or instance under the scheme it states, as before. The Overview shows the scheme beside the entity, and a built instance names the entity under it in every context. A scheme the form does not offer is refused before the file is read. The command line already took `--entity-scheme`; its help now names the FRN scheme. `rwa_filer.model` adds `FRN_SCHEME`, `ENTITY_SCHEMES` and `ReturnHeader.scheme_name`. [The dashboard](https://openafterhours.github.io/rwa_calculator/rwa-filer/dash/)
- **A return filed under a scheme the Bank of England rejects is now a structure finding.** The XBRL Filing Manual (v1.0.1, rule 2.8) accepts a bank's entity identifier under two schemes only: the LEI scheme `http://standards.iso.org/iso/17442` (also written `LEI`) and, for a firm with no LEI, the FCA register `http://www.fca.org.uk/register`. Any other spelling — `https`, a trailing slash, the register without `www` — is another scheme, and the gateway rejects the file (`inappropriateSchemeOrIdentifier`). `validate_return` and `build` used to pass it; it is now `STR008` on subject `entity_scheme`, which stops the file unless written anyway. An identifier under `LEI` is held to the LEI format as one under the URI is. `rwa_filer.model` adds `LEI_SCHEMES` and `ACCEPTED_SCHEMES`. [Findings](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#findings)

---

## [0.1.17] - 2026-12-16

### Changed
- **Write it anyway now gives a file when a structure finding stands too.** `rwa-filer build --force` and the dashboard's *Write it anyway* overrode a broken published rule only: a structure finding stopped the file whatever was chosen, and the dashboard withdrew the box while one stood. Both now write the file. It holds every fact the taxonomy can express and leaves out the rest — the cells that findings `STR001` to `STR004`, `STR006` and `STR007` name, and any cell that cannot be written for want of one of them, such as a figure in an open row whose key is among them. Nothing else about a written fact changes: each is written exactly as it would be in a return without the cells left out.
- **A file written despite a structure finding says what it left out.** `build` prints the cells, the dashboard lists them under *This file is not the whole return* (cell, finding, what it holds, why it is not in the file), the manifest records them under a new `left_out` key (present only when something was left out: `cells`, `by_finding`, and the first 500 `listed`), and the ledger's build entry counts them as `left_out`. Such a file is for looking at, not for filing: the exit code, the manifest and the sign-off form still say the return is not submittable, and the dashboard does not tell you to upload it. Where the return holds no fact the taxonomy can express, nothing is written even when asked, and the page and the command say so. A return read from an XBRL file also lists each fact of that file the reader could place in no cell (`XBR001`, `XBR002`): it never became part of the return, so the new file is short of the source by it.
- **The other structure findings leave their facts in a forced file as the return gives them.** A cell given twice with one value is written once (`STR005`); an invalid entity identifier or currency (`STR008`), filing indicator (`STR010`) or monetary accuracy (`STR012`, which used to stop a forced build) is written as stated. A reporting currency that is not a code is written into the unit with its letters and digits only (`XXX` when it has none), so the file is well-formed whatever the header holds.
- `build_filing` takes `allow_structure_findings` (default `False`). It is separate from `allow_rule_breaks`, which still overrides broken rules only, so a caller that passes `allow_rule_breaks` alone gets what it got before; each override answers for its own kind of finding. `FilingPackage.left_out` and `Instance.left_out` list the cells as `rwa_filer.xbrl.writer.LeftOut` (cell, finding code, what it holds, why). `rwa_filer.validate.structure` adds `unwritable_facts`, `position_address` and `WHY_UNWRITABLE`.

### Fixed
- **The referee no longer reports six OF 08.01 rules broken on a return that meets them.** When Arelle groups the facts a rule sums, it keys the dimensions by local name alone. The EBA's `MCB`, `MCV` and `TYH` and the Bank of England's dimensions of the same names therefore count as one, and which one Arelle keeps depends on Python's hash seed for the process. On about half of all worker processes, row 0017 of OF 08.01 (revolving loan commitments, the one row reporting an EBA `MCB` member) was summed with row 0010. Rules `b0743`, `b0746`, `b0747`, `b0750`, `b0751` and `b1040` then came out unsatisfied whatever was filed, and `rwa-filer referee` reported a disagreement the engine was right about. The worker now orders the dimensions by local name and namespace (`order_aspects`, named in every result with the other repairs). Measured on arelle-release 2.47.5; 2.48.1 has the same code. The sample oracles' `batching_artefact` was this defect too: its "batched" and "isolated" runs were two processes, not two batch sizes. [The referee](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#the-referee)

---

## [0.1.16] - 2026-12-15

### Changed
- **Build & sign off says why nothing was written, and what to do next.** After a build the page opens at its outcome rather than at the form. *Nothing was written* counts the blocking findings and links to the breaks, or — when structure findings stop the file — lists them: code, table, cells and what is wrong with each. Cells the taxonomy has link to the template grid. *Write it anyway* overrides a broken rule only, so the form offers it only when no structure finding stands, and lists the structure findings in its place when one does. [Build & sign off](https://openafterhours.github.io/rwa_calculator/rwa-filer/dash/)
- **A build that cannot be made is refused in a sentence, not in the operating system's error text.** `[Errno 13] Permission denied: ...` and the like are replaced by the folder the package was going to, what stopped it (no permission, a file open in another program, a missing drive, a full disk, a read-only file system) and what to do. A base name that is a path, a file where the folder should be, and an audit ledger that does not verify are refused before the validation runs. The page heads the reason *The package was not built* and marks the last build on record as the *Earlier build*, so its outcome is not read as the failed one's.
- **A dashboard build whose audit ledger does not verify now writes nothing.** It used to write the instance and manifest, fail to record them, and report *Not done* with the files left in the folder and no build on the page. Restore the ledger, or build under another base name or into another folder.
- **The instance writer names the cell it refuses.** Each `UnwritableReturnError` gives the cell's address, what it holds and what it takes. Two cells of one data point with different values are both named, with both values.
- An unexpected failure of dashboard work names the kind of error and says the terminal running the dashboard has the detail to report. A failure whose own text is empty is no longer drawn as no reason at all.
- `rwa_filer.validate.structure` adds `written_choice`, `unwritable_choice` and `cell_address`. The writer and the structure check read the one rule for what an enumeration cell may hold.

### Fixed
- **A build asked to write the file anyway no longer fails at its last step on a mistyped choice.** A cell that takes one of a list of choices and held free text, or a qualified name in a namespace the taxonomy does not declare, passed the structure check and was refused only by the instance writer. A return with a broken rule reaches the writer only when the file is written regardless, so the failure appeared with *Write it anyway* ticked (or `rwa-filer build --force`), as `'...' is not a member the taxonomy accepts here` with no cell named. It is now structure finding `STR006`, reported when the return is validated, with the cells, what each holds and the choices the cell takes. All 26 enumeration metrics of PRA001 are covered. A qualified name in a namespace the taxonomy declares is still written as given.
- In the dashboard, a *Write to* folder under `~name` for a user the machine does not have answered with a bare `Internal Server Error`. It is refused on the page with the reason.

---

## [0.1.15] - 2026-12-14

### Added
- **Compare chosen templates only, for a parallel run that starts with one or two.** `rwa-filer compare BASELINE CANDIDATE --templates "OF 07.00"` limits the comparison to the templates named: their cells, what each file declares about them, and the rules that read nothing else. The verdict and the exit code are for those templates (`EQUIVALENT in OF07.00.01`). The output lists the templates left out and counts the rules not run because they also read another template; `--format json` carries both under `scope`. A template is named as the return names it (`"OF 07.00"`, its filing indicator, or one of its tables), and a CRR return takes its own names (`--templates "C 07.00"`). A name the module does not have is refused with the nearest template, and so is a template neither file reports. A figure two templates share is compared in the template named, whichever cell a fact table wrote it in. From Python: `compare_returns(..., templates=[...])` and `ReturnComparison.scope` (`rwa_filer.workflow.scope`). [A parallel run on one or two templates](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#a-parallel-run-on-one-or-two-templates)
- **Revision review in the dashboard takes the same choice.** **Compare chosen templates only** lists every template either file reports. With some ticked, the heading gives the verdict for those templates, the page names what was left out, and Changed cells, Findings and Rule outcomes follow the choice. The blocking counts and Coverage stay those of each whole file. The address carries the choice (`&templates=OF07.00.01`), and **Download brief** exports the limited comparison.
- **EBA reporting framework 3.0 (release `3.0.1`) for UK CRR COREP own funds, with its validation rules.** The two modules UK CRR firms file before PRA001 replaces them on 1 January 2027 are packaged: `COREP_OF_IND` (69 tables, 1,316 rules) and `COREP_OF_CON` (71 tables, 1,343 rules), valid 1 January 2022 to 31 December 2026. `resolve_release`, `validate_return`, the instance reader and writer, `build_filing`, the reports, the dashboard and `rwa-filer validate` / `build --taxonomy 3.0.1` take them as they take PRA001. A return that meets the rules is `CLEAN` and is written with no override. Every return must report C 00.01 (accounting standard and reporting level); rules `e4428_e` and `e4431_e` fail without it. The release is temporary: it is removed after the last 2026 return has been filed, and the version that last ships it will still validate and write a 2026 resubmission. [CRR returns before 2027](https://openafterhours.github.io/rwa_calculator/rwa-filer/reference/#crr-returns-before-2027-the-eba-30-release)
- **The EBA's rules are translated from its XBRL formulas** into the rule-book format `rwa_filer.boe` runs (`rwa_filer.eba.rulebook`). Three rules could not be translated and are reported as not evaluated, with the reason: `v7299_a` and `v7482_m` on both modules, `v4023_a` on `COREP_OF_CON`. The engine's count of satisfied and unsatisfied evaluations was compared with Arelle's, rule by rule, on the EBA's own sample return for each module. All 1,314 evaluated `COREP_OF_IND` rules agree. On `COREP_OF_CON` 1,334 agree, and six existence rules on C 06.02 (`e8707_e` to `e8712_e`) give the same verdict with half Arelle's count.
- **Rules the EBA has switched off do not run.** The 115 rules of each module marked deactivated in the EBA's validation-rule workbook are the release's deny list (`rwa_filer.eba.deactivations`). A run reports each as deactivated by the European Banking Authority, and `rwa-filer rulebook deny-list --taxonomy 3.0.1` lists them.
- A rule book may mark a rule `unsupported` (kept, reported as not evaluated with the reason), give it a `gate` (the tables that must be filed for it to run) and restrict a reference to the rows that meet a condition (`rows_where`). The Bank's rule books use none of them.
- `shipped_releases(publisher=...)` and `release_publisher(version)` in `rwa_filer.release`. A `releases.json` entry may name its `publisher` (the Bank of England by default). A deny-list entry may name the `publisher` and `document` that switched its rule off.
- `rwa_filer.eba.linkbase_compiler.compile_pack_from_taxonomy` compiles a pack from an EBA taxonomy's own XBRL files (rendering linkbase, hypercubes and dictionary) rather than from a DPM database. Tables a release reuses unchanged from an earlier one are read from that release's full taxonomy (for 3.0, the 2.10 full taxonomy). Open axes are kept open, as PRA001's are.
- `rwa_filer.eba.release_build` and `scripts/build_filer_eba_release.py VERSION [--check | --measure-only]` build, check or re-measure an EBA release (packs, rule books and deny list) from the downloads under `.taxonomy/eba-<version>/`.

### Changed
- `rwa-filer taxonomy list`, `rulebook list` and `rulebook deny-list` widen the module column for a module code longer than it usually holds, so the code no longer runs into the next column.
- The known-issues document (`rulebook issues --format markdown`) leaves out a release whose register holds no issue.
- `rwa_filer.release_build.build_release` refuses a release that the Bank did not publish.
- The instance writer refuses a table with two open sheet dimensions (`UnwritableReturnError`, naming the table) instead of writing a fact without one of them. EBA table C 08.05.1.b is the only packaged table with two.

---

## [0.1.14] - 2026-12-08

### Changed
- **Cell inspector** widens the cell panel while **Review broken rules** is open, so the who-breaks-it table, each break and the rule text read without scrolling sideways. Long lines in the panel wrap instead of widening it, and the grid keeps the selected cell in view.
- **Cell inspector** uses the full width of the window, so more of a wide template's columns show at once. The other pages keep their reading width.

---

## [0.1.13] - 2026-12-07

### Added
- Add `--all-breaks` to `validate` and `build` to list each failing evaluation and its cells in the terminal without changing the verdict.
- Run `rwa-filer mcp` from a local agent client to browse a returns directory, open a file, and investigate validation findings over stdio. Use `--root` to choose the directory.
- Run `rwa-filer dash --mcp` and share a return from the file picker or Overview. A local agent can read its current draft, validation findings, rule failures and reported cells.

### Changed
- **Break queue** opens on searchable failures, **Cell inspector** on the worksheet, and **Revision review** on the verdict and changed values. Analysts can expand evidence, filters and draft controls as needed in either existing theme.
- CSV and Parquet return readers now open the exact filename selected, including names with square brackets.

---

## [0.1.12] - 2026-11-28

### Added
- Export filtered failures from the Rules tab as Markdown or Excel, including cell values, published rule text and optional reporting-unit figures.

---

## [0.1.11] - 2026-11-28

### Changed
- Templates prepares reporting unit inputs in the background and reuses completed
  controls across cell selections. A delayed loading indicator identifies the requested cell.

---

## [0.1.10] - 2026-11-27

### Added
- Choose a supplied group in a CSV or Parquet file with `--breakdown reporting_unit
  --group-code Group` or the dashboard's **Group code** field. Validation and filing
  use the group's facts. Investigate shows the contributing units' figures and text.

### Changed
- Monetary detail aggregation now refuses repeated numeric open-row identifiers.

### Fixed
- The Referee dashboard shows the completed run and its disagreements together,
  including when a worker finishes while the page is rendering.

---

## [0.1.9] - 2026-11-25

### Added
- Select **Errors only** in dashboard review filters or pass `--errors-only`
  to `rwa-filer validate` to hide warnings from the working list.

### Changed
- The CLI and dashboard zero filter now also hides warnings caused solely by a
  reported zero in a must-be-empty cell, including PRA001 rule `boe_b0430`.
- The CLI text breakdown follows the selected review filters. The JSON report
  and evidence retain all occurrences.

---

## [0.1.8] - 2026-11-25

### Changed
- Dashboard review filters now follow an open return across tabs. Warning
  materiality and zero-only error settings apply to template highlights,
  cell details and review lists. Filing verdicts and evidence use every occurrence.

---

## [0.1.7] - 2026-11-25

### Changed
- Version bump for PyPI release

---

## [0.1.6] - 2026-11-23

### Added
- **The progress line names the first structure finding before the rules run.**
  When `validate`, `build` or `dash FILE` checks a return whose structure is
  wrong, stderr says so as soon as the check returns - `Checking the structure
  against taxonomy 4.1.1: 11 finding(s); the first: [STR004] ...` - instead of
  after the whole rule run. Standard output, the report and every exit code are
  unchanged, and nothing is shown with progress off. `rwa_filer.progress.Progress`
  gains `note` (default empty).
- **`RWA_FILER_COLLECTOR=on`** keeps Python's garbage collector on for a run of
  the `rwa-filer` command (see Changed), should the new policy ever need turning
  off without a release.
- `rwa_filer.release.release_choice(...)`: the release `resolve_release` would
  use, chosen by the same rules and refused in the same words, with nothing
  loaded; and `default_release_version(module)`.
- `TaxonomyPack.derived(build)`: a value worked out from a pack, kept with that
  pack object (gone when the pack goes; not carried by `replace`, copy or pickle;
  no part of the pack's equality or `repr`).
- **Breakdown columns: trace each broken rule to the business unit, source
  system or journal that makes it.** A fact table can now give several rows per
  cell, each saying in its own columns where it came from. `rwa-filer validate`
  and `build` take `--breakdown COLUMNS`: the rows of a cell are added together
  into the figure that is validated and filed, and kept beside the return
  (`rwa_filer.readers.detail`; `open_source(..., detail=DetailSpec(...))`).
  `rwa_filer.workflow.attribution.attribute` runs each broken rule again on
  every member's rows alone and sets each member's figures beside the return's,
  so a break traces to the members that break it on their own figures. The
  members' gaps add up to the return's for a rule that is a sum or a
  difference, and what they do not account for is shown on its own. It also
  finds the breaks a total hides: a rule the return meets that a member's own
  figures break, over amounts only. `--line-ref COLUMN` names each line's own
  reference: one given twice in a cell is a line counted twice, which stops the
  file, or with `--on-repeat keep-one` is dropped where the rows agree. Several
  rows for a cell that is not an amount (a percentage, a count, text) stop the
  file. The manifest records the detail under `detail`. In the dashboard, the
  Open form takes the same options, the template grid's cell panel splits the
  picked cell by member and says who breaks each rule reading it, and a new
  **Investigate** page sets every broken rule against the members, lists the
  breaks the total hides, and drafts a note to send for each member. A return
  opened without breakdown columns can be broken down by the columns its file
  carries. Asked for nothing, a fact table is read exactly as before, and every
  existing output is unchanged.

### Changed
- **Every check runs in about half the time or less.** Cold `rwa-filer`
  commands, wall clock, best of three, measured interleaved against the code
  before this change (`scripts/rwa_filer_benchmark.py run --against merge-base`):

  | Command | Before | Now |
  |---|---|---|
  | `validate`, 2,227 facts, fact table | 1.70 s | 0.78 s |
  | `validate`, 2,227 facts, XBRL | 2.39 s | 0.85 s |
  | `validate`, 25,987 facts, fact table | 3.73 s | 1.40 s |
  | `validate`, 25,987 facts, XBRL | 5.71 s | 2.38 s |
  | `validate --evidence`, 25,987 facts | 8.83 s | 4.51 s |
  | `build`, 25,987 facts | 4.61 s | 2.16 s |
  | `compare`, 25,987 vs 7,987 facts (XBRL) | 11.68 s | 3.83 s |
  | `diff`, two XBRL instances | 2.39 s | 0.61 s |
  | `diff`, two fact tables | 0.90 s | 0.25 s |
  | `taxonomy list` | 1.21 s | 0.24 s |

  No verdict, status, count, recorded break or its order, trace, report, evidence
  byte or written XBRL byte changed: a 146-section behaviour snapshot of the old
  code over 18 returns is identical, and goldens banked from it (an engine corpus
  with open-row tables, member-less facts and QName keys; every parse of every
  packaged rule; every data point of every pack) hold. What changed: the taxonomy
  pack is built from shared pairs instead of 518,270 tuples; each rule is parsed
  once, by a faster parser; the engine builds one fact store per validation,
  works out per-rule plans once instead of per evaluation and looks each cell up
  once per place; the structure check aligns codes per axis, not per cell; the
  XBRL reader indexes the pack once; `compare` traces without the comparison log
  it never reads and explains in linear time; and the one-shot command no longer
  runs the garbage collector over data that lives to its end (below).
- **The `rwa-filer` command runs through a new process entry,
  `rwa_filer.entry:run`.** It runs the one command with Python's cyclic garbage
  collector switched off and freezes the heap before exit. A command builds
  hundreds of thousands of objects that live to its end - the taxonomy pack, the
  rule book, the return - and the collector kept re-walking them to free almost
  nothing, then walked them again at shutdown. Reading a workbook is the
  exception: openpyxl leaves cyclic garbage per sheet, so a workbook is read with
  the collector on and collected once at the end (peak memory on a 455-sheet
  workbook 326-350 MB -> 248-271 MB). `rwa-filer dash` hands the collector back
  before it starts serving. `rwa_filer.cli.main(argv)` sets no collector policy
  and leaves its caller's collector as it found it. Library code pauses the
  collector while it builds bulk reference data (a pack, an XBRL read) - for the
  whole interpreter, so other threads run uncollected for that time - and
  restores what it found.
- **The XBRL reader keeps one compact index per taxonomy pack** instead of
  rebuilding a 110 MB index of 61,428 data points on every read: 4.8 MB for
  PRA001, built once per process. A file that repeats a namespace declaration on
  every fact reads as fast as one that declares it once.
- **`rwa-filer compare` names the first of two tied rows.** Where two rows moved
  by the same amount, which one a move named depended on Python's hash seed; it
  is now the first in cell order (see Fixed).
- **The dashboard** moves on from its progress page the moment the work ends
  (it used to wait for the next one-second refresh); a page asked for during a
  re-validation waits for it instead of validating again; the first comparison
  of a pair runs behind the progress page; the browser opens as soon as the
  server answers. **Download evidence** is collected once per validation and
  served from then on; its working file is named
  `{return_id}.{token}.evidence.jsonl`, one per validation, and is kept in the
  session folder while the dashboard runs (a download may still be reading it).
- **The declared Polars floor is now 1.24.0** (it was 1.0.0; see Fixed).

### Fixed
- **`rwa-filer compare` crashed on a resubmission whose changes were all in
  templates with no sheets** (own funds, CCR, netting): a Polars `SchemaError`
  traceback, exit 1 - the same code as "the returns differ". 36 of 240 pairs of
  golden returns. They now compare; the other 204 are unchanged.
- **`compare`'s JSON could change between two runs of the same pair** (Python's
  hash seed chose between tied rows).
- **Two dashboard clicks on Download evidence could return a damaged file** with
  HTTP 200: each click rewrote the one file while the other was being sent.
- **Two validations started at once in a fresh process could crash** with a
  `KeyError` in the rule engine (two threads each parsing a rule; the dashboard
  runs each task in its own thread).
- **A fact carrying many open dimensions stalled the XBRL reader**: it tried
  every subset of them, 2^k (about a second a fact at 18). Bounded now by the most
  dimensions any data point leaves open.
- **A few facts with no member on an open axis made the rule checks quadratic in
  the countries again** (40 blank-country cells on a 200-country return:
  `validate_return` 3.2-3.6 s -> 1.4 s), and so was `compare`'s explanation step
  (12.3 s -> 0.7 s at 200 countries).
- **rwa-filer declared `polars>=1.0.0` but needed 1.24**: the structure check
  calls a `join` argument that arrived then, so an older Polars failed every
  `validate`. A CI job now runs the suite at the declared floor.
- **The Bank of England rule checks no longer slow down with the square of the
  countries a return reports.** On a PRA001 return the rules took 0.2 s with 2
  countries on OF 09.01 / OF 09.02, 12 s with 100 and 54 s with 200; they now
  take 0.8 s with 100 and 1.5 s with 200. Two loops in `rwa_filer.boe.engine`
  cost evaluations x cells. A summed reference ("row 0170 = isum of the listed
  rows", read once per column and country) scanned every cell it could ever
  read at each evaluation. And the places a rule is evaluated at were joined
  pair by pair. Each summed reference's cells are now indexed by place once per
  rule, and the places are hash-joined on the axes they share. Verdicts, counts,
  recorded breaks and traces are unchanged: identical on the 16 Basel 3.1 golden
  returns and on returns with 50, 100 and 200 countries. `validate_return`,
  `trace_return`, `rwa-filer validate` / `build`, the evidence export and the
  dashboard all gain; tracing a 200-country return goes from 118 s to 5 s. Held
  by `tests/boe/test_engine_scaling.py`.

---

## [0.1.5] - 2026-11-17

### Fixed
- **The dashboard's template grid marks every break of a rule, not only the
  first five.** A rule's result records its first `MAX_FAILURES` (5) breaks, in
  place order, and the grid marked only the cells those read. Places sort row
  first, so on a return with several sheets the five were often all row 0001:
  `boe_b0751` (OF 08.01 RWEA after adjustments = the sum of its parts) broke on
  every row of every sheet, and only row 0001 was marked. The engine still
  checked every row, and its counts were right. The dashboard now validates with
  every break recorded, so the grid marks each one and the cell panel explains
  the break that read the picked cell. The Rules page still lists the first five
  and says how many there are in all.
  `evaluate_rules`, `trace_rules`, `validate_return` and `trace_return` take a
  new `max_failures=` (default `MAX_FAILURES`; `None` records every break).
  Reports, the CLI and `rwa-calc` keep the default, so their output is unchanged.

---

## [0.1.4] - 2026-11-17

### Added
- **The Bank of England's validations deny list, per release.** The Bank changes
  how its gateway runs some rules after a taxonomy is published: it deactivates
  a rule, or downgrades it to a warning. `rwa-filer` now ships that list for each
  taxonomy release (`boe/data/deny/<release>.json`; 4.1.1 is built from the
  November 2026 workbook, 16 entries) and applies it.
  - `validate_return` (`rwa-filer validate`, `build`) applies it after the rules
    are evaluated, on the run date; `submission_date=` / `--submission-date`
    sets another date. The return's reference date never decides: the list is
    the gateway's configuration on the day of submission. An entry for the
    return's module with no date or a later date is listed and not applied; an
    entry for another module is neither applied nor listed (the report speaks of
    the return's own module only).
  - A deactivated rule is `NOT_EVALUATED` with reason `deactivated_by_publisher`.
    Like `closed_by_formula`, it is not an evaluability gap and does not count
    against template coverage. A downgraded rule keeps running, as a Warning
    (`VAL002`), and its message says so.
  - The published verdict is kept on the new `RuleResult.formula`.
    `Rule.fingerprint` does not change.
  - `compare` (`compare_returns(submission_date=...)`, `--submission-date`)
    judges both returns by the list in force. A rule switched off that day is
    not a shared break; if its published formula breaks in either return it is
    listed in `ReturnComparison.switched_off`, so the switch is never silent.
  - The referee compares Arelle with the published verdict, since Arelle runs the
    taxonomy's formulas, which still contain the deny-listed rules.
  - Every surface that lists rules says what the Bank did, with the date and the
    known-issue number: the text report, the JSON report and the evidence
    (`deny_list` and `formula` on rules, `summary.deny_list`,
    `identity.deny_list`), `rules list`, `rulebook list` (a deny-listed column),
    and the dashboard's rules, overview, reference and compare pages.
    `evidence_id` covers the entries in force, not the date or the file.
  - New `rulebook deny-list [import|check]`: imports the Bank's workbook by
    column name, matches each code to a rule of its module, reports and keeps any
    code that matches none, and joins the known-issues log for the issue number.
    One typo in the November 2026 list is resolved by a stated rule
    (`boe_b04006_1/_2` is MRL001 `boe_b4006_1/_2`, which known issue #23
    corroborates); the Bank's spelling is kept as `published_code`. `check`
    compares a packaged list with the workbook.
  - Building a release (`rwa_filer.release_build`) keeps a release's list on
    rebuild and removes it when the release is retired.
- **A register of known issues with the Bank's published rules, and a label on
  every result one explains.** `boe/data/issues/4.1.1.json` holds 40 issues
  (PI-01 to PI-40): 32 defects, 4 clarification questions and 4 the Bank has
  already acknowledged in its known-issues log. Each names its rules, pinned by
  `Rule.fingerprint` and severity, quotes the instructions and the rules with
  their PDF page; 37 of the 40 carry a worked example whose result Arelle
  2.47.5 measured against the Bank's v4.1.1 package (PI-14, PI-21 and PI-30
  have no rule effect to show, so no example).
  - **No verdict changes.** A finding inside an issue's footprint carries
    `publisher_issues` and a sentence saying what the issue is. A draft issue
    reads "identified by rwa-filer, not yet raised with the Bank of England"; a
    clarification reads "Open question with the published rule". The labels are
    in the JSON report, the text report, the evidence, the filing manifest and
    the dashboard (a chip and a callout), and outside `evidence_id`.
  - `rwa-filer rulebook issues [ISSUE] --format text|json|markdown`.
  - Library: `rwa_filer.boe.issues.issues_for(release, module, rule_id)`, which
    returns a tuple of issues (several issues can name one rule).
  - Schema: `publisher-issues-1.schema.json`. A new release gets an empty
    register and a WARNING; retiring a release removes its register.
  - The repository's `docs/rwa-filer/publisher-issues.md` is generated from the
    register and is the copy to send to the Bank.
- `ValidationRule.always_execute`, read from the Bank's extract ("Always
  execute"). `False` for every rule read from the EBA's extract, which has no
  such column: an XBRL processor does not evaluate a rule none of whose cells
  is reported. A rule read from the Bank's extract takes the Bank's flag, and
  the Bank does mark some of its restatements of EBA rules always-execute: 4 of
  the 508 it restates under the EBA's ids (`v6295_m`, `e4887_e`, `v7321_n`,
  `v7322_n`), and the six forms it splits two EBA rules into (`v6293_1_m` to
  `v6293_3_m`, `v6294_1_m` to `v6294_3_m`).
- **Validation says how far it has got.** A full PRA001 return takes tens of
  seconds to validate, nearly all of it in the published rules, and until now
  nothing showed the work was moving. `validate`, `build` and `dash FILE` now
  show on stderr which step they are on (reading the file, checking its
  structure, evaluating the rules, writing the package) and how many rules are
  done: `Evaluating the published rules: 612 of 1,441 (42%) - 8s`. In a
  terminal it is one line, rewritten in place and cleared before the result.
  Elsewhere nothing is shown unless `--progress` asks, and then it is one line
  per step and per tenth of the rules. `--no-progress` turns it off. stdout is
  unchanged, JSON included. Library: `rwa_filer.progress` (`Progress`,
  `StreamProgress`) and a `progress=` callback on `validate_return`,
  `trace_return`, `collect_evidence`, `build_filing`, `open_source`,
  `boe.engine.evaluate_rules` and `trace_rules`. The callback cannot change a
  verdict.
- **The dashboard no longer looks frozen while a return is validated.** Opening
  a return, opening it against another release, opening another version on the
  Compare page, drafting or withdrawing an override (which validates the return
  again) and building a package now run in the background. Work that ends
  within a second is answered as before. Anything slower shows a progress page:
  the steps, a bar of rules evaluated out of the total, and the time elapsed.
  The page reloads every second and moves on to the result, or to the refusal
  on the page the form came from, when the work ends. Work in progress is listed
  under **Under way** in the side navigation. Refusals the form can make on its
  own (no file, a fact table without its header, a date that is not a date, a
  build with no folder) are still answered at once. `create_app` takes
  `progress_after=` (default 1 second).
- **Choosing the taxonomy release.** `rwa-filer` can now ship several taxonomy
  releases, and a run uses one: the one `--taxonomy VERSION` names, on every
  command that reads a return (`validate`, `build`, `diff`, `compare`, `dash`,
  `template`, `referee`), or by default the release **live** for the return's
  module on the day of the run. A module with no live release uses its only
  future one; with several, the run stops and asks for a version. Status
  belongs to a module (in 4.1.1, PRA001 and PRA116 are future until 1 January
  2027; the other twelve modules are live). Library: `rwa_filer.release`
  (`resolve_release`, `Release`, `shipped_releases`, `ReleaseNotFoundError`),
  and `taxonomy=` / `today=` (or `release=`) on `validate_return`,
  `build_filing`, `write_instance`, `read_instance`, `open_source` and
  `compare_returns`. The shipped releases are listed in `releases.json`;
  those no longer shipped in `retired.json`, so naming one says which
  `rwa-filer` version last shipped it.
- **Every run says which release it used and why.** The text report (after the
  verdict and the status line), `build`, `compare` and `template` print the release, how
  it was chosen and the module's status in it, and each other shipped release
  with the option that selects it. The JSON report and the build manifest
  carry it in their `taxonomy` block (`status`, `applies_from`, `applies_to`,
  `run_date`, `chosen_by`, `shipped`, `covers_reference_date`). `taxonomy list`
  shows every shipped release's modules with their status and which one a run
  uses by default (`--module` narrows it); `--version` lists the releases. The
  dashboard shows the release in the top bar, offers a switch that opens the
  return again against another release, has a release choice on its open
  form, and lists the reference pages per release.
- **`STR011`** (Warning): the return's reference date is outside the dates the
  chosen release gives its module. Reported in `ReturnValidation.release_findings`;
  it never blocks a build.
- **Building a release from the Bank's files** (`rwa_filer.release_build`, run
  by the repository's `scripts/build_filer_release.py`): compile every module,
  package it only when the Bank's sample agrees, import every rule book, and
  `--check` that a packaged release is exactly what the files give — run on the
  4.1.1 downloads, it is byte for byte. Each release's measured numbers are
  kept beside its tests.

### Changed
- **The template-level engine's enforced population moves with the date.**
  `load_rules(framework, on=...)` reads the same packaged deny list for the BoE
  extract's release: a deactivated rule is not enforced, and a downgraded one is
  a Warning. `RuleSet.enforced` is therefore 795 BoE rules on 16 November 2026,
  not 800. `RuleSet.published_in_force` keeps the extract's own population. The
  extract's `status` field is not changed.
- JSON report schema 2.0 → 2.1 and evidence schema 1.0 → 1.1. Every new field is
  optional.
- **Breaking:** `taxonomy.pack.resolve_pack` / `select_pack` and
  `boe.catalogue.rulebook_for_module` are removed; use
  `rwa_filer.release.resolve_release`, which returns the pack and the rule book
  of one release together. `rulebook_for_module` took the first rule book by
  file name, so a second shipped release would have paired its pack with an
  older release's rules. `ReturnValidation`, `InstanceReading` and
  `SourceReading` carry the `release` (their `pack` is now read from it), and
  lookup failures raise `ReleaseNotFoundError` in place of `PackNotFoundError`.
- A reference date outside the release's dates is the `STR011` Warning. It was
  a blocking `STR008` for an XBRL file and a hard stop (`PackNotFoundError`) for
  any other input. `rwa-filer template` no longer needs `--reference-date`; given,
  it only warns when the release does not cover it.
- The 14 packaged `pack.json` files record the taxonomy package under the name the
  Bank publishes it as, `boe-banking-v411.zip`; no other part of them changed.
- The template-level engine reads the Bank's workbook by column name instead of
  position, so a column the Bank adds or moves no longer shifts a field, and
  finds its Basel 3.1 extract as the newest one packaged.

### Performance
- **Referee workers run at once.** `run_referee(jobs=...)` and `rwa-filer
  referee --jobs N` set how many Arelle workers run side by side; by default
  (`None`) as many as fit in the memory available, less 1.5 GB, at the
  per-worker cap `max_rss_gb`, and no more than one per CPU — one where
  `/proc/meminfo` cannot be read (`rwa_filer.referee.resolve_jobs`). Available
  is the kernel's `MemAvailable`, or the room under a cgroup memory limit on
  the process (a container's `--memory`, v1 or v2, on its own group or an
  ancestor) where that is less: the OOM killer enforces the limit, which
  `MemAvailable` does not see. An explicit number over that budget is run as
  asked, with one warning. Every worker keeps its own memory and
  time guard and its own Arelle configuration folder, and the results are
  merged in plan order, so a verdict, a message's order and the lost rules do
  not depend on which worker finishes first. Several instances can share one
  pool: `prepare_referee` each, then `run_referees` them all, a result each.
  An interrupt kills the workers that are running, within about half a second:
  the pool is waited on half a second at a time, as a signal delivered to
  another thread (polars keeps several) does not wake an unbounded wait. New
  `interrupt_on_sigterm()` makes SIGTERM do the same — `rwa-filer referee`
  runs inside it — since a worker runs in a session of its own and SIGTERM's
  default action would leave every running worker behind.
- **A referee worker ends as soon as its result is written.** It used to close
  the Arelle session and tear the interpreter down first, freeing a model of
  several GB object by object: about 13 seconds of a minute-long worker on
  PRA001, after the result was on disk. The result is read before the session
  would close, so it is unchanged; `worker.main` called in-process still
  closes the session.
- **A referee worker runs Arelle with Python's cyclic garbage collector off.**
  Arelle keeps nearly everything it allocates until the worker ends, so the
  collector's passes freed little: off, a PRA001 worker loads and evaluates
  about 14% faster for about 7% more peak memory (3.89 GB against 3.64 on the
  largest chunk measured), with the same verdicts. In-process callers get the
  collector back when the session ends.
- **A referee worker's result can be reused.** With `cache_dir=` on
  `run_referee` / `run_referees`, a worker's raw result is stored under a
  SHA-256 of everything it depends on — the bytes of the instance, the
  taxonomy package, the overlay's members and the filing-rule plug-in, the
  worker's settings, every distribution installed in the worker interpreter
  (`name==version`: an `arelle-release==X` install leaves lxml, regex,
  pyparsing and the rest unpinned, and a new release of any of them must
  re-run Arelle), its Python version and locale, and the referee's own code —
  and of no path. A run that
  finds the key reuses the result, byte for byte, and launches no worker
  (`ChunkStat.cached`); the merge and any comparison run as before. Only a
  worker that finished is stored, and not even one of those that left an
  assertion unanswered or logged an error-level or exception message — a
  stored result is replayed by every later run, so nothing that may not
  happen again is kept. An entry is a digest line and the raw result, written
  whole or not at all; one whose digest does not match, or that does not read
  back as a result, is recomputed.
  `referee_cache_dir` reads the folder from `RWA_FILER_REFEREE_CACHE`. The
  library default is no cache.

---

### Fixed
- **Two log lines no longer echo file content (CWE-117 log injection).** The referee
  runner logged an Arelle message code from a worker's result when it declined to
  cache that result, and a release build logged the previous issue register's open
  issue ids and release names. Both now log fixed wording and a count; the code and
  the ids stay in the files they came from.
- **`rulebook deny-list check` without `--known-issues` no longer reports a
  current list out of date.** The known-issue numbers come from the
  known-issues log alone, so a check run without it rebuilt every entry with no
  number and failed against a packaged list it matched exactly. It now compares
  everything but that join and says the numbers were not checked; with
  `--known-issues` it compares the whole file, as before
  (`is_deny_list_current(..., known_issues=False)`).
- **The publisher-issue document gives the number of rules the gateway runs.**
  `render_document` wrote the published population as the number "run on a
  PRA001 return" (1,441) next to the deny list that deactivates 7 of them. It
  now says 1,441 are published and the gateway runs 1,434 as at the deny
  list's publication date (16 November 2026).
- **A worked example's table is headed by its cells, not "facts".** One entry
  per template cell; where two cells share a data point the return holds fewer
  XBRL facts, so the heading disagreed with Arelle's fact count on 8 of the 37
  examples, and PI-35's heading with its own text ("25 facts for 28 cells").
- **Appendix A group B of the 4.1.1 register pairs each Bank rule with the EBA
  rule on its own sheet.** It used the Bank's v4.0.0 workbook's positional
  pairing, which PI-08 and PI-13 say must not be read sheet for sheet. Matched
  by table, row, column and sheet code: `boe_b0837`, `b0855`, `b0873` (sheet
  0002), `b1035`, `b1067`, `b1068` (0006), `b0859`, `b0877` (0010) and `b0882`
  (0012) restate EBA rules deactivated in 2021-2022; `b0841`, `b0863`, `b0881`
  and `b0883` restate none (`v10530_h`, `v10548_h` and `v10710_h` were never
  deactivated, and the EBA has no sheet 0020). Still 34 rules.
- **Rules the Bank has switched off at its gateway are no longer enforced.**
  Before this release, `boe_b0710`, `_1`, `_2`, `_3` (deactivated 19 October
  2026; known issue #22) and `boe_b0746` (19 October 2026; known issue #26),
  `boe_b0272` and `boe_b0274` (16 November
  2026), the PRA116 `boe_b0063_ss` family and PRA115 `boe_b1014` / `boe_b1022`
  failed returns the gateway accepts, and MRL001 `boe_b4006_1/_2` and
  `boe_b4008_1/_2` blocked where the gateway only warns. `compare` reported
  `boe_b0710` as a break in both returns.
- **A plain `sum()` or `abs()` in a rule carries no rounding allowance.** The
  engine read them as `isum()` / `iabs()`, so the summed facts kept their
  allowances and a rounded return passed where the gateway fails it. Affected:
  PRA001 `boe_b0770`, `boe_b0794`, `boe_b0820`–`boe_b0823`, `boe_b0829`; PRA116
  `boe_b0794`, `boe_b1037_ss`. Measured against Arelle on returns built with
  rounded figures (`tests/releases/4.1.1/oracles/rounding_and_default_oracle.json`).
  Plain `max` / `min` are unchanged: no published rule calls them, so Arelle
  cannot be asked.
- **OF 08.06's "all types" sheet is its own sheet.** A fact with no member on
  OF 08.06's open axis is the axis default (`eba_TA:x0`). The engine gave it no
  place, so it was added into every type's sums, and `boe_b0815` and
  `boe_b1042` failed a correct return. A failure on that sheet is reported with
  no open key, as the return reports it.
- **The template-level engine no longer fails a Bank rule where none of its cells
  is reported.** It read every unreported cell as zero, so `boe_b0778` (an
  OF 08.07 roll-out class's three shares total 1) failed every class with no
  exposure, where the shares are rightly empty. For a BoE rule that is not
  always-execute, a failing place whose cells are all unreported is now
  `NOT_EVALUATED` with reason `nothing_reported` (`SKIP_NOTHING_REPORTED`), as the
  gateway skips it (XBRL Variables 1.0 §4: a variable set whose fact variables
  have all fallen back is not evaluated); a place that holds stays `VACUOUS`.
  EBA rules read the same way, so `v09796_m`, the EBA twin of `boe_b0778`, no
  longer fails an empty C 08.07 roll-out class either.
- **A sum in a published rule adds up what the rule's formula says, not what
  its text suggests.** On a table with one row per obligor grade, securitisation
  or entity, a summed reference either adds up every row or stays on the row
  the rest of the rule is read at, and the workbook writes both the same way.
  `rwa_filer.boe` always added up every row, so `boe_b0760`-`boe_b0763` on
  OF 08.02 (each grade's total outflow, exposure after CRM, expected loss after
  PMAs and RWEA after adjustments against its own parts) failed every grade of
  every sheet with more than one grade, where the Bank's gateway passes them.
  The same misreading hit `v7372_m`-`v7377_m` (C 14.01 against C 14.00, per
  securitisation), `v11871_m` (C 06.02, per entity), their SDDT twins
  `boe_b0117_ss`-`boe_b0122_ss` and `v11871_m`, and MREL's `boe_b4101` and
  `boe_b4102` (BR 01.00, per instrument). On OF 08.06, which is filed once per
  type of specialised lending, the opposite: `boe_b0816`-`boe_b0822` and
  `boe_b1043` add up every type, and were read one type at a time. 28 rules in
  all. The packaged rule books now record, for each summed variable of each
  rule's XBRL formula, the dimensions it covers (`spans`, read by
  `rulebook import --taxonomy-package`; `Rule.spans_by_variable`), and the
  engine reads the sum from that. A rule book built without the taxonomy
  package is read from the text, as before. On returns built to have several
  rows, the engine and Arelle now agree on all 28; before, they disagreed on
  all 28 (`tests/releases/4.1.1/oracles/summed_references_oracle.json`).

## [0.1.3] - 2026-11-15

### Added
- **Evidence export**: `rwa-filer validate --evidence FILE` (and `build
  --evidence FILE`) writes everything a validation executed as JSON Lines
  (`.jsonl`, or `.jsonl.gz`), schema `rwa-filer/evidence` 1.0. It holds every
  enforced rule, passes included; every evaluation, satisfied or not,
  uncapped; and every comparison each evaluation executed, with both
  operands' values and rounding allowances, the difference, the tolerance the
  `i` prefix allowed, the excess beyond it, and the branch of the rule it was
  in. It also holds every reported cell read, once, with the `decimals` it was
  compared at and where that came from (stated by the fact, the run's
  accuracy, or an integer's unit), and every cell read at its default. It is
  written from the same evaluation pass as the verdict. A trailer digest over
  every line makes a cut or altered file detectable, and without a creation
  time (`--no-timestamp`) the same inputs give the same bytes. Library:
  `rwa_filer.evidence.collect_evidence`, `write_evidence`, `read_evidence`.
- **Evidence identity**: the validation report and the evidence header carry an
  `identity` block. It holds SHA-256 digests of the facts and header
  (independent of row order and file format), the source file, the taxonomy
  pack's files and the rule book (with the Bank's workbook and formula-package
  digests it was built from), plus the accuracy in effect and the generator
  version. `evidence_id` is one digest over the inputs. Each rule carries a
  `rule_sha256`, so a changed formula under an unchanged code shows.
- **Validation status**: `ReturnValidation.status` is `CLEAN`, `INCOMPLETE` or
  `BLOCKED`. `ReturnValidation.completeness` names each cause of an incomplete
  check (`no_rulebook`, `rules_unsupported`, `rules_table_not_in_taxonomy`,
  `linked_templates_missing`, `coverage_shortfall`) with every rule and template
  it covers. The text summary states it on its second line, the JSON gives
  `status` and `completeness`, and the dashboard overview shows it.
  `validate --require-complete` exits `3` on an incomplete check.
- `VAL005` (Warning): enforced rules the engine could not evaluate (one it does
  not implement, or one reading a table the taxonomy pack lacks).
- `Finding.positions`: every fact a structure (`STR…`) or reading (`XBR…`)
  finding is about, uncapped, each with what it holds and, where it differs
  fact by fact, what is wrong with it. Messages still quote the first five; the
  report gives `positions_total`, the evidence lists them all.
- `validate --monetary-decimals N --percentage-decimals N`, the options `build`
  takes, from one definition. A rule on the rounding boundary can hold at
  thousands and break at units, and `validate` could not be told which.
- JSON Schemas for the validation report and the evidence, in the package:
  `rwa_filer.schemas.load_schema`.
- `build --evidence` records the evidence file's checksum and `evidence_id` in
  the manifest, so a sign-off covers it. The manifest also gains `identity`,
  `validation.status` and `validation.completeness`. The dashboard offers the
  evidence for an opened return as **Download evidence**.

### Changed
- `rwa-filer dash`, Templates: the selected-cell panel now explains each broken
  rule where it stands, instead of only linking to the Rules page. Every rule
  carries the publisher's description, and **Read the rule** expands it in
  place: how many evaluations broke, the break that read this cell with the
  value of each cell it read (each a link to that cell on the grid, this one
  outlined), and the expression and scope as the Bank's workbook states them.
  The panel widens while a rule is open; a rule opened on one cell stays open
  on the next within the tab. The rule focused with **Show only this rule's
  cells** opens expanded. The link to the Rules page is kept. Library:
  `dash.grid.CellDetail.rules` (`CellRule`), `dash.views.rule_detail`.
- **The validation report's `rules` lists every enforced rule, passes included**
  (it listed only the rules that did not pass), each with `rule_sha256`,
  `evaluations`, `tables` and, for each kept failure, its cell `addresses`. The
  report declares `"schema": {"name": "rwa-filer/validation-report", "version":
  "2.0"}`. Code that read `rules` as "the rules that did not pass" must filter on
  `status`.
- **A module no rule book covers is no longer reported as clean.**
  `validate_return` returned `submittable` with only the structure checked, and
  logged a warning. It now raises `VAL003` with subject `no_rulebook` (Error),
  as it does when no rule runs. Every packaged taxonomy pack has a packaged rule
  book, so this changes nothing for a packaged module; it affects a caller that
  passes its own pack.
- `rwa-filer dash` — every page of a return now shows it as a build would file
  it now: the Overview, the Rules, the template grid's marks, the Build & sign
  off page and the top-bar verdict are all worked out with the drafted
  overrides applied. Before this, they kept showing the validation from when
  the file was opened, so an override that cleared a break left it showing
  everywhere except one button's preview. A banner says how many overrides are
  applied and how many blocking findings the return had as opened. The return
  is re-validated once per change to its overrides (`Workspace.working`,
  `WorkingReturn`). Compare still compares the files as they were opened, and
  now says so while overrides are drafted.
- `rwa-filer dash` — Build & sign off says what the drafted overrides change
  without being asked: the blocking findings and rule breaks before and after,
  then each rule they fix, each they newly break, and each broken rule they
  stopped from running. A rule whose figures were taken out does not run, so
  it is listed as no longer run, never as fixed. The *Check the return with
  these overrides* button is gone. The *write it anyway* option is offered
  only while the return, with its overrides, is still blocked.

---

## [0.1.2] - 2026-11-14

### Added
- `rwa-filer compare BASELINE CANDIDATE`: a return beside the one another
  system produced, or beside the filing it replaces, and why they differ.
  Every cell goes into one category: the same, within the rounding the files
  state, a zero against a blank, in a template only one reports, or material.
  The material differences are grouped into findings, each saying which return
  the Bank's own rules point at, checked place by place in both files. A
  finding is one of: differences that move together (with the row a figure
  moved between, and the change that move implies where the rows are rates);
  a cell that does not equal what a rule says it must, split into what its
  components explain and what is in the cell alone; a column only one return
  fills; zeros where the Bank expects nothing; or a rule that breaks in one
  file only. Every material cell is in exactly one finding. Facts the reader
  could not place are listed, never dropped. Exit `0` only when the two are
  equivalent. `--tolerance` for sources that state no accuracy;
  `--format json`. Library: `workflow.compare.compare_returns`,
  `ReturnComparison`; `workflow.explain`.
- `boe.engine.trace_rules` and `Evaluation` / `RuleTrace`: `evaluate_rules`'s
  results with every evaluation behind them: where it was made, whether it
  held, the comparison at the top of the rule, and the cells and number each
  side of it read, uncapped. `Failure.addresses` now comes from the same code.
- `VAL004` (Warning) — a template the return leaves out that enforced rules
  check a reported template against: OF 09.02 for a return holding OF 08.01
  without it, say. A rule runs only when every template it reads is filed, so
  those rules were switched off rather than failed, here and at the gateway, and
  the return would be accepted without the template's figures. One finding per
  missing template, naming the rules and the reported templates they read; a
  template declared not filed is not named. Shown on `rwa-filer validate`'s
  summary line, in the JSON report (`summary.templates_missing`, also
  `RuleReport.templates_missing`), and on the dashboard overview as **Linked
  templates not in this return**.

### Changed
- `rwa-filer dash` — Compare now opens with the comparison's findings, each
  with what it points at, its rules and a link to its cells, and the cell list
  filters by category and by finding. The comparison is worked out once per
  pair per session.

---

## [0.1.1] - 2026-11-14

### Added
- `rwa-filer dash` — a local web dashboard (`uvx rwa-filer@latest dash return.xbrl`).
  Open a return from a file or a path; see whether anything blocks submission
  with the counts behind the verdict, including how many rules ran and why the
  rest did not; filter and search the rules, each with its expression and the
  cells it read; and see any table of the return on its template grid, laid out
  from the taxonomy pack, with cells the sheet does not accept hatched and every
  cell a broken rule read outlined. Listens on `127.0.0.1` only — there is no
  option to listen on a network, which plain HTTP would expose — and answers
  only the browser holding the session token the command prints. Dark by
  default, with a light theme. Guide: `docs/rwa-filer/dash.md`.
- `rwa-filer dash` — Build & sign off: draft cell overrides from the template
  grid, each with its reason and checked as a batch when it is made; see the
  return validated with them; build the package with the options
  `rwa-filer build` takes (byte-identical to the command's build); sign it off
  and verify it; follow the audit ledger; download the files the build wrote.
- `rwa-filer dash` — Compare: this return beside another version, cell by cell
  (`rwa-filer diff`'s counts) and rule by rule (fixed, newly broken, blocking
  findings before and after). Referee: Arelle's verdict on an instance the
  return has, run in the background with its progress shown, set beside the
  native engine's rule by rule. Taxonomies & rules: every packaged pack and rule
  book, each module's tables, and its enforced rules, searchable.
- `referee.report.verdict_line` (was private): the run's verdict in one line.
- `workflow.acts` — `record_build`, `record_signoff`, `verify_filing`: the
  build, sign-off and verify bookkeeping, shared by the command line and the
  dashboard so the two cannot record the same act differently.
- `workflow.signoff.check_signoff`: the sign-off preconditions, without
  recording anything.
- `boe.engine.CellAddress` and `Failure.addresses`: each failing evaluation now
  records where the cells it read are (table, sheet, open-axis key, row,
  column), up to `MAX_ADDRESSES`, and whether each was reported or read at its
  default. `Failure.cells` still describes them in words.
- `readers.open_source` and `readers.HeaderFields`: read a file the way
  `rwa-filer validate` does — check it exists and is supported, require a
  header for a fact table, apply any header field given over the file's own.
  The command line and the dashboard share it.
- `rwa_filer.extras.MissingExtraError`, raised by everything that opens a
  workbook when openpyxl (the `excel` extra) is not installed. It is a
  `ModuleNotFoundError`, so code that catches that keeps working.

### Fixed
- A command that needs the `excel` extra, run without it, now prints one line
  on stderr and exits 1, as any other refusal does. Before, it ended in a
  Python traceback with the useful message on its last line. This covers
  `validate`, `build` and `diff` given an `.xlsx`, `template`,
  `taxonomy compile`, `rulebook import` / `check` and `rules import` / `check`.
  The message is now the same wherever a workbook is opened.
  `rulebook import` / `check` used to fail with Python's bare
  `No module named 'openpyxl'`, and `taxonomy compile` still gave
  `pip install`. Each one now names the command to run:
  `uvx "rwa-filer[excel]@latest" <command> ...`, or
  `uv add "rwa-filer[excel]"` in a project.
- **`taxonomy compile`, `rules import` / `check` and `rulebook import` / `check`
  report an input they refuse in one line, not a traceback.** Each now ends as
  every other refusal does: one `rwa-filer: ...` line on stderr saying what is
  wrong with which file, and exit 1.
  - `taxonomy compile` given a `--module` that the workbook's Table of Contents
    does not list, or that the taxonomy package has no entry point for, names
    the module.
  - Given a `--dictionary` that is not a DPM dictionary, it names the sheets
    that are missing.
  - `rules import` / `check` given a workbook that is not laid out as the
    `--publisher`'s rule workbook used to fail with `KeyError`, `StopIteration`
    or `IndexError`. That covers another publisher's workbook, an empty rule
    sheet, or one narrower than the columns a rule is read from. It now names
    the sheet it looked for and what it found there.
  - `rulebook import` / `check` given a workbook whose data sheet is empty now
    report the required columns it lacks.
- A file that is not what the command reads now ends in one line on stderr
  that names it, and exit 1:
  `rwa-filer: annotated.xlsx is not a readable .xlsx workbook`. Before,
  `validate`, `build` and `diff` given such an `.xlsx`, `rules import` /
  `check`, `rulebook import` / `check` and `taxonomy compile` ended in a
  traceback: `zipfile.BadZipFile: File is not a zip file` for a file that is
  not a zip, `InvalidFileException` for a `.csv`, `KeyError` for a zip that
  holds no workbook. The same now holds for a `--taxonomy` or
  `--taxonomy-package` that is not a zip, and for a taxonomy package with a
  linkbase that is not well-formed XML. `taxonomy compile` takes three
  inputs, and the message is what says which one is wrong. Called as a
  library, `read_workbook`, `compile_pack`, `boe.importer.import_workbook` and
  `rules.importer.extract` raise a `ValueError` naming the file in place of
  those exceptions.
- An output option naming a path that writing would certainly fail on is
  refused in one line before the command does any work, and the file in the
  way is left alone. That is an existing file where a directory is written
  (`build`, `taxonomy compile` and `rulebook import --out`), a directory where
  a file is (`template` and `rules import --out`, `validate --report`,
  `build --ledger`), or a path beneath a file. Before, it ended in
  `FileExistsError` or `IsADirectoryError`, for `taxonomy compile` only once
  the whole compile had run.
- `rwa-filer signoff` recorded a sign-off entry in the audit ledger before
  checking that the sign-off would be given, so a refused sign-off (for
  example, a not-submittable package without `--acknowledge-findings`) left
  the ledger claiming an approval that never happened. The checks now run
  first, and a refused sign-off records nothing.

### Changed
- Starlette, uvicorn, Jinja2 and python-multipart are now dependencies, for the
  dashboard. They are required rather than an extra so that `uvx rwa-filer dash`
  works as typed; nothing outside `rwa_filer.dash` imports them.
- The README runs the command with `uvx rwa-filer@latest`, in place of
  `pip install rwa-filer`. `@latest` makes each run check PyPI and use the
  newest release, so a return is checked with the newest rules and taxonomy
  without anyone having to notice that a release came out; a bare
  `uvx rwa-filer` can keep running an older copy, including one installed with
  `uv tool install`. Each example names the extra it needs
  (`uvx "rwa-filer[excel]@latest" template ...`). `uv add rwa-filer` remains for
  use as a library, and `uv tool install rwa-filer` (with `uv tool upgrade`) for
  a machine that has to run it offline.
- The messages shown when the `excel` or `arelle` extra is missing give the uv
  commands (`uvx "rwa-filer[excel]@latest" ...`, or `uv add "rwa-filer[excel]"`
  in a project) in place of `pip install`, which has no lasting environment to
  install into when the command was run with `uvx`.
- The package metadata now carries a `Documentation` link, so the PyPI page
  points to the rwa-filer docs
  (<https://openafterhours.github.io/rwa_calculator/rwa-filer/>), and the README
  links to them too.

---

## [0.1.0] - 2026-11-14

### Added
- Package scaffold: the `rwa_filer` import package, the `rwa-filer` command
  (`--version`, `--help`) and an isolated test suite that runs with `rwa-calc`
  absent.
- `rwa_filer.rules` — the published supervisory validation rules as package
  data (EBA DPM 3.0(3.0.1) for CRR: 1,011 rules, 741 enforced; BoE
  banking_reporting v4.1.1 for Basel 3.1: 816 rules, 800 enforced), normalised
  onto one `ValidationRule` shape by `load_rules(framework)`.
- `rwa_filer.validate` — the rule engine, moved here unchanged from
  `rwa_calc.reporting.validations`. `TemplateIndex` is the one shape a return is
  read through (frames, table bindings and sheet-code maps, all supplied by the
  source of the figures); `evaluate_index` returns one outcome per enforced rule
  (`PASS` / `FAIL` / `VACUOUS` / `NOT_EVALUATED`) and `check_index` returns
  `Finding` records: `VAL001` (Error-severity rule broken), `VAL002`
  (Warning-severity) and `VAL003` (coverage insufficient, so an empty result is
  never mistaken for a clean one).
- `rwa_filer.rules.importer` and the `rwa-filer rules list | import | check`
  commands — rebuild an extract from a publisher's rule workbook, or fail if
  the packaged one is not exactly what the workbook yields. Reading a workbook
  needs the new `rwa-filer[excel]` extra (openpyxl); validation does not.
- `rwa_filer.taxonomy` — taxonomy packs: the tables, reportable cells and data
  points of a reporting module, as package data. Ships `PRA001` for the Bank of
  England banking taxonomy v4.1.1 (applies from 1 January 2027): 104 tables,
  61,615 reportable cells, 61,428 data points, 83 filing indicators.
  `resolve_pack(module, reference_date)` selects the version in force; a date
  no pack covers raises `PackNotFoundError` and never falls back.
  `rwa-filer taxonomy list | compile` — the compiler builds a pack from the
  Bank's annotated templates, DPM dictionary and taxonomy package, and is
  byte-reproducible.
- `rwa_filer.model` — the canonical return: a `ReturnHeader` (entity, reference
  date, module, currency) and one fact per reported cell (`table`, `sheet`,
  `open_key`, `row`, `column`, `value`, `text_value`).
- `rwa_filer.validate.structure` — structure checks `STR001`–`STR009`: every
  fact sits in a table, sheet, open-axis member and cell the taxonomy accepts,
  is of the cell's type, is reported once, and agrees with any other cell that
  reports the same data point; every row of an open-row table has a key of the
  right type that no other row repeats; the header carries a checksum-valid LEI.
- `rwa_filer.validate.returns.validate_return` — structure, then the published
  rules, in one pass over a canonical return.
- `rwa_filer.readers` — read a return from Parquet, CSV or an Excel workbook in
  the template layout.
- `rwa-filer validate FILE` (text or JSON output, exit code `1` when anything
  blocks submission) and `rwa-filer template` (a blank workbook for a module,
  with the cells the taxonomy does not accept shaded grey).
- `rwa_filer.xbrl.writer.write_instance` — a structurally clean return as an
  XBRL 2.1 instance that follows the Bank of England XBRL Filing Manual: one
  fact per data point, dimensions in the scenario, open-axis members and
  open-row keys filled in, a dimension's default member never written, no
  unused context, unit or namespace prefix, `decimals` on every number. The
  output is deterministic. Monetary `decimals` defaults to `-3`, the convention
  of the Bank's own samples.
- `rwa_filer.xbrl.reader.read_instance` — an XBRL instance (or a zip holding
  one) from any system back into the canonical return, by the taxonomy its own
  `schemaRef` names. Findings `XBR001` (a fact that is no data point of the
  module), `XBR002` (a fact only unreported templates show) and `XBR003` (a
  Filing Manual breach visible without the taxonomy). A document type
  declaration is refused.
- `rwa_filer.filing.build_filing` and `rwa-filer build FILE --out DIR` —
  validate, then write the instance, a zip where the Filing Manual requires one
  (over 10 MB), and a manifest with checksums and the validation result.
  Nothing is written while a structure finding stands, or — without `--force` —
  while a rule check fails.
- The canonical fact table gains an optional `decimals` column, and a return
  may declare its filing indicators. `STR010` reports a declared indicator the
  module lacks, or a fact in a template not declared as reported.
- `rwa_filer.boe` — the Bank of England's validation rules, evaluated as the
  taxonomy evaluates them.
  - Rule books for taxonomy v4.1.1 as package data: all 3,813 rules of all 11
    return families (24 modules), imported from the Bank's workbooks by header
    name. `rwa-filer rulebook list | import | check`.
  - A parser for the rule language as published (the raw `Expression`, `Scope`,
    `Join` and `Where` cells): conditionals, `and` / `or` / `not`, interval and
    exact operators, per-reference defaults, sequence references, filters,
    enumeration and boolean cells, `isNull`, `count`, `matches`, `exp`, `log`.
    Every one of the 3,810 complete expressions parses; the other three are
    cells the publisher's export cut at the spreadsheet limit, none enforced.
  - An engine with the taxonomy's semantics: a rule runs only when every
    template it reads is reported; it runs once per combination of cells it
    leaves open; an unreported cell is what its own reference says it is;
    interval comparisons allow for rounding by each fact's `decimals`; a figure
    shown in two cells is one fact. No enforced rule of a packaged module is
    unsupported, and a register test keeps it so.
  - Checked against Arelle on the Bank's own sample instances, counting
    satisfied and unsatisfied evaluations per rule: every one of the 1,441
    rules PRA001 enforces, on a carve of all 104 of its tables, and all 254
    rules of twelve further modules on their whole samples. The counts are
    fixtures in the suite, with the two measured Arelle behaviours they allow
    for stated beside them.
  - Formula reach (`rwa_filer.boe.formulas`): `rwa-filer rulebook import
    --taxonomy-package ZIP` also reads each rule's XBRL formula and records
    which dimensions it fixes to "not applicable". A rule whose formula closes
    a dimension its own cells carry cannot fire at the gateway and is not
    evaluated here either (`closed_by_formula`). In v4.1.1 that is seven PRA001
    rules on table OF 91.01, held in a two-way register test. The packaged rule
    books are built with the taxonomy package.
  - Codes listed inside a reference range over that reference alone, as the
    formula's per-variable filters do; codes listed in the scope are shared.
  - A rule that names one member of an open axis (the all-countries total,
    say) reads its other references across every member: a sequence reference
    takes all of them at once, a single-cell reference ranges over them by
    itself. Found by the referee on a return generated by `rwa-calc`: the
    engine had been summing one country at a time.
- `rwa_filer.referee` and `rwa-filer referee INSTANCE --taxonomy-package ZIP` —
  a second opinion from the Arelle XBRL processor on a written instance:
  validity, filing rules, a verdict on every rule its templates trigger, and a
  rule-by-rule differential against the native engine
  (`rwa_filer.referee.differential.compare`). Arelle is optional
  (`rwa-filer[arelle]`, or its own environment named by
  `RWA_FILER_ARELLE_PYTHON`) and runs as a subprocess, in memory-bounded
  workers over a trimmed entry point. A worker names no file: the runner hands
  it its spec on standard input and takes its result from standard output,
  and whatever Arelle prints during the session goes to the worker's log. A worker that is killed, or that returns
  no verdict for a rule, makes the run incomplete, and an incomplete run is
  never reported as agreement. The referee loads Arelle's math-functions
  plug-in and repairs its `matchAny` match filter; both are named in every
  result.
- `rwa_filer.workflow` — the preparer's workflow.
  - Adjustments: cell-level overrides read from a file with a `reason` per
    row, applied whole or not at all, with the before and after of each cell
    recorded in the manifest (`rwa-filer build --adjustments FILE --author NAME`).
  - An append-only, hash-chained audit ledger (`<name>.ledger.jsonl`) of
    adjustments, builds and sign-offs. Altering, removing or re-ordering an
    entry is detected; a ledger that does not verify is never extended.
  - `rwa-filer signoff`: an approval bound to the SHA-256 of the instance.
    A package that is not submittable is signed only with
    `--acknowledge-findings`.
  - `rwa-filer verify`: the instance, zip, manifest, sign-off and ledger must
    all describe the same bytes.
  - `rwa-filer diff PREVIOUS CURRENT`: the cells added, removed and changed
    between two versions of a return, across file formats.
- Taxonomy packs for thirteen more modules: `PRA116`, `PRA112`–`PRA114`,
  `PRA117`, `PRA118`, `LVR001`, `LVR002`, `MRL001`, `MRL003`, `PRA_IFRS`,
  `PRA_GAAP`, `PRA_MEM`. For each, every fact of the Bank's sample instance is
  a data point of the pack, and rewriting the sample reproduces it exactly.
  `PRA110`, `PRA115` and `RFB001`–`RFB008` are not packaged: their compiled
  packs do not yet account for every sample fact.

### Changed
- `validate_return` and `rwa-filer validate` / `build` now run the v4.1.1 rule
  books through the new engine. Verdicts change, and are stricter: an
  unreported cell is zero to a rule that says so, where the earlier engine
  skipped the rule. The report lists `satisfied` and `unsatisfied` evaluation
  counts per rule; the `VACUOUS` status is gone. `validate_return` takes
  `rulebook=` (a `rwa_filer.boe.catalogue.RuleBook`) in place of `ruleset=`,
  and `accuracy=` for the default `decimals`.
- Row, column and sheet codes are matched as each table writes them: most
  tables use four digits, the MREL and older tables three. A code that differs
  from one of its table's only in leading zeros is taken as that code.
- The template-level engine (`TemplateIndex`, `check_index`, the EBA and BoE
  template-level extracts) is unchanged and remains what `rwa-calc` runs on its own
  frames.

### Fixed
- **A same-sheet reference to a sheet the referenced table does not carry is
  skipped, not widened.** In the template-level engine (`rwa_filer.validate`), a
  rule evaluated on one sheet that sums another table's column without naming a
  sheet reads that table on the same sheet; where the table did not carry it,
  the engine summed every one of its sheets instead. It now reports the
  reference as `sheet_not_emitted`. A coordinate with no sheet on that axis
  still spans every sheet.
- **A fact is read in every reported table that shows its data point.** The
  taxonomy shows some data points in two tables (the A-IRB total is a row of
  OF 02.00 and the total of an OF 08.01 sheet), and such a figure is one fact
  wherever it is shown. `rwa_filer.boe` read it only in the cell the return
  named, so on a return built cell by cell a rule comparing the two cells
  failed against the reference's default of zero — while the same return read
  back from its XBRL file passed, as it does in Arelle. A return and the same
  return read back from its file now get the same verdict. A cell the return
  names itself is never overwritten (two values for one data point remains
  `STR007`), and a table that is not reported gains nothing.

---
