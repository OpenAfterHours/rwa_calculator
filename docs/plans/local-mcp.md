# Local MCP for RWA analysis and PRA filing preparation

**Proposal, 30 November 2026.** Give each package an optional local Model Context Protocol (MCP) server. An analyst connects the server they use to their agent and selects the runs or returns it may read. The package computes the numbers and verdicts. The agent can ask follow-up questions, explain the evidence and draft commentary for review.

| Analyst's question | Calculator user | Filer user |
| --- | --- | --- |
| What moved since last month? | Reconcile two saved calculation runs, rank the exposures behind the change and inspect their inputs. | Compare a specified reported RWA total across two returns and drill into its component cells. A detail file can add business-unit or source contributions. |
| Why is this number here? | Trace a supported COREP cell to its contributing exposure legs. | Show the fact at its taxonomy address, how a rule used it and, when supplied, its source lines. |
| What needs attention before filing? | Report calculation findings where available and, for a supported Basel 3.1 PRA001 run, figures the filing adapter could not place and the stage at which validation stopped. | Validate a return from any producer, investigate the blocking findings and compare a corrected draft with the original. |

## Calculator workflow

**“Explain the September to October movement in consolidated credit RWA. Which exposures should I review first?”**

1. A proposed `list_runs` returns the available closes with date, entity, consolidation basis, currency and framework. The analyst selects explicit prior and current run IDs, including the revision when a month has been restated. Read saved result Parquet and run metadata through a read-only catalogue. Support explicitly retained month-end snapshots because the existing UI index keeps only ten entries and can reclaim older run directories.
2. A new `explain_movement(prior_run, current_run, group_by, limit)` starts with the RWA measure on each run summary and checks that the populations are comparable. Show basis changes explicitly. A different entity, currency or regime needs a separately labelled comparison. Match exposures on a stable source reference and aggregate split legs before comparing. Show amounts present only in the prior month, only in the current month and in both. An unmatched reference earns a description such as “current only” until a booking event or source crosswalk confirms new business.
3. For matched exposures with positive exposure at default (EAD), a first release can split the change into balance and effective RWA density. Define density as RWA divided by EAD at the matched exposure grain. With a balance-first convention, the balance contribution is the change in EAD times opening density. The density contribution is closing EAD times the change in density. The two sum to the matched RWA change. Show zero-EAD cases, ambiguous identities and any portfolio-only adjustments separately. Reconcile opening RWA plus the signed contributions to the closing total on the selected basis. Larger positive and negative movers, the contribution of everything outside the displayed list, and any unexplained difference should all be visible.
4. A proposed `explain_exposure` shows prior and current EAD, risk weight, class, approach and available PD, LGD, collateral and FX evidence. A change in PD is an observation. A claim that it *caused £X* needs a controlled recalculation with the other inputs held fixed and a stated ordering for interactions. At template level, reuse `analysis.return_recon.decompose_cell` and `cell_pairs` for supported additive cells. They already distinguish population, row movement, sheet movement and measurement, and check the sum against the reported cell. Class migrations can explain two large offsetting movements while the portfolio total holds steady.

The existing `DualFrameworkRunner.compare` uses the same input portfolio twice. Its CRR-to-Basel-3.1 waterfall answers a change-of-rules question. The two-period IRB flow templates CR8 and C 08.04 already supply opening, closing and a residual. In the repository’s CR8 test, RWA goes from 1,000,000 to 1,150,000 and all 150,000 appears in “Other”. The six named driver rows are blank. The proposed monthly analysis produces management commentary with its own evidence. Populating regulatory flow rows would require evidence appropriate to each row. [Return reconciliation](return-reconciliation.md) · [Report-cell lineage](../features/report-cell-lineage.md)

For a calculator-only filing review, expose the service behind `/filing/status` as `filing_status(run_id, entity_identifier)`. A non-zero figure without a taxonomy cell can stop the process before the rule engine runs. The reply should name the template, amount and mapping reason and tell the analyst which checks have run. A DQ warning on a calculation and an Error on a filed fact need different follow-up.

## Filer workflow

**“What blocks this PRA001 draft, where did the largest break originate, and did the revised file fix it?”**

| Proposed tool | Result the analyst receives |
| --- | --- |
| `validate_return(return_id, submission_date, accuracy)` | Read the selected XBRL, Parquet, CSV or supported Excel input through `open_source`. Pass the resolved release and reader findings to the existing validation engine. Return its `BLOCKED`, `INCOMPLETE` or `CLEAN` verdict, blockers, warnings and completeness reasons. Record the accuracy and the submission date used for the Bank’s deny list. |
| `explain_finding(validation_id, finding_id, breakdown)` | Return the rule, effective severity, evaluation, signed gap, rounding allowance and cells on each side, including defaulted values. Include publisher-issue notes with the engine verdict. When the file carries breakdowns, use `workflow.attribution.attribute` to show the contributions and unexplained amount. With a plain XBRL return, the evidence ends at the reported facts. |
| `compare_returns(prior_id, current_id, purpose)` | For a revision of the same close, reuse the existing cell and rule comparison. For a new period, add a mode that checks entity, currency, module and taxonomy compatibility, expects a different date and compares a selected RWA measure. Preserve missing versus reported zero, filing indicators, units and rounding. Use additive, non-overlapping children of the selected total to explain movement. Summing a template’s totals and detail would count the same money several times. |
| `preview_adjustments(return_id, changes)` | Apply reasoned changes to an in-memory draft using `workflow.adjustments.apply_adjustments`. Revalidate with the same settings and show cleared, persistent and newly introduced findings plus both overall verdicts. A corrected source extract can go through the same comparison. The preparer can then use the existing build, sign-off and verification workflow. |

In a synthetic PRA001 detail file, rule `boe_b0471` failed at four places. Each showed the same £100,000 gap from Asset Finance, where collateral had been deducted twice. Summing those occurrences would misstate the size of the issue. Replacing only that unit’s source rows with their corrected fixture values and rerunning at the same settings moved the rule to `PASS` and the return from `BLOCKED` to `INCOMPLETE`. An agent can tell the preparer exactly what their correction resolved and what still needs review. The PRA gateway gives the final acceptance decision. [Filer validation, evidence and adjustments](../rwa-filer/index.md) · [Publisher issues](../rwa-filer/publisher-issues.md)

## Using the dashboard and agent together

**Implemented for the filer dashboard.** Start `uvx rwa-filer dash --mcp`, expand **Connect agent**, and configure the local Streamable HTTP connection. The analyst can connect before opening a file, share individual returns from the picker or Overview, and withdraw each one. The agent and the browser read the same working revision and validation from `Workspace.working(opened)`. [Dashboard guide](../rwa-filer/dash.md#connect-an-agent-to-the-open-dashboard)

**Implemented for standalone filer sessions.** A client can launch `uvx rwa-filer mcp --root DIRECTORY` over stdio, discover files, open returns and inspect validation findings and reported cells. Opening a corrected file gives it a new return ID. [Agent setup and example](../rwa-filer/index.md#review-returns-through-an-agent)

The remaining proposals include movement attribution, adjustment previews and a calculator connection for selected run IDs.

## Packaging and evidence

- **Installation.** Include the filer MCP runtime in the base distribution so `uvx rwa-filer mcp` can serve standalone files over stdio and `uvx rwa-filer dash --mcp` can share a dashboard session. The calculator can provide `rwa-calc-mcp` through its own MCP extra. Each server uses its package’s Python services. The calculator retains its existing library dependency on the filer. The filer server installs and runs in an environment without the calculator. [Workspace and packages](../development/workspace.md)
- **Data access.** Configure the local folders when registering the server. Tools take opaque run or return IDs and bounded filters for class, approach, template, rule or severity. Fetch aggregates first and page detailed evidence on demand. The local process can read the book, while tool replies enter the agent’s model context. Configure the permitted level of detail for the chosen local or hosted model, including whether exposure identifiers may leave the workstation.
- **Reproducibility.** Include input fingerprints, package and rule versions, date, units, basis, filters, counts and evidence references with results. Use the filer’s versioned evidence export for full traces. Capture immutable identities for retained calculator snapshots because the UI reuse fingerprint is based on file metadata. Report unavailable fields on older runs explicitly.
- **Using both.** Let the analyst register both servers. A finding in a calculator-generated return can link to a calculator run and cell via the existing `reporting.filing` adapter. Record the source run, return fingerprint and coordinate mapping when generating the draft. Resolve that link only for matching artifacts and supported cells. A third-party return remains fully usable in the filer.

For standalone file access, a desktop client that accepts `mcpServers` can use the filer entry below. The calculator entry illustrates the proposed calculator command.

```json
{
  "mcpServers": {
    "rwa-calculator": {
      "command": "rwa-calc-mcp",
      "args": ["--root", "/reporting/month-end/calculations"]
    },
    "rwa-filer": {
      "command": "uvx",
      "args": ["rwa-filer", "mcp", "--root", "/reporting/month-end/returns"]
    }
  }
}
```

## First pilot

Start the filer pilot with validation and one finding drill-down. Use the Asset Finance example to verify that an agent can name the unit, show the supporting cells and distinguish fixing one rule from clearing the return. Compare its results with the CLI on the same file and settings. Repeat with an XBRL-only file to verify what the agent says when source lines are unavailable.

With the dashboard and agent connected, draft a correction in the browser and ask the agent about the same rule. Verify that both report the same working verdict, that the reply identifies the revision, and that the browser and agent reuse the validation for that revision. Open another return in a second tab and verify the agent stays with the return the analyst shared.

For the calculator pilot, retain two closes for one entity and ship the signed RWA bridge and exposure drill-down. Ask an analyst to reproduce the reported totals and the largest movers from the cited evidence. Include an exited class, a guarantee split, a changed risk weight, a zero-EAD exposure and an unmatched identifier. The bridge must tie to both saved totals within a stated rounding tolerance and disclose any amount lacking a driver. Exercise each server in its own installation before testing the optional hand-off between them.
