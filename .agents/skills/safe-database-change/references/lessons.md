# safe-database-change Lessons

Search this file only when the current task matches a known edge case. Add concise, verified, transferable findings that change future decisions. Keep project-specific information in the local project adapter. Never record secrets, personal data, transient state, or unverified assumptions. Promote repeated lessons into `SKILL.md` and prune obsolete or duplicate entries.

- **Phone numbers, codes, and delimited strings must be `TEXT`:** Never type phone numbers or external codes as `DOUBLE PRECISION` (loses leading zeros and fails `COPY` on `"0886... / 0795..."`); widen via numbered migration and update the canonical base DDL.
- **Assert exact SQL column names in mocked tests:** Mocked `INSERT INTO` unit tests must assert target column identifiers (`"severityLevel"`, `"errorMessage"`) as well as parameter values so column-name mismatches fail in CI, not in production.
