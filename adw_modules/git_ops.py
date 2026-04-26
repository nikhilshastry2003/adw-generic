"""Git and GitHub CLI operations for ADW workflows.

All operations take a `cwd` parameter — the worktree path where
the command runs. This ensures we never accidentally modify the
main repo checkout.

Functions return (success: bool, error_msg: str | None) tuples
so callers can handle failures without try/except boilerplate.

GitHub operations (PR create, PR status) use the `gh` CLI,
which must be authenticated via `gh auth login` before use."""

from __future__ import annotations

import logging
import subprocess

logger = logging.getLogger(__name__)


# ─── Branch operations ──────────────────────────────────────────────────────


def get_current_branch(cwd: str) -> str | None:
    """Get the current branch name in a worktree.

    Returns None if detached HEAD or git command fails."""
    result = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=cwd, capture_output=True, text=True,
    )
    branch = result.stdout.strip()
    return branch if branch else None


def checkout_branch(branch_name: str, cwd: str) -> tuple[bool, str | None]:
    """Checkout a branch in the worktree."""
    result = subprocess.run(
        ["git", "checkout", branch_name],
        cwd=cwd, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False, result.stderr.strip()
    return True, None


def fetch_latest(cwd: str) -> tuple[bool, str | None]:
    """Fetch latest from origin."""
    result = subprocess.run(
        ["git", "fetch", "origin"],
        cwd=cwd, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False, result.stderr.strip()
    return True, None


# ─── Staging and committing ─────────────────────────────────────────────────


def stage_all(cwd: str) -> tuple[bool, str | None]:
    """Stage all changes in the worktree (git add -A).

    Used after implementation or trace-fix patches. Stages everything
    because the worktree is isolated — no risk of accidentally staging
    unrelated files from other work."""
    result = subprocess.run(
        ["git", "add", "-A"],
        cwd=cwd, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False, result.stderr.strip()
    return True, None


def commit(message: str, cwd: str) -> tuple[bool, str | None]:
    """Create a commit in the worktree.

    Returns (False, msg) if nothing to commit (clean tree) —
    this is not an error, just informational."""
    # Check if there's anything to commit
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=cwd, capture_output=True, text=True,
    )
    if not status.stdout.strip():
        logger.debug("Nothing to commit — tree is clean")
        return True, "nothing to commit"

    result = subprocess.run(
        ["git", "commit", "-m", message],
        cwd=cwd, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False, result.stderr.strip()

    logger.info(f"Committed: {message[:80]}")
    return True, None


def stage_and_commit(message: str, cwd: str) -> tuple[bool, str | None]:
    """Stage all + commit in one call. Convenience for phase scripts."""
    ok, err = stage_all(cwd)
    if not ok:
        return False, f"Stage failed: {err}"

    return commit(message, cwd)


# ─── Push ────────────────────────────────────────────────────────────────────


def push_branch(branch_name: str, cwd: str) -> tuple[bool, str | None]:
    """Push branch to origin with upstream tracking."""
    result = subprocess.run(
        ["git", "push", "-u", "origin", branch_name],
        cwd=cwd, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False, result.stderr.strip()

    logger.info(f"Pushed branch: {branch_name}")
    return True, None


# ─── Diff and status ────────────────────────────────────────────────────────


def get_diff_stat(cwd: str, base: str = "origin/main") -> str:
    """Get a summary of changed files vs base branch.

    Used by walkthrough generation to know what files changed."""
    result = subprocess.run(
        ["git", "diff", base, "--stat"],
        cwd=cwd, capture_output=True, text=True,
    )
    return result.stdout.strip()


def get_diff(cwd: str, base: str = "origin/main") -> str:
    """Get the full diff vs base branch."""
    result = subprocess.run(
        ["git", "diff", base],
        cwd=cwd, capture_output=True, text=True,
    )
    return result.stdout


def get_changed_files(cwd: str, base: str = "origin/main") -> list[str]:
    """Get list of changed file paths vs base branch."""
    result = subprocess.run(
        ["git", "diff", base, "--name-only"],
        cwd=cwd, capture_output=True, text=True,
    )
    return [f for f in result.stdout.strip().split("\n") if f]


def is_tree_clean(cwd: str) -> bool:
    """Check if the working tree has no uncommitted changes."""
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=cwd, capture_output=True, text=True,
    )
    return not result.stdout.strip()


# ─── GitHub PR operations (via gh CLI) ───────────────────────────────────────


def get_pr_number(branch_name: str, cwd: str) -> int | None:
    """Find existing PR number for a branch. Returns None if no PR exists."""
    result = subprocess.run(
        ["gh", "pr", "list",
         "--head", branch_name,
         "--json", "number",
         "--jq", ".[0].number"],
        cwd=cwd, capture_output=True, text=True,
    )
    pr_num = result.stdout.strip()
    if pr_num and pr_num.isdigit():
        return int(pr_num)
    return None


def get_pr_url(branch_name: str, cwd: str) -> str | None:
    """Get the URL of the PR for a branch."""
    result = subprocess.run(
        ["gh", "pr", "list",
         "--head", branch_name,
         "--json", "url",
         "--jq", ".[0].url"],
        cwd=cwd, capture_output=True, text=True,
    )
    url = result.stdout.strip()
    return url if url else None
