<!--
Title = the squash-commit subject: imperative, sentence case, <= 72 chars, no prefix.
Example: "Add PO receipt line lookup". See docs/GIT_WORKFLOW.md §2.
-->

## What and why

Task: <!-- the task number from the work split, e.g. "Task 2". Don't write "#2": GitHub links that to PR/issue 2. -->

<!-- What changes for finance users / operators, and why. -->

## How it was tested

<!-- New/changed tests (fakes, httpx.MockTransport), manual steps, opt-in epicor_live test if any. -->

## Rules, contracts and docs

- Rule IDs touched (docs/RULES.md, CLAUDE.md non-negotiables):
- Docs changed:
- ADR added/updated:
- Schemas changed (`schemas/`, regenerated with `ap-schema --write`):

## Checklist

- [ ] One task, one branch, one PR; branch is up to date with `develop`
- [ ] Full check list passes locally (ruff, ruff format, mypy, lint-imports, ap-schema --check, pytest)
- [ ] Tests cover the change, including failure paths; no test calls Epicor
- [ ] Only my own files changed (docs/GIT_WORKFLOW.md §13), or the owner knows about this PR
- [ ] Docs updated with the behaviour
- [ ] `CHANGELOG.md` → **Unreleased** updated (if behaviour changed)
- [ ] Contract change? Schemas regenerated, version bump + ADR, AP Invoice Extractor team informed (R-GIT-11)
- [ ] Dependencies changed? `pyproject.toml` and `uv.lock` committed together
- [ ] No secrets, Epicor credentials, `.env`, `var/`, logs or real supplier invoices in the diff
- [ ] AI-assisted commits carry the `Co-Authored-By` trailer
- [ ] Sensitive area (docs/GIT_WORKFLOW.md §4)? I went through the sensitive-area checklist: "Sensitive-area checklist done"
- [ ] CI is green before I merge (no review needed)

## Risk and rollback

<!-- What could break (money, Epicor import, group lock, audit)? How to undo it? -->

## Merge

<!-- Work branch -> develop: Squash and merge. Release or back-merge PR: Create a merge commit. -->
Merge with: **Squash and merge**
