"""Finish a piece of work: rebase, check, scan, push and (optionally) open the PR.

Usage:
    python tools/git_finish_task.py          # rebase, check list, scan, push
    python tools/git_finish_task.py --pr     # ... and open the PR into develop

Steps (docs/GIT_WORKFLOW.md §3, §4, §7 and §12):
    1. Refuse on main or develop, and on a dirty working tree.
    2. git fetch origin, then git rebase origin/develop (stop and explain on a conflict).
    3. Run the full check list (R-GIT-05); stop on the first failure.
    4. Show git status and the diff stat against origin/develop, and scan the diff for
       secret-looking strings and forbidden files (R-GIT-09); stop if any are found.
    5. git push -u origin <branch>. --force-with-lease is used only when the rebase rewrote
       commits that were already pushed, and the script says so.
    6. With --pr: gh pr create --base develop --fill, plus a reminder to wait for the green CI
       tick and then "Squash and merge" (no review is needed).

A hotfix/ branch is rebased on, and opens its PR against, main instead of develop.

Stdlib only. Runs git, uv and gh through subprocess with argument lists, never a shell.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

PROTECTED = ("main", "develop")
REMOTE = "origin"
PR_SIZE_HINT = 400
GENERATED_PREFIXES = ("schemas/",)
GENERATED_FILES = ("uv.lock",)

# --------------------------------------------------------------------------- secret scan
# Added lines that assign a quoted literal to a secret-looking name (key = "<value>").
_NAME_WORDS = r"(?:api[_-]?key|apikey|password|passwd|pwd|secret|client[_-]?secret|token)"
QUOTED_ASSIGN_RE = re.compile(
    rf"(?i)\b\w*{_NAME_WORDS}\w*\b['\"]?\s*[:=]\s*[bru]?['\"]([^'\"]{{4,}})['\"]"
)
# KEY=value lines in env-style files (EPICOR_..._KEY=<value>).
ENV_ASSIGN_RE = re.compile(rf"(?i)^\s*(?:export\s+)?\w*{_NAME_WORDS}\w*\s*=\s*(\S+)")
ENV_STYLE_SUFFIXES = (".env", ".ini", ".cfg", ".conf", ".properties", ".txt", ".sh", ".ps1")
# Credentials that need no variable name around them.
RAW_SECRET_RES = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:basic|bearer)\s+[A-Za-z0-9+/=._-]{24,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
)
# Values that are clearly not real secrets.
PLACEHOLDER_RE = re.compile(
    r"(?i)^$|[<>{}$]|\*{3,}|x{4,}|\.\.\.|example|placeholder|changeme|redacted|dummy|fake|"
    r"test|sample|your[-_]|none|null|secretstr"
)
# Files that must never be committed, whatever they contain.
FORBIDDEN_PATH_RES = (
    (re.compile(r"(^|/)\.env$"), ".env file"),
    (re.compile(r"(^|/)\.env\.(?!example$)[^/]+$"), ".env.* file"),
    (re.compile(r"(^|/)var/"), "local runtime data (var/)"),
    (re.compile(r"(^|/)\.venv/"), "virtual environment (.venv/)"),
    (re.compile(r"(^|/)logs?/|\.log$"), "log file"),
    (re.compile(r"\.(pem|pfx|p12|key)$"), "key or certificate file"),
    (re.compile(r"\.(db|sqlite3?)(-journal)?$"), "database file"),
)


class StopError(Exception):
    """A rule blocks the next step; the message says which and why."""


def run(
    cmd: Sequence[str], *, check: bool = True, capture: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run a command (argument list, no shell) with UTF-8 text I/O."""
    result = subprocess.run(
        list(cmd),
        capture_output=capture,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        detail = ((result.stderr or "") + (result.stdout or "")).strip()
        raise StopError(f"`{' '.join(cmd)}` failed:\n{detail}")
    return result


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run(["git", *args], check=check)


def section(title: str) -> None:
    print(f"\n=== {title}", flush=True)


# --------------------------------------------------------------------------- 1. preconditions
def ensure_no_rebase_in_progress() -> None:
    for name in ("rebase-merge", "rebase-apply"):
        path = Path(git("rev-parse", "--git-path", name).stdout.strip())
        if path.exists():
            raise StopError(
                "A rebase is still in progress. Resolve the conflicts, `git add` the files and "
                "run `git rebase --continue`, or `git rebase --abort`. Then run this again."
            )


def current_branch() -> str:
    ensure_no_rebase_in_progress()
    branch = git("branch", "--show-current").stdout.strip()
    if not branch:
        raise StopError("You are not on a branch (detached HEAD). Switch to your work branch.")
    if branch in PROTECTED:
        raise StopError(
            f"You are on {branch}. Nobody commits to or pushes {branch} directly (R-GIT-03). "
            "Start a work branch with tools/git_start_task.py."
        )
    return branch


def ensure_clean_tree() -> None:
    status = git("status", "--porcelain").stdout.strip()
    if status:
        raise StopError(
            "The working tree has uncommitted changes:\n"
            f"{status}\n"
            "Commit them (one logical change per commit, R-GIT-04) or stash them first."
        )


# --------------------------------------------------------------------------- 2. rebase
def remote_branch_sha(branch: str) -> str | None:
    ref = f"refs/remotes/{REMOTE}/{branch}"
    result = git("rev-parse", "--verify", "--quiet", ref, check=False)
    return result.stdout.strip() or None


def rebase_onto(base: str) -> None:
    upstream = f"{REMOTE}/{base}"
    result = git("rebase", upstream, check=False)
    if result.returncode == 0:
        print(result.stdout.strip() or f"Rebased on {upstream}.")
        return
    conflicts = git("diff", "--name-only", "--diff-filter=U", check=False).stdout.split()
    lines = [f"The rebase on {upstream} stopped.", (result.stderr or result.stdout).strip()]
    if conflicts:
        lines.append("Conflicted files:\n  " + "\n  ".join(conflicts))
    lines.append(
        "Resolve each file, `git add` it, then `git rebase --continue`; "
        "or give up with `git rebase --abort`. Then run this script again."
    )
    if "uv.lock" in conflicts:
        lines.append(
            "uv.lock: never hand-merge it (R-GIT-10). "
            "Run `git checkout --theirs uv.lock` and `python -m uv lock`, then `git add uv.lock`."
        )
    if any(name.startswith("schemas/") for name in conflicts):
        lines.append("schemas/: regenerate with `python -m uv run ap-schema --write`.")
    raise StopError("\n".join(lines))


# --------------------------------------------------------------------------- 3. check list
def uv_command() -> list[str]:
    if exe := shutil.which("uv"):
        return [exe]
    if importlib.util.find_spec("uv") is not None:
        return [sys.executable, "-m", "uv"]
    raise StopError("uv is not installed. Install it with `python -m pip install uv`.")


def ap_schema_defined(root: Path) -> bool:
    """True once a workspace package defines the ap-schema command."""
    for pyproject in [root / "pyproject.toml", *sorted(root.glob("packages/*/pyproject.toml"))]:
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if "ap-schema" in data.get("project", {}).get("scripts", {}):
            return True
    return False


def run_check_list(root: Path) -> None:
    uv = uv_command()
    checks: list[list[str]] = [
        ["ruff", "check", "."],
        ["ruff", "format", "--check", "."],
        ["mypy"],
        ["lint-imports"],
        ["ap-schema", "--check"],
        ["pytest"],
    ]
    for check in checks:
        if check[0] == "ap-schema" and not ap_schema_defined(root):
            print("--- skip: ap-schema --check (no package defines ap-schema yet)")
            continue
        print(f"--- uv run {' '.join(check)}", flush=True)
        result = run([*uv, "run", *check], check=False, capture=False)
        if result.returncode != 0:
            raise StopError(
                f"`uv run {' '.join(check)}` failed (R-GIT-05). Fix it, commit, and run this again."
            )


# --------------------------------------------------------------------------- 4. review + scan
def show_review(base_ref: str) -> None:
    section("git status")
    print(git("status", "--short", "--branch").stdout.rstrip())
    section(f"git diff {base_ref} --stat")
    print(git("diff", base_ref, "--stat").stdout.rstrip() or "(no changes)")

    changed = 0
    for line in git("diff", "--numstat", f"{base_ref}...HEAD").stdout.splitlines():
        added, removed, path = line.split("\t", 2)
        if path in GENERATED_FILES or path.startswith(GENERATED_PREFIXES):
            continue
        if added.isdigit() and removed.isdigit():
            changed += int(added) + int(removed)
    if changed > PR_SIZE_HINT:
        print(
            f"\nNote: {changed} changed lines (excluding generated files). PRs should stay under "
            f"~{PR_SIZE_HINT}; consider splitting (docs/GIT_WORKFLOW.md section 4)."
        )


def scan_for_secrets(base_ref: str) -> list[str]:
    """Return findings in files and lines this branch adds or changes."""
    findings: list[str] = []
    names = git("diff", "--name-only", "--diff-filter=ACMR", f"{base_ref}...HEAD").stdout
    for path in names.splitlines():
        for pattern, label in FORBIDDEN_PATH_RES:
            if pattern.search(path):
                findings.append(f"{path}: {label} must never be committed")

    diff = git("diff", "--unified=0", "--no-color", "--no-ext-diff", f"{base_ref}...HEAD").stdout
    findings.extend(find_secret_lines(diff))
    return findings


def find_secret_lines(diff: str) -> list[str]:
    """Return secret-looking added lines in a unified diff."""
    findings: list[str] = []
    path = ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
            continue
        if not line.startswith("+") or not path:
            continue
        added = line[1:]
        hit = None
        match = QUOTED_ASSIGN_RE.search(added)
        if match and not PLACEHOLDER_RE.search(match.group(1)):
            hit = "secret-looking assignment"
        if hit is None and (path.endswith(ENV_STYLE_SUFFIXES) or "/.env" in f"/{path}"):
            env = ENV_ASSIGN_RE.search(added)
            if env and not PLACEHOLDER_RE.search(env.group(1).strip("'\"")):
                hit = "secret-looking KEY=value"
        if hit is None and any(p.search(added) for p in RAW_SECRET_RES):
            hit = "credential or private key"
        if hit:
            shown = added.strip()
            findings.append(f"{path}: {hit}: {shown[:60]}{'...' if len(shown) > 60 else ''}")
    return findings


# --------------------------------------------------------------------------- 5. push
def push(branch: str, pushed_before: str | None) -> None:
    if pushed_before is None:
        print(f"First push of {branch}.")
        git_args = ["push", "-u", REMOTE, branch]
    elif git("merge-base", "--is-ancestor", pushed_before, "HEAD", check=False).returncode == 0:
        git_args = ["push", "-u", REMOTE, branch]
    else:
        print(
            f"The rebase rewrote commits already pushed to {REMOTE}/{branch}, so this push uses "
            "--force-with-lease (allowed on your own work branch only, R-GIT-03). It fails "
            "safely if someone else pushed to the branch in the meantime."
        )
        git_args = ["push", "-u", f"--force-with-lease={branch}:{pushed_before}", REMOTE, branch]
    result = run(["git", *git_args], check=False, capture=False)
    if result.returncode != 0:
        raise StopError(
            "The push failed. If git needs you to sign in, run the push in your own terminal. "
            "If the lease was rejected, someone else pushed to this branch: fetch and look "
            "before pushing again."
        )


# --------------------------------------------------------------------------- 6. pull request
def compare_url(base: str, branch: str) -> str | None:
    url = git("remote", "get-url", REMOTE, check=False).stdout.strip()
    match = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    if match is None:
        return None
    return f"https://github.com/{match.group(1)}/compare/{base}...{branch}?expand=1"


def open_pr(base: str, branch: str) -> None:
    gh = shutil.which("gh")
    if gh is None:
        url = compare_url(base, branch)
        print("GitHub CLI (gh) is not installed. Open the PR in the browser:")
        print(f"  {url or f'compare {base}...{branch} on GitHub'}")
        return
    existing = run([gh, "pr", "view", branch, "--json", "url", "--jq", ".url"], check=False)
    if existing.returncode == 0 and existing.stdout.strip():
        print(f"A PR for {branch} already exists: {existing.stdout.strip()}")
        return
    result = run([gh, "pr", "create", "--base", base, "--fill"], check=False, capture=False)
    if result.returncode != 0:
        raise StopError(
            "`gh pr create` failed. If gh is not signed in, run `gh auth login` in your own "
            "terminal, then run this script again with --pr."
        )


def remind(base: str, opened_pr: bool) -> None:
    section("Next")
    if opened_pr:
        print("- Edit the PR description: fill in every section of the template.")
    else:
        print(f"- Open the PR into {base}: python tools/git_finish_task.py --pr")
    print("- No review needed: wait for the green CI tick on the PR (never merge on red).")
    print("- Sensitive area (GIT_WORKFLOW.md section 4)? Go through the checklist there yourself.")
    print('- PR title without a task number; the description starts with "Task N".')
    if base == "main":
        print("- Hotfix: merge into main, tag it, then open a main -> develop back-merge PR.")
    else:
        print('- Then merge it yourself with "Squash and merge".')
    print("- After the merge, start the next task with tools/git_start_task.py.")


# --------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rebase on origin/develop, run the check list, scan, push, open the PR."
    )
    parser.add_argument("--pr", action="store_true", help="open the PR with gh after pushing")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)  # keep output in order

    try:
        root = Path(git("rev-parse", "--show-toplevel").stdout.strip())
        branch = current_branch()
        ensure_clean_tree()
        base = "main" if branch.startswith("hotfix/") else "develop"
        base_ref = f"{REMOTE}/{base}"

        section(f"Rebase {branch} on {base_ref}")
        git("fetch", REMOTE, "--prune")
        pushed_before = remote_branch_sha(branch)
        rebase_onto(base)
        if not git("rev-list", f"{base_ref}..HEAD").stdout.strip():
            raise StopError(f"{branch} has no commits that are not already on {base_ref}.")

        section("Check list (R-GIT-05)")
        run_check_list(root)

        show_review(base_ref)
        section("Secret scan (R-GIT-09)")
        findings = scan_for_secrets(base_ref)
        if findings:
            raise StopError(
                "The diff looks like it holds secrets or forbidden files:\n  "
                + "\n  ".join(findings)
                + "\nRemove them from the branch's commits before pushing. If a real secret was "
                "committed, rotate it first (docs/GIT_WORKFLOW.md section 7). If this is a false "
                "positive, make the value an obvious placeholder, or review and push by hand."
            )
        print("Nothing found.")

        section(f"Push {branch}")
        push(branch, pushed_before)

        if args.pr:
            section(f"Pull request into {base}")
            open_pr(base, branch)
        remind(base, opened_pr=args.pr)
    except StopError as exc:
        print(f"\nSTOP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
