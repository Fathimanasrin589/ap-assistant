# Rulebook: ap-assistant

These rules are **binding** for everyone working on this repo, humans and AI assistants alike.
Every rule has an ID. Code, tests, PRs and commit messages cite these IDs, for example
`R-GIT-05`. If a rule blocks something you need, don't work around it: change the rule here,
write an ADR in `docs/decisions/`, and get the project lead to agree.

**Team.** Two developers, Fathima Nasrin and Nandhana, build this repo. The project lead is
Nishin (`@nishinmb`), who is not in the repository yet. Until he joins, a decision that these
rules give to the project lead is taken by both developers together and reported to him.

**Decided on 2026-12-23 by both developers:** pull requests without review. Every change still
goes through a PR into `develop`, so GitHub runs the checks before it lands, but no approval is
needed: the author merges their own PR once the checks are green (R-GIT-06, R-GIT-07). To be
reported to the project lead.

The non-negotiable engineering rules (never guess a value, money as `Decimal`, unposted only,
safe import, always unlock the group, variance 0.00, module boundaries, secrets) are in
`CLAUDE.md` for now. They get IDs here as the design is turned into rules.

---

## Git and workflow (R-GIT)

Two developers work in this repository. The full rulebook with commands and examples is
[GIT_WORKFLOW.md](GIT_WORKFLOW.md).

**These rules are self-enforced** until the GitHub plan enforces branch rules
(GIT_WORKFLOW.md §9). Until then:
- everyone keeps every R-GIT rule themselves;
- AI assistants check them with the §11 checklist (R-GIT-12).

| ID | Rule |
|---|---|
| **R-GIT-01** | **Commit under your own identity.** Use your own GitHub account and a real name. Never commit as someone else, and never share accounts. On a machine with several accounts, bind this folder with a folder-scoped `includeIf` instead of changing the global git config. |
| **R-GIT-02** | **Branches.** `main` holds released, tagged versions. `develop` holds the next release and is always green. All work happens on short-lived `<type>/<task>-<slug>` branches from `develop` (types: feat, fix, docs, refactor, test, chore; `hotfix/` from `main`), in lowercase with hyphens. One branch = one task = one PR. |
| **R-GIT-03** | **No direct pushes, no rewriting shared history.** `main` and `develop` change only through pull requests. Never `--force`. `--force-with-lease` is allowed only on your own work branch. |
| **R-GIT-04** | **Commit subjects and PR titles** are imperative, sentence case, at most 72 characters, without a type prefix ("Add PO receipt line lookup"). The body says why, citing rule IDs, ADRs and open questions, and names the task (`Task: 16`). Never write a bare `#16` for a task: GitHub links it to PR or issue 16. One logical change per commit. |
| **R-GIT-05** | **Before pushing,** run the full check list: `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run ap-schema --check && uv run pytest`. |
| **R-GIT-06** | **Merging into `develop`** goes through a PR and needs: **green CI** (`checks`), the branch up to date, and docs/ADRs updated in the same PR. **No review or approval is required:** the author merges their own PR with **squash merge** once CI is green. Never merge while CI is red or still running. |
| **R-GIT-07** | **Sensitive areas** (GIT_WORKFLOW.md §4): `ap_core` contracts and money, `schemas/`, the import state machine, the Epicor adapter (`ap_epicor`), credentials and the Epicor connection, the audit trail, RULES.md and ADRs, `.github/`. With no reviewer, the **author** goes through the §4 sensitive-area checklist before merging and writes "Sensitive-area checklist done" in the PR description. Either developer may still ask the other to look at a PR. When the project lead joins the repository, he may make his review as code owner (`.github/CODEOWNERS`) required again. |
| **R-GIT-08** | **Releases** go through a `develop` → `main` PR (merge commit) and an annotated `vX.Y.Z` tag (semantic versioning; MAJOR for a breaking contract or API change). `CHANGELOG.md` → *Unreleased* is updated by every behaviour-changing PR. **Hotfixes** branch from `main`, are tagged, and are merged back into `develop` at once. Tags are never moved or deleted. |
| **R-GIT-09** | **Never commit** secrets, `.env`, Epicor API keys or passwords, credentials, real supplier invoices or customer data, or local runtime data (`var/`, `.venv/`, logs). **A leaked secret is rotated first.** Removing it from history is the project lead's decision. |
| **R-GIT-10** | **Dependencies** are changed only with `uv add`/`uv remove`. `pyproject.toml` and `uv.lock` are committed together. `uv.lock` and `schemas/` are never hand-edited or hand-merged: regenerate them. |
| **R-GIT-11** | **A contract change** (the canonical invoice model or the AP Invoice Extractor API) is labelled `contract-change`, needs a version bump and an ADR, and is announced to the AP Invoice Extractor team before it merges. |
| **R-GIT-12** | **AI assistants** work only on work branches. They go through the checklist in GIT_WORKFLOW.md §11 before every change, commit, push and PR. While GitHub doesn't enforce the branch rules, the assistant is the check: when a rule blocks a step, it stops and asks its developer. Assistants commit, push and open PRs only when their developer asks, always with the `Co-Authored-By` trailer. They never push directly to `main`/`develop`, never approve a PR, merge a PR only when their developer asks **and** CI is green, never enable auto-merge, and never skip hooks (`--no-verify`). The developer who opens the PR is responsible for the code. |
| **R-GIT-13** | **Every change starts from a task.** Tasks are numbered in the work split of the design doc *Epicor AP invoice adapter: design* (#1–#26); work outside it takes the next free number, agreed between the developers. GitHub issues are optional, for bugs found later. The branch name carries the task number; the PR title carries none, and the PR description names the task. Merged branches are deleted. |
| **R-GIT-14** | **Repository settings** (branch rulesets, required checks, merge methods, code owners, secret scanning) are kept as described in GIT_WORKFLOW.md §9. Changing them needs the project lead (until he joins: both developers). |
