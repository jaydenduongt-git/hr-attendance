---
name: safe-database-change
description: Design and implement a database schema or migration change with compatibility, integrity, rollback, and environment safety. Use for DDL or persistent data changes.
---

# Safe Database Change

Use the project own migration framework, schema conventions, and access controls. Do not assume PostgreSQL, naming style, or a migration tool until verified.

## Workflow

1. Read project instructions and inspect the current schema, migration history, consumers, and database target. Confirm the requested scope.
2. Design a minimal migration that handles existing data, constraints, indexes, locking (`lock_timeout` / `SET LOCK_TIMEOUT`), application/SQL Server Agent job compatibility, and rollback/recovery. On MS SQL Server, wrap DDL/data steps in `SET XACT_ABORT ON` transactions where supported and prefer additive expand/migrate/contract steps.
3. Make migrations repeatable only when that is the project convention; do not hide partial failures with broad exception handling. Add grants/policies and update dependent views/queries/tests as required.
4. Validate first against the approved development/test target. Inspect the generated SQL (or run `python3 scripts/check_migration_hygiene.py <file.sql>` from this skill's `scripts/` directory) and expected data effects before a live write.
5. Apply to shared or production environments only when explicitly requested and authorized. Verify schema state and representative dependent behavior afterward.

## Completion

Report the migration files, compatibility and rollback approach, target actually used, verification results, and any unapplied steps. Never describe a planned migration as applied.

## Handoff

Return a compact handoff to the orchestrator when another capability is needed: goal/target, verified evidence, work/checks completed, exact next owner/action, and blockers. Do not repeat completed work. Use `sql-engineering` for query authoring/performance and `change-impact-review` for cross-interface review. Hand deployment to `deploy-and-release` only when requested.

## Learning

For non-routine work, search this skill's `references/lessons.md` only for a relevant edge case. Add one concise, verified lesson only when it would change future decisions; keep project-specific facts in the project adapter. Do not record secrets, personal data, transient state, or guesses. Promote repeated lessons into this skill and prune stale or duplicate notes.

