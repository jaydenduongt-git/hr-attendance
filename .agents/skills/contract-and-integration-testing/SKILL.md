---
name: contract-and-integration-testing
description: Design unit, PostgreSQL integration, dbt singular/generic, and replay/idempotency test suites that prevent false passes and fixture drift. Use for test architecture, CI test gates, or quality engineering.
---

# Contract & Integration Testing

Use this skill when building or auditing test suites across Python, SQL, and dbt to ensure tests catch real regressions.

## Workflow

1. **Match test layer to risk:**
   - **Unit tests:** Pure transforms, config parsing, routing/gate logic (fast, zero external deps).
   - **Integration tests:** Real PostgreSQL/container runs verifying DDL, migrations, `camelCase` quoting, UTF-8 round-trips, and query plans.
   - **Contract & replay tests:** Idempotent double-runs, schema-drift handling, and source-to-mart reconciliation.
2. **Eliminate false passes & fixture drift:**
   - Never rely on vacuous assertions (tests that pass on empty tables/mocks without exercising real branches).
   - Test both happy paths and failure/boundary cases (malformed inputs, nulls, `0` rows, punctuation/name variants, timeouts) against live-shaped schemas.
3. **Verify with live proof & latency budget:** Run the full lint + unit + integration/dbt suite after the final edit, check for test runtime regressions, and report exact counts (passed, failed, skipped—and why skipped).

## Hard Boundaries

- Never relax assertions or delete failing tests to make CI green.
- Never report mocked or filtered test runs as full end-to-end passes.
- Never assume or guess unverified state, schemas, or results; cite only observed evidence.
