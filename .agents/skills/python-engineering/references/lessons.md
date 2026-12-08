# python-engineering Lessons

Search this file only when the current task matches a known edge case. Add concise, verified, transferable findings that change future decisions. Keep project-specific information in the local project adapter. Never record secrets, personal data, transient state, or unverified assumptions. Promote repeated lessons into `SKILL.md` and prune obsolete or duplicate entries.

- **Avoid nested thread pools inside rate-limited callbacks:** Fetch summary pages first, then run one bounded `ThreadPoolExecutor` at `max_workers` for detail enrichment instead of spawning nested executors inside an `on_page` callback that already holds a rate-limit semaphore.
- **Standalone CLI `sys.path` guard:** Scripts invoked directly as `python scripts/foo.py` do not put the repo root on `sys.path`; insert `Path(__file__).resolve().parents[1]` before importing project packages.
