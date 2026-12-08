---
name: sql-engineering
description: Write, modify, optimize, or review SQL using the active database dialect and project conventions. Use for query work; use the migration workflow for DDL or data writes.
---

# SQL Engineering

Use this skill for SQL query development, data analysis, query review, and performance work. Discover the database engine/version, schema, naming conventions, migration tooling, and query parameterization pattern from the active project. Do not assume PostgreSQL or another dialect.

## Workflow

1. Read project instructions and inspect the relevant DDL, query callers, data definitions, indexes, tests, and current diff. Confirm whether the request is read-only analysis or a schema/data change.
2. Define expected semantics before editing: grain, keys, filters, time zones, null behavior, duplicate handling, units, and aggregation rules. Check project-owned metric definitions before interpreting business data.
3. Write explicit, readable SQL. Break complex logic into small named CTEs (one clear grain per CTE) instead of deeply nested subqueries, avoid `SELECT *` in production queries/views, use stable joins and clear aliases, parameterize values, and make null/zero behavior deliberate.
4. Write efficient, dialect-accurate SQL: filter early before large joins or window functions, keep predicates sargable, and pre-aggregate or deduplicate (`DISTINCT ON` in PostgreSQL; `ROW_NUMBER()` CTE in T-SQL/MS SQL) before joining rather than masking fan-out with `SELECT DISTINCT`. On MS SQL Server, use `NVARCHAR` for Unicode/Vietnamese text, `AT TIME ZONE 'SE Asia Standard Time'` for `Asia/Ho_Chi_Minh`, and avoid `WITH (NOLOCK)` on financial/reconciliation queries. Use the engine's supported plan tools safely (`SHOWPLAN` / `SET STATISTICS IO, TIME ON` in T-SQL; avoid `EXPLAIN ANALYZE` on costly/mutating statements).
5. For DDL, migrations, or data writes, hand off to `safe-database-change` and follow the project's migration, authorization, compatibility, and rollback rules. A query skill does not authorize schema changes or production writes. Use `python3 scripts/check_sql_safety.py <query.sql>` from this skill's `scripts/` directory to verify read-only SQL files.
6. Validate results against known examples, constraints, row counts, or reconciliations. Update related callers, tests, and documentation when the contract changes.

## Completion

Report the dialect/target verified, query or object changed, correctness/performance checks performed, and any assumptions or risks. Never claim a plan or query result was observed unless it was run and inspected.

## Handoff

Return a compact handoff to the orchestrator when another capability is needed: goal/target, verified evidence, work/checks completed, exact next owner/action, and blockers. Do not repeat completed work. For schema or persistent data changes hand off to `safe-database-change`; for pipeline discrepancies use `data-pipeline-analysis`; for application integration use `python-engineering`.

## Learning

For non-routine work, search this skill's `references/lessons.md` only for a relevant edge case. Add one concise, verified lesson only when it would change future decisions; keep project-specific facts in the project adapter. Do not record secrets, personal data, transient state, or guesses. Promote repeated lessons into this skill and prune stale or duplicate notes.

