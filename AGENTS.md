# Agent Instructions

Read `README.md` first for architecture, repository map, local setup, environment and secret names, CI/CD, persistent state guardrails, and rollback instructions. Do not duplicate `README.md` facts here.

## Universal Execution Norms

1. **Repo as single source of truth:** Verify facts from repository files before editing or deploying. Never fabricate URLs, commands, or IDs.
2. **Secret hygiene:** Never print, echo, log, or commit any API key, token, password, or `.env` file. Reference secret names only.
3. **Verify before pushing:** Run the repository build, lint, and test commands documented in `README.md`.
4. **Keep docs synchronized:** Update `README.md` in the same change whenever architecture, commands, workflows, or env/secret names change.
5. **Safe git operations:** Never force-push the default branch.
6. **Clean prose:** Avoid em dashes and en dashes in documentation and user-facing copy.
