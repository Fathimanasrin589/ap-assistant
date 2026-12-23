# Git and repository rulebook

This page is how everyone works in this repository. The short rules are R-GIT-01..R-GIT-14 in
[RULES.md](RULES.md#git-and-workflow-r-git), and this page explains them. They apply equally to
people and to AI assistants working for them.

**In one paragraph:**
- `main` holds released versions and `develop` holds the integrated next version. Nobody pushes
  to either directly.
- Every change starts on a short-lived branch from `develop` and comes back through a pull
  request.
- A PR merges after green CI and updated docs; no review is needed (decided 2026-12-23). The
  author squash-merges it.
- Releases go from `develop` to `main` through a release PR and a tag. Hotfixes start from
  `main` and are merged back.
- Secrets, real supplier invoices and local runtime data never enter git.

Two helper scripts do the routine steps for you (§12):
`python tools/git_start_task.py <type> <task> <slug>` and
`python tools/git_finish_task.py [--pr]`.

---

## 1. Branches

"Protected" means changed only through pull requests. GitHub enforces this once §9.2 is on;
until then, everyone keeps to it themselves.

| Branch | Holds | Who writes to it | Protected |
|---|---|---|---|
| `main` | Released versions only; every commit is tagged `vX.Y.Z` | Release PRs from `develop`; hotfix PRs | Yes |
| `develop` | The next release, always green and runnable | PRs from work branches (squash merge) | Yes |
| `feat/…`, `fix/…`, `docs/…`, `refactor/…`, `test/…`, `chore/…` | One piece of work | Its author (plus pair programmers) | No |
| `hotfix/…` | An urgent fix to a release | Its author; branched from `main` | No |

**Naming:** `<type>/<task-number>-<short-slug>`, in lowercase with hyphens. The task number
comes from the work split (§10). For example, `feat/16-receipt-lines`, `fix/23-tax-rounding`,
`docs/27-git-rules-two-developers`.

**One branch = one task = one PR.**

**Lifetime:**
- Keep work branches short: days, not weeks.
- Bring `develop` into your branch at least daily while you work (§3).
- The branch is deleted when its PR merges; turn on GitHub's auto-delete (§9).
- Don't reuse a merged branch. Start a new one.

**Long or large work:**
- Split it into several PRs that each leave `develop` green.
- Hide unfinished behaviour behind a setting that defaults to off, instead of keeping a branch
  open for weeks (§13).

## 2. Commits

**Subject line (R-GIT-04):**
- imperative and sentence case, at most 72 characters;
- no trailing full stop and no type prefix;
- examples: "Add PO receipt line lookup", "Fix tax rounding on misc lines".

**Body:**
- Leave a blank line after the subject, then explain **why**, not what; the diff shows what.
- Cite the rule IDs, ADRs and open questions involved, for example "R-GIT-05", "ADR 0001".
- Wrap the body at 72 characters.

**Trailers**, at the end:
- `Task: 16` for the task. Don't write a bare `#16` for a task: GitHub turns it into a link to
  PR or issue 16, which is a different thing. Use `Refs: #N` only for a real GitHub issue.
- `Co-Authored-By: <name> <email>` for pair programming. **AI assistants always add their
  trailer** (R-GIT-12).

**One logical change per commit**, so the work branch can be reviewed commit by commit. Squash
merging (§4) later turns the whole PR into one commit on `develop`; its subject is the PR title,
so **PR titles follow the same subject rules**.

Never commit generated runtime files: `var/`, `.venv/`, logs, `*.db`. The `.gitignore` covers
them; don't force-add.

## 3. Keeping a branch up to date

Rebase on `origin/develop` **every morning** and **before opening a PR**, and whenever GitHub
says the branch is out of date. `tools/git_finish_task.py` does this for you.
- **Rebase** while the branch is yours alone:
  ```bash
  git fetch origin
  ```
  ```bash
  git rebase origin/develop
  ```
  ```bash
  git push --force-with-lease
  ```
- **Merge** `develop` into the branch when someone else also works on it. Never force-push a
  branch others have pulled.
- `--force` is never used. `--force-with-lease` is allowed only on your own work branch, and
  never on `main` or `develop` (R-GIT-03).

**Conflicts in `uv.lock`:** take `develop`'s version, then regenerate the lock. Never hand-merge
`uv.lock`.
```bash
git checkout --theirs uv.lock
```
```bash
python -m uv lock
```
(During a rebase "theirs" is your own commit being replayed, and "ours" is `develop`. Either way
the regenerated lock is what counts: `uv lock` rebuilds it from the `pyproject.toml` files.)

**Conflicts in `schemas/*.json`:** never merge them by hand. Regenerate them from the models with
`python -m uv run ap-schema --write`.

## 4. Pull requests

**Open one when:**
- the branch does one thing;
- the full check list passes locally (R-GIT-05):
  ```bash
  python -m uv run ruff check . && python -m uv run ruff format --check . && python -m uv run mypy && python -m uv run lint-imports && python -m uv run ap-schema --check && python -m uv run pytest
  ```
- the docs that describe the behaviour are updated in the same PR.

`ap-schema` arrives with the `ap_core` contract models. Until a package defines that command,
`tools/git_finish_task.py` and CI skip that one step and say so.

Open a **draft** PR early if you want feedback.

**Size:** aim for under ~400 changed lines, not counting generated files (`schemas/`, `uv.lock`).
Split bigger work (§1).

**Description:** fill in the template (`.github/pull_request_template.md`): what and why, how it
was tested, rule IDs touched, the docs, ADRs and schemas changed, the risk, and the merge method.

**Merge requirements for `develop`** (R-GIT-06). Once §9.2 is on, GitHub enforces most of these.
Until then, the author checks them before merging:

| Requirement | Detail |
|---|---|
| CI green | The `checks` job in `.github/workflows/ci.yml`. **Wait for the green tick**: never merge while it is red or still running. This is what tests a change before it lands, also for a laptop that can't run the checks locally |
| Up to date | Contains the latest `develop` |
| Review | **None required** (decided 2026-12-23). For the sensitive areas below, the author goes through the sensitive-area checklist |
| Docs and ADRs | Updated in the same PR when behaviour, rules or contracts change |

Either developer may still ask the other to look at a PR; that is a choice, not a gate.

**Sensitive areas** (R-GIT-07):
- `ap_core` contracts and money (the model, `money.py`, ports, errors) and `schemas/`;
- the import state machine in `ap_orchestrator`;
- the Epicor adapter (`ap_epicor`);
- credentials and the Epicor connection store;
- the audit trail;
- `docs/RULES.md` and ADRs;
- CI and the repository settings files (`.github/`).

**The author's sensitive-area checklist.** With no reviewer, the author of a PR in a sensitive
area goes through this list before merging, and writes "Sensitive-area checklist done" in the PR
description:
- Money stays `Decimal`, compared with `amounts_equal`; no value is guessed or adjusted.
- A contract change (model, port, schema) is deliberate, has regenerated schemas, and is
  announced (R-GIT-11).
- State changes go through the workflow only; IMPORT_SUBMITTED is audited before any Epicor
  call; no blind retry.
- No Epicor posting or delete method is called; the group is always unlocked.
- No secret, key or real invoice; credentials stay in the connection store.
- Tests cover the failure paths, not only the happy path.

When the project lead (Nishin, `@nishinmb`) joins the repository, he may make his review as code
owner in `.github/CODEOWNERS` required again for the sensitive areas.

**Merge method:**
- Work-branch PRs into `develop` are **squash-merged**, so `develop` gets one commit per PR, with
  the PR title as subject.
- Release and back-merge PRs (§6) use a **merge commit**, so release history stays traceable.
- The author merges their own PR once CI is green.
- Merged branches are deleted (GitHub auto-delete, §9).

**Before merging, the author checks:**
- correctness;
- the non-negotiable rules in `CLAUDE.md` and RULES.md: money as `Decimal`, never guess a value,
  unposted only, safe import (audit first, duplicate check, no blind retries), always unlock the
  group, variance 0.00, module boundaries;
- tests for the change, including the failure paths, and that no test calls Epicor;
- no secrets or real data;
- docs updated.

## 5. Versions and the changelog

- **Semantic versioning:** `vMAJOR.MINOR.PATCH`.
  - **MAJOR:** a breaking change to the canonical invoice / AP Invoice Extractor contract, or to
    the orchestrator API that Teams and the web UI use.
  - **MINOR:** new behaviour, such as an import type, an endpoint or an adapter capability.
  - **PATCH:** fixes only.
- **`CHANGELOG.md`** follows the "Keep a Changelog" format.
  - Every PR that changes behaviour adds a line under **Unreleased**, in plain language for
    finance users and operators.
  - At release, the Unreleased section becomes the new version.
- Package versions in `packages/*/pyproject.toml` move together with the release tag.

## 6. Releases and hotfixes

**Release**, done by the release manager (R-GIT-08):
1. On a branch from `develop`, move **Unreleased** in `CHANGELOG.md` to `## [X.Y.Z] - YYYY-MM-DD`
   and bump the package versions. Merge it into `develop` as a normal PR.
2. Open a PR **`develop` → `main`** titled "Release vX.Y.Z", and merge it with a **merge commit**
   once CI is green. Both developers agree on a release before it is merged.
3. Tag the merge commit on `main` with an **annotated** tag, then push the tag:
   ```bash
   git tag -a vX.Y.Z -m "Release vX.Y.Z"
   ```
   ```bash
   git push origin vX.Y.Z
   ```
4. Create the GitHub Release from the tag, pasting the changelog section.

**Hotfix**, for urgent fixes to what is released:
1. Branch `hotfix/<task>-<slug>` from `main`.
2. Fix it, add a test, and add a changelog line under a new PATCH version.
3. PR into `main`; once CI is green and the author has gone through the sensitive-area
   checklist, merge, and tag `vX.Y.Z+1` as above.
4. Immediately open a PR **`main` → `develop`** with a merge commit, so the fix isn't lost.

Tags are never moved or deleted once pushed.

## 7. Secrets, data and what must never be committed

These rules are absolute (R-GIT-09).
- **Never commit:**
  - **secrets**: `.env`, Epicor API keys and passwords, tokens, certificates, client secrets;
  - **real supplier invoices or customer data**: samples and fixtures are synthetic, or have
    every secret and personal detail removed;
  - **local runtime data**: `var/` with its database, stored files and Epicor connection, plus
    `.venv/` and logs.
- **Where secrets live:**
  - the `.env` file, copied from `.env.example`, which holds placeholders only;
  - the Windows Credential Manager (`ap-assistant/epicor`), for the Epicor connection entered
    through `PUT /erp/connection`;
  - a vault in production.
- **If a secret reaches a commit, even an unpushed one:**
  1. **Rotate it first.** Tell the project lead; for Epicor keys, the Epicor admin.
  2. Unpushed: amend or rebase it away.
  3. Pushed: the project lead decides whether to rewrite history. That means coordinating with
     everyone, because rewriting `develop`/`main` needs all clones re-synced. Rotation is what
     actually protects you; deleting the file in a later commit does not.
- Enable GitHub **secret scanning and push protection** where the plan allows it (§9).

## 8. Identity, accounts and machines

- **Your own identity.** Commit with your own GitHub account and a real name. An email you
  control, or your GitHub `noreply` address, is fine. Never commit as someone else, and never
  share accounts (R-GIT-01).
- **Bind this folder to your account** with a folder-scoped include, instead of changing your
  global config. In your global `~/.gitconfig`:
  ```ini
  [includeIf "gitdir/i:C:/path/to/ap-assistant/"]
      path = ~/.gitconfig-ap-assistant
  ```
  The included file `~/.gitconfig-ap-assistant` sets your identity for this folder only:
  ```ini
  [user]
      name = Your Name
      email = you@example.com
  [credential "https://github.com"]
      username = your-github-login
  ```
  Clone with the user name in the URL, because the include doesn't apply during `git clone`:
  `git clone https://<you>@github.com/<owner>/ap-assistant.git`.
  Check it with `git config user.name` inside the clone.
- **Signed commits** (SSH or GPG) are recommended. Required signing can be switched on later in
  the branch rules.
- **Line endings and encoding:** `.gitattributes` stores text as LF, and `.editorconfig` sets
  UTF-8. On Windows, don't override this with `core.autocrlf=true` for this repo. Save files as
  UTF-8 (`encoding="utf-8"` in Python).
- **Dependencies:** add them with `python -m uv add --package <package> <dep>`, and commit
  `pyproject.toml` and `uv.lock` together (R-GIT-10). CI runs `uv sync --locked` and fails on a
  stale lock.

## 9. GitHub settings (repository admin)

These are set in the repository's **Settings**, so somebody with admin rights has to do them.

**What GitHub can enforce depends on the plan:**
- On **GitHub Free**, a private repository owned by a personal account can save rulesets and
  branch protection, but GitHub **does not enforce them**.
- So the settings come in two parts:
  - §9.1 works on any plan;
  - §9.2 takes effect on **GitHub Pro**, a **Team organization**, or a public repository.
- **Until then the branch rules are self-enforced.** People keep them, and AI assistants check
  them for every change with the checklist in §11 (R-GIT-12).
- A rule that GitHub doesn't block still applies.

### 9.1 Set now (works on any plan)

**General → Pull requests:**
- **Allow squash merging:** on, with the default commit message **Pull request title and
  description**. Work-branch PRs use it.
- **Allow merge commits:** on, for release and back-merge PRs only (§6).
- **Allow rebase merging:** off.
- **Automatically delete head branches:** on.

**General → Default branch:** **`develop`**, so new PRs target it and get the PR template.

**Advanced Security:** turn on the **Dependency graph** and **Dependabot alerts**.

**Collaborators:**
- Add each developer as a collaborator, and remove people when they leave.
- Keep `.github/CODEOWNERS` current.

### 9.2 Once the plan enforces rules

**Rules → Rulesets** (or Branches → branch protection), one for **`main`** and one for
**`develop`**:
- Require a pull request before merging, with **0 required approvals** (no review, decided
  2026-12-23). If the project lead later makes his review required, turn on **review from Code
  Owners** for the sensitive paths.
- Require status checks to pass, with the check **`checks`**, and require branches to be up to
  date. This is the gate that replaces the review.
- Block force pushes and deletions.
- **`develop`:** require linear history, which suits squash merging. Leave it off for `main`,
  because release PRs use merge commits.
- Restrict who may bypass to the project lead, for emergencies only, and record the reason in
  the PR.

**Tags:** add a ruleset for `v*` that blocks deletion and updates.

**Security:** enable **secret scanning with push protection** if the plan includes it for
private repositories.

**Access** (a Team organization has roles; a personal repository only has collaborators):
- Developers get **Write**, the project lead gets **Admin**, and read-only stakeholders get
  **Read**.
- Add the code owners to `.github/CODEOWNERS` for the sensitive areas.

## 10. Tasks and planning

- Every change starts from a **task** (R-GIT-13). The tasks are numbered #1–#26 in the work
  split of the design doc *Epicor AP invoice adapter: design*. Work outside the split takes the
  next free number (#27, #28, …), agreed between the two developers.
- Name the work branch after the task: `feat/2-core-contracts`.
- The PR title has **no number** ("Add ap_core contracts"). The description starts with
  "Task 2". GitHub numbers PRs on its own (#1, #2, …), so a PR number rarely equals the task
  number.
- GitHub issues are optional, for bugs found later. A bug then gets the next task number too.
- Suggested PR labels:
  - kind: `bug`, `feature`, `docs`, `chore`;
  - area: `contract-change`, `epicor`, `orchestrator`, `core`, `security`;
  - review: `needs-adr`.
- A `contract-change` PR also needs a heads-up to the AP Invoice Extractor team (R-GIT-11).

## 11. AI assistants (Claude Code and others)

AI assistants follow every rule on this page (R-GIT-12).

**The assistant is the check:**
- Until the plan enforces them, GitHub doesn't enforce the branch rules (§9).
- So the assistant checks every item below itself, at each step.
- When an item fails, it **stops and tells its developer** which rule blocks the step and why.
  The developer decides.
- It never works around a rule because GitHub, git or a hook would let it.

**Before changing anything**
- Read `CLAUDE.md`, `docs/RULES.md` and this page.
- Check where you are with `git status` and `git branch --show-current`:
  - You are **not on `main` or `develop`**.
  - The tree is clean, or every change in it is the developer's work in progress, which you
    leave alone.
- Start from an up-to-date `develop` (or let the developer run `tools/git_start_task.py`):
  - `git switch develop`;
  - `git pull --ff-only`;
  - `git switch -c <type>/<task>-<slug>`.
  - A fix to a release starts from `main` as `hotfix/<task>-<slug>`.
- Keep to one piece of work per branch. Something unrelated you notice goes into a new issue or
  branch, not this one.
- Edit only files the developer you work for owns (§13). A change in the other developer's file
  is a request to them, or a tiny separate PR you tell them about before merging.

**While working**
- Follow the non-negotiable rules in `CLAUDE.md` and the rules for the area you touch.
- Update the docs with the behaviour, and `CHANGELOG.md` → Unreleased for behaviour changes.
- Never edit generated files; regenerate them (R-GIT-10): `uv.lock`, `schemas/`.

**Before committing** (only when the developer asks)
- The full check list (§4) passes.
- Read the staged diff, both `git diff --cached --stat` and the diff itself:
  - it holds only this work;
  - no secrets, `.env`, credentials, `var/`, logs, or real supplier invoices;
  - no force-added ignored files.
- The message follows §2 and ends with the assistant's `Co-Authored-By` trailer.
- The commit uses the developer's folder-scoped identity: check that `git config user.name` shows
  it. Never change the global git config or stored credentials.

**Before pushing** (only when the developer asks)
- Push only a work branch: `git push -u origin <branch>`.
- Bring in `develop` first (§3).
- `--force-with-lease` only on your own work branch. Never `--force`.

**Pull requests** (open one only when the developer asks)
- Base is `develop`, or `main` for a hotfix or release PR.
- The title is the squash-commit subject (§2).
- Fill in the template completely, and end it with the assistant's attribution line.
- State the merge method:
  - **Squash and merge** for a work branch;
  - **Create a merge commit** only for release and back-merge PRs.
- If the PR touches a sensitive area (§4), go through the sensitive-area checklist with the
  developer and write "Sensitive-area checklist done" in the description.
- Merge the PR only when the developer asks **and** CI is green, with **Squash and merge**.

**Never:**
- push, commit or force-push directly to `main` or `develop`;
- approve a PR, merge one the developer didn't ask to merge, merge while CI is red or still
  running, or turn on auto-merge;
- rewrite pushed history, or move or delete tags;
- skip hooks (`--no-verify`) or the check list to get a commit through;
- store credentials anywhere in the repo, or use another developer's identity or account;
- change GitHub repository settings unless the project lead asks (R-GIT-14).

**Interactive sign-in:** the assistant's tool shell can't show GitHub sign-in prompts. Anything
that needs interactive auth (`gh auth login`, a first push) runs in the developer's own terminal.

**Responsibility:** the developer who opens the PR is responsible for AI-written code, exactly as
for their own.

## 12. Quick reference

**With the helper scripts** (recommended):
```bash
python tools/git_start_task.py feat 16 receipt-lines
```
It refuses a dirty tree, switches to `develop`, pulls (`--ff-only`), validates the name and
creates `feat/16-receipt-lines`.

Work, test and commit, then:
```bash
python tools/git_finish_task.py --pr
```
It refuses `main`/`develop`, rebases on `origin/develop`, runs the full check list, shows the
status and diff stat, scans the diff for secrets, pushes, and with `--pr` opens the PR into
`develop`. Wait for the green CI tick, then merge it yourself with **Squash and merge**.

After the PR merges, start the next task with `git_start_task.py` again: it switches to
`develop` and pulls the merged work first.

**By hand:**
```bash
git switch develop && git pull --ff-only
```
```bash
git switch -c feat/16-receipt-lines
```
Work, test and commit, then run the check list from §4, and then:
```bash
git fetch origin && git rebase origin/develop
```
```bash
git push -u origin feat/16-receipt-lines
```
Open a PR into `develop` and fill in the template. Once CI is green, squash-merge it yourself;
GitHub deletes the branch.

## 13. Parallel work for two developers

Two developers build the adapter at the same time. The split follows the work split in the
design doc *Epicor AP invoice adapter: design* (tasks #1–#26).

**Who owns what:**

| Owner | Area (tasks) |
|---|---|
| **Person A** (Fathima Nasrin) | `ap_core` (#2); fakes (#7); Epicor lookups, currency, `find_duplicate_invoice` (#8, #13); safe import, `workflow.py`, `persist.py` (#15); PO receipt lines (#16); attachment (#20); the dev API, `app.py`, `tools/run_local.py`, `samples/` (#21); live PO tests (#24); `ARCHITECTURE.md`, `OPEN_QUESTIONS.md`, ADRs (#26); fixtures under `tests/fixtures/epicor/lookups/` and `tests/fixtures/epicor/po*/` |
| **Person B** (Nandhana) | `ap_epicor` skeleton (#3); client, connection, config, errors (#6); tableset (#9); group (#10); header (#11); misc lines and GL (#12); tax (#17); verify (#18); `import_ap_invoice` in `adapter.py` (#19); registering `EpicorAdapter` in `wiring.py` (#22); live non-PO tests (#23); `docs/epicor/` (#25); fixtures under `tests/fixtures/epicor/non_po*/` |
| **Both** | Repo tooling and rules: `pyproject.toml`, `uv.lock`, `tools/git_*.py`, `.github/`, `docs/RULES.md`, `docs/GIT_WORKFLOW.md`, `CLAUDE.md`, `README.md`, `CHANGELOG.md` |

**Ownership rules:**
- Only the owner edits their files.
- A change in the other person's file is requested from them, or done as a tiny PR that you
  tell them about before merging.
- **Shared files** (`ap_core`, `wiring.py` and the "Both" row) change only through small PRs
  that both developers know about and agree on. After the first merge, an `ap_core` change is
  its own PR, never part of a feature PR.
- Task #3 creates every `ap_epicor` file as a stub; each stub file then belongs to the owner
  named above.

**Don't wait on each other:**
- Agree interfaces first. Merge them as stubs that raise `NotImplementedError`, with the
  docstring as the specification.
- Test against fakes (`FakeErpAdapter`, `httpx.MockTransport`), never against the other
  person's unmerged code.
- If a task truly needs the other person's unmerged branch, branch from it, and rebase onto
  `develop` once it merges:
  ```bash
  git rebase --onto origin/develop <their-branch-tip> <your-branch>
  ```
- Unfinished behaviour stays behind a setting that defaults to off.

**Daily 15-minute sync**, three questions:
1. What merged?
2. What is blocked, and on whom?
3. Which interfaces change?
