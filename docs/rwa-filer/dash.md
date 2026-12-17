# The dashboard

`rwa-filer dash` starts a dashboard on your own machine and opens it in the
browser. It shows the same validation `rwa-filer validate` prints, and lets you
walk from the verdict, to a broken rule, to the cells on the template grid that
broke it.

```bash
# Nothing to install first: uvx fetches rwa-filer into a throwaway environment
uvx rwa-filer@latest dash

# Open a return straight away
uvx rwa-filer@latest dash return.xbrl

# A fact table carries no header, so give one
uvx rwa-filer@latest dash facts.parquet --entity 5493001KJTIIGC8Y1R12 \
    --reference-date 2027-03-31 --module PRA001
```

The command prints one address and opens it:

```text
rwa-filer dash is running at http://localhost:8765/returns/2e5c2d7d?token=…
The address carries this session's token: keep it to yourself. Ctrl+C stops it.
```

!!! warning "The regulator's validation is authoritative"
    The dashboard shows `rwa-filer`'s own checks. A clean result is evidence that
    a return is well-formed, not a guarantee that the regulator will accept it.

## Connect an agent to the open dashboard

Start the dashboard with an empty workspace and an MCP endpoint on the same local port.

```bash
uvx rwa-filer dash --mcp
```

1. On **Open a return**, expand **Connect agent**. In a local agent client that supports Streamable HTTP, add the displayed server URL and the displayed `Authorization` header. If the client asks for a bearer token, enter just the value after `Bearer `. The credential lasts for this dashboard session.
2. Choose a file, tick **Share with agent** and select **Validate**. Once the file opens, the connected agent can discover it. You can also share a previously opened return from its Overview page, and withdraw access there with **Stop sharing with agent**.
3. Ask “What blocks this return?” or “Does that rule still fail after my adjustment?” The agent can list shared returns, inspect the current verdict and findings, look up a rule’s failed evaluations, and read reported facts by cell address. Results identify the draft revision and any problem applying the adjustments. Findings, evaluations and facts are paged.

The agent has read-only access to the selected returns. Tool responses go to the agent client and its configured model. Exiting the dashboard ends the connection.

For the connection settings in GitHub Copilot, Claude Desktop or Codex, see
[Use the dashboard and chat together](desktop-agents.md#use-the-dashboard-and-chat-together).

For an agent-only session, configure the client to launch `uvx rwa-filer mcp`
and choose a returns directory. [Review returns through an agent](index.md#review-returns-through-an-agent)

## Options

| Option | What it does |
|--------|--------------|
| `FILE` | A return to open as the dashboard starts: `.parquet`, `.csv`, `.xlsx`, `.xbrl` or a `.zip` holding one |
| `--entity`, `--reference-date`, `--module`, `--currency` | The return header. Required with a fact table; with a workbook or an instance, each one given overrides the file's own |
| `--entity-scheme URI` | The scheme `--entity` is in: the LEI's, `http://standards.iso.org/iso/17442`, unless given; `http://www.fca.org.uk/register` for a firm that has no LEI and reports under its FCA Firm Reference Number |
| `--taxonomy VERSION` | The taxonomy release every return opened in this session is validated against, unless the open form names another. The default is the release live for each return's module (see [Taxonomy releases](index.md#taxonomy-releases)) |
| `--mcp` | Enable agent connections and per-return sharing in the browser |
| `--port N` | The port to try first (default 8765). If it is taken the next free one is used, so two dashboards can run side by side |
| `--no-browser` | Print the address but do not open a browser |
| `--workdir DIR` | Where the dashboard keeps files opened in it. The default is a new temporary folder |
| `--progress` / `--no-progress` | Whether to show how far opening `FILE` has got before the dashboard starts. Shown by default in a terminal (see [Seeing how far a check has got](index.md#seeing-how-far-a-check-has-got)) |

## The pages

The screenshots below use the sample PRA001 return from the dashboard tests.

??? example "Screenshots of the analyst workflows"

    ![Break queue showing the verdict, rule coverage and three failed rules.](../assets/rwa-filer/analyst-workflows/break-queue.png)

    ![Cell inspector showing a selected original exposure of 1,000,000 GBP beside the worksheet.](../assets/rwa-filer/analyst-workflows/cell-inspector.png)

    ![Revision review showing the two cleared blockers and the later file’s incomplete coverage.](../assets/rwa-filer/analyst-workflows/revision-review.png)

    [View Cell inspector in the light theme](../assets/rwa-filer/analyst-workflows/cell-inspector-light.png)

**Open a return.** Choose a file, or type the path of one on this machine. A
fact table needs its header (entity, reference date, module); a workbook or an
XBRL instance states its own, and anything entered on the form overrides it.
**Identifier scheme** says what the entity identifier is: an LEI, or, for a
firm that has none, its Firm Reference Number on the FCA register (the Bank of
England's XBRL Filing Manual, rule 2.8). Left at its default, a fact table is
filed under the LEI and a workbook or instance under the scheme it states. The
Overview shows the scheme beside the entity, and every context of a built
instance names the entity under it. The form also names the taxonomy release to validate against; left at its
default, it is the release live for the return's module. Returns you open stay
listed until the dashboard is stopped.

Under **Reporting unit breakdown (optional)**, a fact table can be opened as a detail:
several rows per cell, each saying in its own columns where it came from — a
business unit, a source system, a journal. Name those columns, and optionally
the column holding each line's own reference (see
[A fact table with several rows per cell](index.md#a-fact-table-with-several-rows-per-cell)).
The rows of a cell are added together, and the sum is the figure validated and
filed; the rows are kept, so the Cell inspector and Investigate pages can split any
figure by those columns. A file opened without them can be broken down later
from its Overview or Investigate page, which list the columns the file has that
were not read.

**While a return is validated.** A small return opens straight onto its
overview. If the work is still going after a second, which a full PRA001 return
always is, a progress page replaces the frozen form. It shows each step
(reading the file, checking its structure, evaluating the published rules), a
bar with how many of the rules are done, and how long the work has run. The page
keeps itself up to date and moves on to the overview the moment the work ends,
not at the next refresh. A page of the same return asked for while it is being
validated waits for that validation rather than starting another. If the file
cannot be opened, the reason appears on the Open page with the form still
filled in. You can leave the page meanwhile: the work is listed under **Under
way** in the navigation until it ends. The same progress page appears when
a return is opened against another release, when another version is opened on
Revision review, after an override is drafted or withdrawn (the return is
validated again with it), and while a package is built.

The top bar shows the open file and its filing verdict. Select the filename
to see which taxonomy release was used, whether its module is live or future,
and which other returns are open. Choosing a different release opens the same
file as a second return for comparison. Each release has its own draft overrides.
The navigation below the filename links to the four main views. **More tools**
opens Investigate, Build & sign off, Referee and the taxonomy reference.

One file is one return, validated on its own. Put every template of the return
in that file: one fact table with a row per cell, one workbook (`rwa-filer
template --tables ...` writes the worksheets), or one instance. Rules that check
one template against another run only when both are in the same return, so
templates opened as separate files are never checked against each other.

**Draft overrides.** Overview, Break queue, Cell inspector, Build & sign off
and the verdict in the top bar show the working return with its drafted
overrides applied. A build validates the same figures. A banner on each page says how many overrides are applied and how
many blocking findings the return had as opened. An override that clears a
break clears it on every page, and withdrawing it brings the break back. The
return is validated again once each time the overrides change, not each time
a page is drawn. The file itself is never changed: overrides live beside it
until a build applies them. Revision review compares the two files as they were opened.

**Overview.** The verdict leads directly to structure findings and the rules
that need review. Below them, check the counts by severity, how many enforced
rules ran and why the remaining rules did not run
(`template_not_reported`, `no_data`, ...). "No breaks" is never shown on its own:
a return on which few rules ran says so, as `VAL003` does on the command line.
Each reported template is listed with the rules that read it.

Below them, **Linked templates not in this return** lists every template the
return leaves out that rules check a reported template against — OF 09.02 for a
return holding OF 08.01 without it, say — with how many rules did not run
because of it and which reported templates they read. These are the `VAL004`
warnings. The gateway does not run those rules either while the template is not
filed, so leaving one out does not fail them: the return is accepted unchecked,
and the regulator does not get those figures. Load each template the firm is
required to report. A template the return declares not filed (a negative filing
indicator in an XBRL instance) is not listed.

**Break queue.** The list opens on failed rules, with the whole return’s verdict
and rule coverage above it. Search by rule ID or label. Open **Filters** to
change the status, severity or template. Press `/` to search, `J` or `K` to
move through matching rules, and Enter to open one.

Selecting a rule opens its evidence. When it breaks in several places, use
**Break** to choose an occurrence. Each source cell links to the Cell inspector
and shows its working value or **Unreported**. The excess beyond rounding
appears when available. Open **Evaluation trace and published rule** to see
the recorded operands and rule text. **Back to results** returns to the same
page and search.

On **Failed**, open **Filters** and choose **Export failures** to preview the number of matching
rules and occurrences. **Download Markdown** produces a report to read or paste
into a message. **Download Excel** records the filters on a Summary sheet and
links each occurrence to its Rules entry by rule ID. Both include visible
breaks across all pages, with their published expressions, values and cell
addresses. When the return has breakdown columns, select one to include each
member's result and figures. An occurrence with no matching attribution is
marked as unavailable.

Open **Review filters** on any return tab. Enter a warning threshold in the
return's currency or in basis points, then choose **Apply to this return**.
The threshold applies to the excess beyond the published rule's
rounding allowance. An excess equal to the threshold stays visible. A warning
without a measurable excess in that unit also stays visible.

**Hide errors and warnings caused solely by zeros in must-be-empty cells**
applies to both severities. For example, if two cells checked by PRA001 warning
`boe_b0430` contain `0` and `0.01`, selecting this option hides the occurrence
for `0` and keeps the one for `0.01` visible. Settings follow the open
return in this browser, including reloads and links to individual cells.
Each newly opened return starts with all occurrences visible.

Select **Errors only** to hide every warning in the review lists and template
highlights. Combine it with the zero filter to hide zero-only errors too.
Clear **Errors only** to see warnings at your selected materiality again.

The rule lists, template and sheet flag counts, grid highlights, cell details
and Investigate breakdown use the same visible occurrences. The Investigate
CSV follows that view. Revision review and Build & sign off apply the settings to their
lists of rule changes. Filing verdicts, downloaded validation evidence and
the independent referee results use every occurrence. **Show all occurrences**
clears the settings across tabs for this return.

**Known issues with the published rules.** A result a known issue explains (see
[Known issues with the published rules](index.md#known-issues-with-the-published-rules))
carries a "Known issue PI-nn" chip on the rules list, the overview's breaks and
the module reference page, or an "Open question PI-nn" chip where the issue is a
question to the Bank about how the rule is meant to be read. Picking the rule,
or a cell a labelled break read in the template grid, shows a callout: the
issue's title, where it stands with the Bank, how many of the breaks here are
where it applies (and how many are not, and so are not explained by it), the
first passage of the instructions it rests on, what a firm can do meanwhile, and
the command that prints the whole issue.
The verdict beside it is unchanged.

**Cell inspector.** The worksheet follows the publisher’s rows and columns,
and the page uses the full width of the window so wide templates show more columns.
Select the table and sheet name beside the heading to change worksheets. Find a
row by label or code, or select **Flagged only**. A filtered sheet shows the
matching and total row counts.

Shaded cells are unavailable on that sheet. Red and amber edges identify
cells read by a broken error or warning rule, including unreported cells read
at a default value. Select a cell to see its coordinates, reported value and
rule evidence. **Grid guide** explains the marks and keyboard controls. The arrow
keys move focus within the worksheet and Enter opens the focused cell. Use
**Draft override** to record a correction and a reason.

Select **Review broken rules**, then **Read the rule** to see which evaluations
broke, the cells they read and the Bank’s published expression and scope.
**Show only this rule's cells** highlights that rule in the grid.
**Open in break queue** opens its evidence and occurrence selector.
The cell panel widens while **Review broken rules** is open, so the rule
evidence reads without scrolling sideways; the grid keeps the selected cell in view.

For a return opened with breakdown columns, **Source breakdown** shows the
picked cell split by one of the columns (a switch
moves between them), each member's amount and share. A member that breaks,
on its own figures, a broken rule reading the cell is marked in amber; a
figure an override has changed shows the change as *Not in the detail*. Each
broken rule reading the cell then says **who breaks it**: the rule run again
on each member's rows alone, every member's two sides of the comparison beside
the return's, and one sentence saying where the gap is — "All of the 100,000 is
in Asset Finance. The other 3 business_unit members meet the rule on their own
figures."

**Investigate.** For a return opened with breakdown columns: every broken rule
against the members of one column, each run again on that member's rows alone.
The table has one row per broken rule and one column per member that breaks
something, with how many of the rule's breaks the member is in and by how much,
beside the return's own gap. Members' gaps add up to the return's for a rule
that is a sum or a difference; where they do not (an override drafted on a
summed figure, a rule that is not a plain sum), the remainder is shown as in no
member, never spread over them. Below it, **Hold in the return, break inside a
member** lists the evaluations a total hides: a rule the return meets that a
member's own figures break, usually two figures wrong in opposite directions.
Only rules over amounts are searched, as a percentage or a count cannot be
judged on part of the rows. Picking a member shows the rules it breaks, each
with a link to the cell on the template grid, a note to copy and send to
whoever owns the member's figures, and its figures as CSV. The first time a
column is asked for, the rules are run on every member behind the progress
page; the result is kept until the drafted overrides change. A return opened
without breakdown columns shows the columns its file has and opens it again
with the ones you pick.

**Files with a supplied group.** On **Open a return**, find **Reporting unit breakdown** and
use **Load choices from file**. Select the reporting-unit column, then choose
the group code. The overview names the group used for validation and filing.
**Investigate** shows how each unit stands on the failed group checks and lists
the text reported by the group and its units. The template cell panel shows
each unit's percentage, date or wording as supplied. Monetary cells also show
each unit's share of the group figure. **Insufficient detail** identifies unit
comparisons missing an input the group check read.

Opening a return with flagged cells starts preparing its default breakdown in
the background. Selecting a cell runs the controls it needs and reuses controls
already worked out for that breakdown. If a selection takes a moment, the grid
shows which row and column are loading. You can pick another cell while you wait.

**Build & sign off.** The same three acts as `rwa-filer build`, `signoff` and
`verify`, recording the same things:

- *Overrides.* Pick a cell on the template grid and draft an override: a new
  value, or taking the cell out of the return (unreported, which is not the same
  as zero), with the reason — required, because it is recorded. A draft is
  checked against the ones already made, so one that could never be applied is
  refused when it is made. Drafted cells show their new value on the grid,
  outlined in blue, and the grid's red and amber marks are those of the return
  with the overrides applied, so a cell whose break an override clears is no
  longer marked. Below the overrides, the page says what they change: the
  blocking findings and rule breaks before and after, then each rule they move.
  A broken rule that now holds is listed under *Fixed*. A broken rule that no
  longer runs, because the overrides took out the figures it reads, is listed
  under *No longer run*, with the reason. It is not counted as fixed, because
  nothing checks those figures any more. Any rule the overrides newly break is
  listed under *Newly broken*. The page also counts the rules that held as
  opened and no longer run.
- *Build.* Choose the folder (beside the opened file by default, or a `filing`
  folder in the working directory for an uploaded one) and the options the
  command takes: monetary accuracy, percentage decimals, declaring unreported
  templates, always zipping, omitting the creation time. A return with a
  blocking finding is written only if you choose to write it anyway, and the
  manifest records that you did. That holds for a broken published rule and for
  a structure finding alike. With a preparer's name the build — and the
  overrides applied before it — go into the audit ledger beside the files. The
  written files can be downloaded from the page; nothing else can.
- *Written anyway, despite a structure finding.* A structure finding means the
  taxonomy cannot express part of the return as it stands, so a file written
  despite one is not the whole return. While one stands the form lists the
  structure findings above the *Write it anyway* box — each with its code, its
  table, the cells and, where it differs cell by cell, what is wrong with that
  cell — and says what ticking the box gives: a file holding every fact the
  taxonomy can express, without the cells the findings name, and without any
  cell that cannot be written for want of one of them (a figure in a row whose
  key is among them, for instance). After the build the page lists each cell
  left out under *This file is not the whole return*: the cell, the finding that
  names it, what it holds and why it is not in the file. A return opened from an
  XBRL file lists there, too, each fact of that file that has no cell in the
  module, named by its metric and dimension members. The manifest lists the
  same cells under `left_out`, and the ledger's entry for the build counts
  them. Such a file is for looking at — to open in another tool, to compare, to
  see how the rest of the return is written — and not for filing: the page, the
  manifest and the sign-off form all still say the return is not submittable,
  and the page does not tell you to upload it. A cell that a finding names but
  the taxonomy can still express stays in the file as given: the same value
  given twice is written once, and an invalid identifier, currency, filing
  indicator or accuracy is written as the return states it.
- *When nothing is written.* After a build the page opens at what the build
  did. *Nothing was written* gives the reason and the next step: for blocking
  findings, how many and a link to the breaks; for structure findings, the
  findings themselves, with each cell the taxonomy has linked to the template
  grid, where it can be overridden, and what *Write it anyway* would give. Where
  the box was ticked and still nothing was written, no fact of the return can be
  expressed in the taxonomy at all, and the page says so: there is then nothing
  to write until the findings are fixed. A build that could not be made at all is
  reported at the top of the page as *The package was not built*, in a sentence
  that names the folder or file and says what to do — a base name that is a
  path, a file where the folder should be, an audit ledger that does not verify
  (these three are refused before the validation runs, and nothing is written),
  a folder this account may not write to, a file open in another program, a full
  disk. The last build on record is then marked *Earlier build*, because a build
  that failed is not kept. A failure that is a fault in `rwa-filer` rather than
  something in the return says so, names the kind of error, and points to the
  terminal running the dashboard, which has the full error to report.
- *Sign off.* The approver and their capacity, optionally a statement, bound to
  the instance's SHA-256. A package the validation found not submittable is
  signed only with the findings acknowledged. A refused sign-off records
  nothing in the ledger.
- *Verify.* That the instance and zip are the files the manifest describes, that
  the sign-off was given for exactly them, and that the ledger is intact and is
  the one the sign-off was recorded in.

A build from the dashboard is the build the command makes: the same return,
overrides and options give byte-identical files.

**Revision review.** Open a second file or choose another return opened this
session. The file you choose becomes the earlier version. Read the change in
blocking findings alongside the later file’s validation coverage. **Swap files**
reverses the comparison.

- **Changed cells** lists earlier and later values side by side. Expand a cell to see the kind of change, its category and its evidence. Open **Filters** to narrow the list.
- **Rule outcomes** shows which rules stopped failing and which started failing. Check the other file’s outcome to distinguish a passing rule from one that did not run.
- **Findings** groups differences by the return and cells implicated. Each finding links to the relevant evidence. Rules on the Bank’s deny list carry their gateway status.
- **Coverage** shows which checks ran on each file and which linked templates were missing.

For a parallel run that covers part of the return, open **Compare chosen
templates only** and tick the templates both systems produce. The list holds
every template either file reports, and says which file reports it. The
heading then gives the verdict for those templates: `Equivalent in
OF07.00.01`, or the number of findings to explain. Below it the page names the
templates left out and counts the rules that were not run because they also
read another template. Changed cells, Findings and Rule outcomes follow the
choice. The blocking counts and Coverage stay those of each whole file, and
are labelled so. **Compare every template** returns to the whole comparison.
The address carries the choice (`&templates=OF07.00.01`), so a limited review
can be bookmarked. The command line equivalent is
[`rwa-filer compare --templates`](reference.md#a-parallel-run-on-one-or-two-templates).

**Download brief** exports the comparison of both files as opened, limited to
the templates chosen where some are. The dashboard caches each comparison, one
per pair of files and choice of templates, so changing a filter or evidence section
reuses the result. A comparison that takes more than a second runs behind the
progress page. Two tabs requesting the same pair share the calculation.

**Referee (Arelle).** The second opinion `rwa-filer referee` gives: the Arelle
XBRL processor checks a written instance against the Bank's taxonomy package,
and its verdict on every rule is set beside this package's own. The page offers
the instances this return has — the file itself when it is an XBRL instance, and
every package a build wrote — and asks for the taxonomy package's path and,
optionally, the interpreter that has Arelle and a pattern for the rules to run.
The run goes on in the background (a large module takes minutes and several GB)
and the page shows how many workers have finished, then the verdict, Arelle's
messages, and every rule on which the two engines part. Arelle is optional: the
page says how to install it when it is not there.

**Taxonomies & rules.** Every shipped taxonomy release's modules, each with its
status in that release today, its pack and its rule book, the rules it enforces
and whether a return of it can be validated (both a pack and a rule book); and
for each module in each release its tables and its enforced rules, searchable —
without a return open.

The theme switch in the top bar swaps between the dark look (the default, as in
`rwa-ui` and these docs) and a light one; the choice is remembered.

## Who can use it

The dashboard listens on `127.0.0.1` and nowhere else, so nothing outside
this machine can reach it. The address it prints carries a random token for the
session: opening it sets a cookie, and every request after that must carry the
cookie. Another user of the same machine, or a web page that guesses the port,
is refused. A form posted from another site is refused too, and so is a request
for any host name other than the loopback ones, which stops a page that rebinds
its own name to `127.0.0.1`.

There is deliberately no option to listen on a network interface: the server
speaks plain HTTP, so it would send the session token, and every figure of the
return, across that network unencrypted. Both cookies it sets are `HttpOnly`;
they are also marked `Secure` whenever a page is served over HTTPS (on plain
HTTP to this machine some browsers refuse a `Secure` cookie altogether).

Nothing is sent anywhere: files are read where they are, or kept in the working
folder when they are uploaded through the browser.

## Why these dependencies

`rwa-filer` itself needs only Polars. The dashboard adds Starlette, uvicorn,
Jinja2 and python-multipart — a small, pure-Python web stack, with no FastAPI or
pydantic — and they are ordinary dependencies rather than an extra so that
`uvx rwa-filer@latest dash` (or a bare `uvx rwa-filer dash`) works exactly as
typed. Nothing on the validation or filing path imports them: they load only
when the `dash` command runs.
