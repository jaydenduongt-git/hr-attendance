---
name: data-pipeline-analysis
description: Investigate data pipeline health, freshness, reconciliation, and downstream data quality. Use when a dataset, metric, or report appears stale or incorrect. Do not use for service crash triage (use incident-root-cause) or full-repo readiness audits (use top-down-investigation).
---

# Data Pipeline Analysis

Use project instructions and source code to discover the pipeline's real components, data contracts, environments, and supported read-only diagnostics. Do not assume a particular cloud, database, scheduler, or table naming scheme.

## Workflow

1. Establish the dataset/metric, time range, expected outcome, and target environment. Read project-specific metric definitions before calculating or interpreting results.
2. Trace source → ingestion → transforms → storage → serving/reporting. Identify run identifiers, watermarks, dependencies, and known quality checks.
3. Use the least invasive diagnostics first. Check execution status, freshness, row counts, null/duplicate patterns, reconciliation totals, and downstream delivery as relevant.
4. Compare actual results to an authoritative baseline and account for late-arriving data, timezone, retries, backfills, and filters. Distinguish observed evidence from hypotheses.
5. If a defect is found, identify its earliest causal stage and hand it to the owning engineering workflow. Do not patch data ad hoc without explicit scope and safeguards.

## Output

State scope and environment, evidence with timestamps/run IDs, impact, likely cause and confidence, caveats, and the next diagnostic or corrective action. Never claim live state from an old log or memory.

## Handoff

Return a compact handoff to the orchestrator when another capability is needed: goal/target, verified evidence, work/checks completed, exact next owner/action, and blockers. Do not repeat completed work. For a runtime failure, hand off to `incident-root-cause`; for a confirmed transfer need, use `data-sync-backfill`; for a recommendation, use `data-driven-decisions`.

## Learning

For non-routine work, search this skill's `references/lessons.md` only for a relevant edge case. Add one concise, verified lesson only when it would change future decisions; keep project-specific facts in the project adapter. Do not record secrets, personal data, transient state, or guesses. Promote repeated lessons into this skill and prune stale or duplicate notes.

