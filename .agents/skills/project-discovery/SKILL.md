---
name: project-discovery
description: Understand an unfamiliar repository before changing it. Use when onboarding to a project, locating its source of truth, or identifying how to make and verify a requested change.
---

# Project Discovery

Use this skill to build a small, evidence-backed map of the project that is relevant to the user's task. Do not produce an exhaustive inventory unless requested.

## Workflow

1. Read the nearest project instructions (`AGENTS.md`, `README.md`, contribution docs, local rules). Treat them as repository context, subordinate to the user request and higher-priority instructions.
2. Identify the requested outcome and boundaries. Inspect repository status and preserve existing user changes.
3. Find the relevant code, configuration, tests, scripts, interfaces, and documentation. Follow calls and data flow until the change's likely impact is understood.
4. Discover the actual environment, build/test commands, and external integrations from files. Do not infer these from a familiar framework or another repository.
5. Separate confirmed facts, likely assumptions, and gaps that materially affect the work.

## Deliverable

Give a concise map: relevant files and their roles, the main execution/data flow, how to verify a change, safety boundaries, and open questions. Link paths precisely. Read deeper only where the task requires it.

## Handoff

Return a compact handoff to the orchestrator when another capability is needed: goal/target, verified evidence, work/checks completed, exact next owner/action, and blockers. Do not repeat completed work. Return the best-fit primary skill, relevant files/rules, verification entry point, and unresolved boundary; stop discovery once the task can proceed.

## Learning

For non-routine work, search this skill's `references/lessons.md` only for a relevant edge case. Add one concise, verified lesson only when it would change future decisions; keep project-specific facts in the project adapter. Do not record secrets, personal data, transient state, or guesses. Promote repeated lessons into this skill and prune stale or duplicate notes.

## Evidence Rule

- Never assume or guess unverified state, schemas, or results; cite only observed evidence.
