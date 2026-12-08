# data-pipeline-analysis Lessons

Search this file only when the current task matches a known edge case. Add concise, verified, transferable findings that change future decisions. Keep project-specific information in the local project adapter. Never record secrets, personal data, transient state, or unverified assumptions. Promote repeated lessons into `SKILL.md` and prune obsolete or duplicate entries.

- **API vs Web UI export count gaps:** When API counts exceed Web UI Excel export counts, group missing active records by `branchId` / `branchName` (or permission scope) before assuming export truncation — Web UI users often lack branch permissions that API service accounts hold.
