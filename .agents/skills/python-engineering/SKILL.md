---
name: python-engineering
description: Implement, debug, refactor, or review Python code using the active project's runtime and quality conventions. Use for Python changes or code review.
---

# Python Engineering

Use this skill for Python implementation and review. First discover the repository's Python version, dependency manager, architecture, lint/type/test commands, and local rules. Do not assume a framework or impose conventions from another project.

## Workflow

1. Read project instructions and inspect the target module, its callers, adjacent tests, and current diff. Preserve unrelated user changes.
2. Confirm the intended behavior and public contracts: inputs, outputs, exceptions, side effects, compatibility, and performance expectations.
3. Make the smallest complete change that matches existing project patterns (no untracked `TODO`/`shortcut:` hacks). Keep functions small and single-purpose with shallow nesting (prefer early returns), avoid duplicated logic or dead code, handle boundary and failure cases explicitly, and use types/docstrings where they improve the contract.
4. Write efficient Python: avoid N+1 database/API loops (prefer batched queries, bulk upserts, and `set`/`dict` lookups over $O(n^2)$ scans), and stream or chunk large datasets instead of loading unbounded collections into memory.
5. Protect secrets and untrusted input. Parameterize database queries, validate external data at boundaries, use timeouts for network/process calls, and avoid silently swallowing errors.
6. Use suitable numeric types for the domain: preserve exactness for money and quantities when required; do not introduce lossy float conversions into precise calculations.
7. Add or update focused tests for behavior changes. Run relevant lint (matching CI config, e.g., `ruff check`), type, and test checks **after the final edit**. Inspect the final diff and explicitly report any check that could not run.

## Boundaries

Do not add dependencies, change public APIs, modify generated/vendor files, or perform external writes unless the request requires it. Do not treat a test or script default as proof of the target environment.

## Completion

Summarize behavior changed, affected interfaces, observed verification output (exact commands and pass/skip counts), and remaining limitations. Never claim 100% completion or accuracy if any lint, test, or CI check was skipped or unverified.

## Handoff

Return a compact handoff to the orchestrator when another capability is needed: goal/target, verified evidence, work/checks completed, exact next owner/action, and blockers. Do not repeat completed work. For substantive SQL changes use `sql-engineering`; for schema migrations use `safe-database-change`; for broader risk review use `change-impact-review`.

## Learning

For non-routine work, search this skill's `references/lessons.md` only for a relevant edge case. Add one concise, verified lesson only when it would change future decisions; keep project-specific facts in the project adapter. Do not record secrets, personal data, transient state, or guesses. Promote repeated lessons into this skill and prune stale or duplicate notes.

## Evidence Rule

- Never assume or guess unverified state, schemas, or results; cite only observed evidence.

