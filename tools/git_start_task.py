"""Start a new piece of work on a fresh branch from an up-to-date develop.

Usage:
    python tools/git_start_task.py <type> <task> <slug>

Example:
    python tools/git_start_task.py feat 16 receipt-lines   ->  feat/16-receipt-lines

Steps (docs/GIT_WORKFLOW.md §1 and §12, R-GIT-02, R-GIT-13):
    1. Refuse if the working tree has uncommitted changes.
    2. git switch develop, then git pull --ff-only.
    3. Validate the type and the slug (lowercase, hyphens).
    4. git switch -c <type>/<task>-<slug> and print the branch name.

<task> is the task number from the work split in the design doc (R-GIT-13).

Stdlib only. Runs git through subprocess with argument lists, never a shell.
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys

TYPES = ("feat", "fix", "docs", "refactor", "test", "chore")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TASK_RE = re.compile(r"^[1-9][0-9]*$")
BASE = "develop"


class StopError(Exception):
    """A rule blocks the next step; the message says which and why."""


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run git with an argument list and return the completed process (UTF-8 text)."""
    result = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise StopError(f"`git {' '.join(args)}` failed:\n{detail}")
    return result


def validate(kind: str, task: str, slug: str) -> str:
    """Check the parts of the branch name and return the full name."""
    if kind not in TYPES:
        raise StopError(f"Type {kind!r} is not allowed. Use one of: {', '.join(TYPES)}.")
    if not TASK_RE.match(task):
        raise StopError(
            f"Task {task!r} must be a task number from the work split, such as 16 (R-GIT-13)."
        )
    if not SLUG_RE.match(slug):
        raise StopError(
            f"Slug {slug!r} must be lowercase letters and digits separated by single hyphens, "
            "such as receipt-lines."
        )
    return f"{kind}/{task}-{slug}"


def ensure_clean_tree() -> None:
    status = git("status", "--porcelain").stdout.strip()
    if status:
        raise StopError(
            "The working tree has uncommitted changes:\n"
            f"{status}\n"
            "Commit them on their own branch, or stash them (git stash), and run this again."
        )


def ensure_branch_is_new(branch: str) -> None:
    """Never reuse a branch name, local or remote (docs/GIT_WORKFLOW.md section 1)."""
    if git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0:
        raise StopError(f"Branch {branch} already exists locally. Use a new name, never reuse one.")
    remote = git("ls-remote", "--heads", "origin", branch, check=False)
    if remote.returncode == 0 and remote.stdout.strip():
        raise StopError(f"Branch {branch} already exists on origin. Use a new name.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create <type>/<task>-<slug> from an up-to-date develop.",
        epilog="Example: python tools/git_start_task.py feat 16 receipt-lines",
    )
    parser.add_argument("type", help=f"one of: {', '.join(TYPES)}")
    parser.add_argument("task", help="task number from the work split, such as 16")
    parser.add_argument("slug", help="short lowercase-hyphen description, such as receipt-lines")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)  # keep output in order

    try:
        branch = validate(args.type, args.task, args.slug)
        ensure_clean_tree()

        print(f"Switching to {BASE} and pulling the latest work ...", flush=True)
        git("switch", BASE)
        pull = git("pull", "--ff-only", check=False)
        if pull.returncode != 0:
            raise StopError(
                f"`git pull --ff-only` on {BASE} failed:\n{(pull.stderr or pull.stdout).strip()}\n"
                f"Local {BASE} may have commits that are not on origin; nobody commits to "
                f"{BASE} directly (R-GIT-03). Ask the other developer before fixing it."
            )
        print(pull.stdout.strip() or "Already up to date.")

        ensure_branch_is_new(branch)
        git("switch", "-c", branch)
    except StopError as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1

    print(f"\nOn new branch: {branch}")
    print("When the work is committed: python tools/git_finish_task.py --pr")
    return 0


if __name__ == "__main__":
    sys.exit(main())
