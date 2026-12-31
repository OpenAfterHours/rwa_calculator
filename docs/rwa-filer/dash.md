# The dashboard

`rwa-filer ui` starts a dashboard on your own machine and opens it in the
browser. It shows the same validation `rwa-filer validate` prints, and answers
three questions with it: what is left to fix, where it is on the template, and
whether the return is ready to file.

```bash
# Nothing to install first: uvx fetches rwa-filer into a throwaway environment
uvx rwa-filer@latest ui

# Open a return straight away
uvx rwa-filer@latest ui return.xbrl

# A fact table carries no header, so give one
uvx rwa-filer@latest ui facts.parquet --entity 5493001KJTIIGC8Y1R12 \
    --reference-date 2027-03-31 --module PRA001
```

The command prints one address and opens it:

```text
rwa-filer is running at http://localhost:8765/returns/2e5c2d7d?token=…
The address carries this session's token: keep it to yourself. Ctrl+C stops it.
```

`rwa-filer dash` is the earlier name for the same command and still works. Releases up
to 0.1.20 have only that name.

!!! warning "The regulator's validation is authoritative"
    The dashboard shows `rwa-filer`'s own checks. A clean result is evidence that
    a return is well-formed, not a guarantee that the regulator will accept it.

## Connect an agent to the open dashboard

Start the dashboard with an empty workspace and an MCP endpoint on the same local port.

```bash
uvx rwa-filer ui --mcp
```

1. On **Home**, choose **Connect an agent**. In a local agent client that supports Streamable HTTP, add the displayed server URL and the displayed `Authorization` header. If the client asks for a bearer token, enter just the value after `Bearer `. The credential lasts for this dashboard session.
2. Choose **Check a return**, add a file, tick **Share with agent** and select **Validate**. Once the file opens, the connected agent can discover it. You can also share a previously opened return from **What was checked** on its Fix page, and withdraw access there with **Stop sharing with agent**.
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

Four pages do the work of a filing, and every one is in the navigation:

| Page | What it answers |
|------|-----------------|
| **Fix** | What is left to do, the figures to correct first |
| **Templates** | Each sheet laid out as the template, with the breaks on it |
| **Map** | Every sheet of the return at once, with the breaks drawn on it and lines between the cells they compare |
| **File** | Whether the return is ready, and the build, sign-off and verification |

**More** opens the rest: every rule, a breakdown by reporting unit, a comparison
of two returns, Arelle's second opinion, and the taxonomies and rules.

The screenshots use a sample PRA001 return with two figures typed wrong in it.

![Fix: two figures to correct, each with what is reported and what the checks point to.](../assets/rwa-filer/dash/fix.png)

??? example "More screenshots"

    ![Templates: OF 07.00 for corporates, with the figure to correct picked and the breaks it causes beside it.](../assets/rwa-filer/dash/templates.png)

    ![Map: every sheet of the return, filtered to one rule, with lines between the cells it compares.](../assets/rwa-filer/dash/map.png)

    ![One figure to correct in the light theme: the form, and each check that fails because of it.](../assets/rwa-filer/dash/correct-light.png)

### Home

`rwa-filer ui` starts on **Home**, and the **Home** tab leads back to it. It lists five things to do:

| Task | What it does |
|------|--------------|
| **Check a return** | Opens a file and shows what to fix |
| **Start from a blank workbook** | Downloads the templates of a module as an Excel workbook, the one `rwa-filer template` writes. It needs the `excel` extra |
| **Compare two versions** | Opens the later version, or picks one already open, then asks for the earlier one |
| **Look up a rule** | Searches the published rules of a module, with no return open |
| **Connect an agent** | Gives the address and the key for [a connected agent](#connect-an-agent-to-the-open-dashboard) |

![Home: the five tasks, the box to drop a return on, and the returns this version can check.](../assets/rwa-filer/dash/home.png)

**Add a file.** Drop it anywhere on the page, choose it, or type the path of one
on this machine. If you have no return to hand, **Use the sample return** opens a
made-up PRA001 return with three reporting units and two figures typed wrong.

**Check its details.** The file is read before anything is validated, and Home
shows what it says:

- An **XBRL file** or a **workbook** states its own module, entity, reference date and currency.
  They are shown, and **Change options** lets you override any of them.
- A **CSV** or **Parquet** file states none of them, so they are fields to fill in.
  **Validate** waits until the module, the entity and the reference date are there.

**More options** holds the rest. **Identifier scheme** says what the entity
identifier is: an LEI, or, for a firm that has none, its Firm Reference Number on
the FCA register (the Bank of England's XBRL Filing Manual, rule 2.8). Left at its
default, a CSV or Parquet file is filed under the LEI and a workbook or instance under
the scheme it states. The Fix page shows the scheme beside the entity, and every
context of a built instance names the entity under it. **Checked against** names
the taxonomy release; the default is the release live for the return's module.

![The sample return added: its details filled in, and its reporting units.](../assets/rwa-filer/dash/details.png)

**Reporting units.** A CSV or Parquet file can have several rows per cell, each saying
in its own columns where it came from: a business unit, a source system, a
journal. Choose the column under **Reporting unit column**, or **Several
columns…** to name more than one. A column called `reporting_unit` is chosen for
you. **Rows to file** says which rows are the return:

- **All of them, added up**, when the file has rows for the units only. The sum of a cell's
  rows is the figure validated and filed.
- **Only** one code, such as `Group`, when the file also has rows for the group. See
  [a file with a supplied group](#files-with-a-supplied-group).

The rows are kept, so Templates and Investigate can split any figure by those
columns. **More options** also takes the column holding each line's own reference (see
[A fact table with several rows per cell](index.md#a-fact-table-with-several-rows-per-cell)).
A file opened without its units can be broken down later from its Fix or
Investigate page. XBRL files and workbooks have no reporting units.

Returns you open stay listed on Home until the dashboard is stopped. With
JavaScript off, every field shows at once and nothing is read before you validate.

**While a return is validated.** A small return opens straight onto its
Fix page. If the work is still going after a second, which a full PRA001 return
always is, a progress page follows it. It draws the return, one square for each
figure, table by table; a figure that two templates share has a square in each. The squares light up from left to right as the published
rules are evaluated: the part that is lit is the share of the rules done, and the
count is beside it. It does not show which figures are wrong, because that is
known only when the rules have run. A return of more than 6,000 figures has
several to a square, and the page says how many.

![The progress page partway through the rules, with that share of the return lit up.](../assets/rwa-filer/dash/checking.png)

The page also shows each step (reading the file, checking its structure,
evaluating the published rules) and how long the work has run. It moves on to the
Fix page the moment the work ends. A page of the same return asked for while it is
being validated waits for that validation rather than starting another. If the
file cannot be opened, the reason appears on Home with the file and the form still
filled in. You can leave the page meanwhile: the work is listed under **Under
way** in the top bar until it ends. A progress page also appears when
a return is opened against another release, when another version is opened to
compare with, after an override is drafted or withdrawn (the return is
validated again with it), and while a package is built.

The top bar shows the return, its file and its filing verdict. Select them
to see which taxonomy release was used, whether its module is live or future,
and which other returns are open. Choosing a different release opens the same
file as a second return for comparison. Each release has its own draft overrides.
The number beside **Fix** is how many figures there are to correct.

One file is one return, validated on its own. Put every template of the return
in that file: one fact table with a row per cell, one workbook (`rwa-filer
template --tables ...` writes the worksheets), or one instance. Rules that check
one template against another run only when both are in the same return, so
templates opened as separate files are never checked against each other.

**Draft overrides.** Every page of a return, and the verdict in the top bar,
show the working return with its drafted overrides applied. A build validates
the same figures. A banner on each page says how many overrides are applied and how
many blocking findings the return had as opened. An override that clears a
break clears it on every page, and withdrawing it brings the break back. The
return is validated again once each time the overrides change, not each time
a page is drawn. The file itself is never changed: overrides live beside it
until a build applies them. A comparison of two returns takes both files as they were opened.

### The filter

Fix, Templates and Map share one filter, and it stays on as you move between
them. Type in **Filter by rule or cell**: a rule by its code (`boe_b0713`) or by
words from its name, a cell by its row and column (`0010 0220`), its template,
its sheet, its label or the figure it holds. Pick a suggestion, or press Enter to
take the first. Only rules and cells with a break are suggested. **Clear** removes it.

The buttons beside it show one kind of break at a time:

| Kind | What it means |
|------|---------------|
| **To correct** | One figure explains several breaks. See [How a figure is named](#how-a-figure-is-named) |
| **Not accepted** | The taxonomy has no place for something in the return, so it cannot be filed as it is |
| **To look into** | A published Error fails, and the return alone does not show which of its figures is wrong |
| **To double-check** | Something that does not block the return, and that no published rule reports, looks wrong: a percentage over 1,250%, a choice that is not on the cell's list, two templates that give one figure with a rounding difference, a reference date outside the taxonomy release, or a file that does not follow a Filing Manual recommendation |
| **Rule looks wrong** | A [known issue](index.md#known-issues-with-the-published-rules) explains the break: the published rule looks wrong, not the figures |
| **To explain** | A published Warning fails. It does not stop the submission, but the regulator expects a reason |

A kind says what to do about a break. It never changes the verdict, which counts
every break the rules find.

**Review filters**, on the right, sets aside breaks that are too small to matter.
Enter a warning threshold in the return's currency or in basis points, then
choose **Apply to this return**. The threshold applies to the excess beyond the
published rule's rounding allowance. An excess equal to the threshold stays
visible. A warning without a measurable excess in that unit also stays visible.

**Hide errors and warnings caused solely by zeros in must-be-empty cells**
applies to both severities. For example, if two cells checked by PRA001 warning
`boe_b0430` contain `0` and `0.01`, selecting this option hides the occurrence
for `0` and keeps the one for `0.01` visible. Settings follow the open
return in this browser, including reloads and links to individual cells.
Each newly opened return starts with all occurrences visible.

Select **Errors only** to hide every warning in the lists and on the
templates. Combine it with the zero filter to hide zero-only errors too.
Clear **Errors only** to see warnings at your selected materiality again.

Every list, count and mark uses the same visible breaks, and the count beside
**Review filters** says how many are hidden. The Investigate CSV follows that
view, and the File and comparison pages apply it to their lists of rule changes.
Filing verdicts, downloaded validation evidence and the independent referee
results use every occurrence. **Show all occurrences** clears the settings
across tabs for this return.

### Fix

The page opens with what there is to do, in the order to do it: the figures to
correct, what the file cannot hold, the checks to look into, what to
double-check, then the breaks that need no change to a figure. Each entry is one
thing to do, however many rules break because of it.

Selecting a figure to correct shows what is reported and what the checks point
to, with a form to correct it in draft and each check that fails because of it.
The two sides of a comparison are laid out as the rule adds them up, with the
figure marked. Nothing is corrected until you give a reason and choose
**Correct it in draft**. Where the return reports the figure in more than one
cell, all of them are corrected together. **Corrected in draft**, below the list,
holds the corrections made so far, each with **Undo**.

Any other entry says what to do about it, and lists each comparison that fails
or, for a finding about the return itself, the first cells it names.
**Open the template** and **See on the map** show the same breaks there.

#### How a figure is named

Published rules check most figures several times over: a total against its rows,
against its columns, and against the same total in another template. When
one figure is wrong, all of those break at once. The dashboard works each
break back to the value every figure in it would need, and names a figure only
when all of this holds:

- at least two checks that fail give the same value for it, beyond what their
  rounding allowances alone could bring together;
- with that value in its place, those breaks clear, and no rule that held breaks;
- no other figure explains the same breaks as well.

Otherwise the breaks are listed under **Look into these**, with no figure named.
The value is arithmetic on the rest of the return, not evidence of what the figure
should be: check it against your source before you use it. A return with very many
breaks can reach the limit of the search, and the page then says so.

#### What was checked

Below the list, the page gives the counts by severity, how many enforced
rules ran and why the remaining rules did not run
(`template_not_reported`, `no_data`, ...). "No breaks" is never shown on its own:
a return on which few rules ran says so, as `VAL003` does on the command line.
Each reported template is listed with the rules that read it, and **Download
evidence** saves the whole validation.

Rules that **did not run** because of a template the return leaves out are listed
by that template — OF 09.02 for a return holding OF 08.01 without it, say — with how
many rules did not run because of it and which reported templates they read. These
are the `VAL004` warnings. The gateway does not run those rules either while the
template is not filed, so leaving one out does not fail them: the return is accepted
unchecked, and the regulator does not get those figures. Load each template the firm is
required to report. A template the return declares not filed (a negative filing
indicator in an XBRL instance) is not listed.

### Templates

Each sheet is laid out in the publisher's rows and columns. The list on the
left holds the templates of the return, with how many breaks read each, and the
templates it leaves out. The tabs under the sheet are its classes or countries.

Rows and columns with nothing in them are left out until you choose **Show every
row**. Find a row by label or code, or select **Rows with breaks**. A page opened
with no cell in its address starts at the first figure to correct.

Cells a break read are marked in the colour of what to do about it, including
unreported cells read at a default value. A solid mark is a figure to correct.
Shaded cells are not reportable on that sheet. Drafted cells show their new value,
in green. The arrow keys move between cells and Enter opens one.

The panel on the right shows one of three things:

- **This cell**: its value, the rules it breaks and a form to draft an override.
  Select **Review broken rules**, then **Read the rule**, to see which evaluations
  broke, the cells they read and the Bank's published expression and scope.
- **This sheet**: every break that reads the sheet, by what to do about it.
- **Whole return**: every break the filter shows.

Selecting a break in the last two lays out its comparison, and each figure in it
links to its own cell.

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

### Map

The map draws every sheet the return reports at once, each to its own shape, so you can see
where the breaks are and what they tie together. Each small box is a cell: the
light ones are reported and the marked ones are read by a break, in the colours
the other pages use. Lines join a figure to correct to the cells its breaks compare
it with. Filter to a rule or a cell to see only its breaks and every line between
their cells.

Select a marked cell to filter to it, or a sheet to open it on Templates. The
panel lists the breaks drawn, and selecting one picks it out on the map. A table
with a sheet for every country or a row for every grade shows the ones with
breaks first and says how many it leaves out.

The map is another way to see the same breaks. Everything on it is on Fix and
Templates too.

### Every rule

**More**, then **Every rule**, lists the published rules by outcome, with the
return's verdict and rule coverage above them. It opens on the rules that failed.
Search by rule ID or label, and open **Filters** to change the status, severity
or template. Press `/` to search, `J` or `K` to move through matching rules, and
Enter to open one.

Selecting a rule opens its evidence. When it breaks in several places, use
**Break** to choose an occurrence. Each source cell links to its template
and shows its working value or **Unreported**. The excess beyond rounding
appears when available. Open **Evaluation trace and published rule** to see
the recorded operands and rule text. **What to do about it** opens the rule on Fix,
and **Back to results** returns to the same page and search.

On **Failed**, open **Filters** and choose **Export failures** to preview the number of matching
rules and occurrences. **Download Markdown** produces a report to read or paste
into a message. **Download Excel** records the filters on a Summary sheet and
links each occurrence to its Rules entry by rule ID. Both include visible
breaks across all pages, with their published expressions, values and cell
addresses. When the return has breakdown columns, select one to include each
member's result and figures. An occurrence with no matching attribution is
marked as unavailable.

**Known issues with the published rules.** Fix lists the breaks a known issue
explains (see
[Known issues with the published rules](index.md#known-issues-with-the-published-rules))
under **Keep these figures**, by what goes wrong, each with what a firm can do
meanwhile. **Rule at fault** means every break there is certain to be the issue's,
and **Rule probably at fault** that some could also be a wrong figure. A rule carries
a "Known issue PI-nn" chip on the rules list and
the module reference page, or an "Open question PI-nn" chip where the issue is a
question to the Bank about how the rule is meant to be read. Picking the rule,
or a cell a labelled break read on Templates, shows a callout: the
issue's title, where it stands with the Bank, how many of the breaks here are
where it applies (and how many are not, and so are not explained by it), the
first passage of the instructions it rests on, what a firm can do meanwhile, and
the command that prints the whole issue.
The verdict beside it is unchanged.

### The other pages

**Investigate by unit.** For a return opened with breakdown columns: every broken rule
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
with a link to the cell on its template, a note to copy and send to
whoever owns the member's figures, and its figures as CSV. The first time a
column is asked for, the rules are run on every member behind the progress
page; the result is kept until the drafted overrides change. A return opened
without breakdown columns shows the columns its file has and opens it again
with the ones you pick.

#### Files with a supplied group

On **Home**, add the file, choose its **Reporting unit column**, then choose the
group's code under **Rows to file**. The Fix page names the group used for validation and filing.
**Investigate** shows how each unit stands on the failed group checks and lists
the text reported by the group and its units. The cell panel on Templates shows
each unit's percentage, date or wording as supplied. Monetary cells also show
each unit's share of the group figure. **Insufficient detail** identifies unit
comparisons missing an input the group check read.

Opening a return with breaks starts preparing its default breakdown in
the background. Selecting a cell runs the controls it needs and reuses controls
already worked out for that breakdown. If a selection takes a moment, the page
shows which row and column are loading. You can pick another cell while you wait.

### File

The page opens with whether the return is ready, in a sentence, and the steps to
a filing: check, correct, explain, build, sign off, verify. The first two or three link to the
breaks that are left. Below are the same three acts as `rwa-filer build`,
`signoff` and `verify`, recording the same things:

- *Overrides.* Correct a figure from Fix, or pick any cell on Templates and draft an override: a new
  value, or taking the cell out of the return (unreported, which is not the same
  as zero), with the reason — required, because it is recorded. A draft is
  checked against the ones already made, so one that could never be applied is
  refused when it is made. Below the overrides, the page says what they change: the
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
  findings themselves, with each cell the taxonomy has linked to its
  template, where it can be overridden, and what *Write it anyway* would give. Where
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

### Compare two returns

Open a second file, chosen or dropped on the box, or choose another return opened this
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

### Second opinion (Arelle)

The second opinion `rwa-filer referee` gives: the Arelle
XBRL processor checks a written instance against the Bank's taxonomy package,
and its verdict on every rule is set beside this package's own. The page offers
the instances this return has — the file itself when it is an XBRL instance, and
every package a build wrote — and asks for the taxonomy package's path and,
optionally, the interpreter that has Arelle and a pattern for the rules to run.
The run goes on in the background (a large module takes minutes and several GB)
and the page shows how many workers have finished, then the verdict, Arelle's
messages, and every rule on which the two engines part. Arelle is optional: the
page says how to install it when it is not there.

### Taxonomies & rules

Every shipped taxonomy release's modules, each with its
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
`uvx rwa-filer@latest ui` (or a bare `uvx rwa-filer ui`) works exactly as
typed. Nothing on the validation or filing path imports them: they load only
when the `ui` command runs.
