"""Git worktree isolation and port allocation.

Each delta workflow runs in its own worktree at trees/{adw_id}/.
This gives complete filesystem isolation — one workflow can rebuild
the compiler while another is running the app, without interference.

Port allocation is deterministic from the ADW ID hash, so the same
workflow always gets the same ports (useful for debugging). If the
preferred ports are busy (another workflow running), it falls back
to the next available pair.

Supports up to 15 concurrent workflows:
  backend:  4000-4014
  frontend: 3000-3014"""

from __future__ import annotations

import logging
import shutil
import socket
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


TREES_DIR = Path("trees")

# Port ranges for isolated app instances
BACKEND_PORT_BASE = 4000
FRONTEND_PORT_BASE = 3000
MAX_CONCURRENT = 15


# ─── Worktree lifecycle ─────────────────────────────────────────────────────


def create_worktree(adw_id: str, branch_name: str) -> str:
    """Create an isolated git worktree at trees/{adw_id}/.

    Checks out the specified branch in the worktree. If the branch
    doesn't exist locally, it fetches from origin first.

    Returns the absolute path to the worktree directory.

    Raises:
        RuntimeError: If git worktree add fails."""

    TREES_DIR.mkdir(parents=True, exist_ok=True)
    worktree_path = TREES_DIR / adw_id

    if worktree_path.exists():
        logger.warning(f"Worktree already exists at {worktree_path}")
        return str(worktree_path.resolve())

    # Ensure we have the branch — fetch if needed, or create from main
    result = subprocess.run(
        ["git", "branch", "--list", branch_name],
        capture_output=True, text=True,
    )
    branch_exists_locally = bool(result.stdout.strip())

    if not branch_exists_locally:
        # Try to fetch from origin
        logger.debug(f"Branch {branch_name} not found locally, fetching")
        fetch_result = subprocess.run(
            ["git", "fetch", "origin", branch_name],
            capture_output=True, text=True,
        )
        # Check if fetch found the branch
        if fetch_result.returncode != 0:
            # Branch doesn't exist anywhere — create it from main
            logger.info(f"Branch {branch_name} does not exist — creating from main")
            create_result = subprocess.run(
                ["git", "branch", branch_name, "main"],
                capture_output=True, text=True,
            )
            if create_result.returncode != 0:
                raise RuntimeError(
                    f"Failed to create branch {branch_name} from main: "
                    f"{create_result.stderr.strip()}"
                )

    # Create the worktree
    result = subprocess.run(
        ["git", "worktree", "add", str(worktree_path), branch_name],
        capture_output=True, text=True,
    )

    if result.returncode != 0:
        # If branch already exists in another worktree, create detached at same commit
        if "already checked out" in result.stderr or "already used by worktree" in result.stderr:
            logger.warning(
                f"Branch {branch_name} already checked out elsewhere. "
                f"Creating worktree with detached HEAD at same commit."
            )
            detach_result = subprocess.run(
                ["git", "worktree", "add", "--detach", str(worktree_path), branch_name],
                capture_output=True, text=True,
            )
            if detach_result.returncode != 0:
                raise RuntimeError(
                    f"Failed to create detached worktree: {detach_result.stderr.strip()}"
                )
        else:
            raise RuntimeError(
                f"Failed to create worktree: {result.stderr.strip()}"
            )

    resolved = str(worktree_path.resolve())
    logger.info(f"Created worktree at {resolved} on branch {branch_name}")

    # Copy slash commands from main checkout — worktree branch may not have them
    _sync_slash_commands(worktree_path)

    return resolved


def _sync_slash_commands(worktree_path: Path) -> None:
    """Copy .claude/commands/ from the main checkout to the worktree.

    ADW slash commands (verify, trace-fix, etc.) may only exist in the
    orchestrator branch. Without them, claude -p "/adw:verify ..."
    won't resolve the command in the worktree."""
    src = Path(".claude/commands")
    dst = worktree_path / ".claude" / "commands"

    if not src.exists():
        logger.debug("No slash commands to sync")
        return

    dst.mkdir(parents=True, exist_ok=True)
    count = 0
    for md_file in src.glob("*.md"):
        shutil.copy2(md_file, dst / md_file.name)
        count += 1

    logger.info(f"Synced {count} slash commands to worktree")


def validate_worktree(adw_id: str, worktree_path: str) -> bool:
    """Three-way validation: path is set, directory exists, git knows about it.

    Called by phase scripts before doing work in the worktree.
    Returns False if any check fails (caller should halt)."""

    # 1. Path must be set
    if not worktree_path:
        logger.error("Worktree path is empty in state")
        return False

    # 2. Directory must exist
    path = Path(worktree_path)
    if not path.exists():
        logger.error(f"Worktree directory does not exist: {worktree_path}")
        return False

    # 3. Git must know about it
    result = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True, text=True,
    )
    if worktree_path not in result.stdout and str(path.resolve()) not in result.stdout:
        logger.error(f"Git does not recognize worktree: {worktree_path}")
        return False

    return True


def cleanup_worktree(adw_id: str) -> bool:
    """Remove a worktree after workflow completion.

    Returns True if cleanup succeeded, False if worktree wasn't found
    or removal failed (non-fatal — human can clean up manually)."""

    worktree_path = TREES_DIR / adw_id

    if not worktree_path.exists():
        logger.debug(f"Worktree already gone: {worktree_path}")
        return True

    result = subprocess.run(
        ["git", "worktree", "remove", str(worktree_path), "--force"],
        capture_output=True, text=True,
    )

    if result.returncode != 0:
        logger.warning(
            f"Failed to remove worktree {worktree_path}: {result.stderr.strip()}. "
            f"Manual cleanup needed."
        )
        return False

    logger.info(f"Cleaned up worktree: {worktree_path}")
    return True


# ─── Port allocation ────────────────────────────────────────────────────────


def get_ports_for_adw(adw_id: str) -> tuple[int, int]:
    """Deterministic port allocation from ADW ID hash.

    Takes the first 4 hex chars of the ADW ID, converts to int,
    mods by MAX_CONCURRENT to get an index. Same ADW ID always
    gets the same ports — useful when resuming or debugging.

    If the preferred ports are busy, falls back to scanning for
    the next available pair.

    Returns (backend_port, frontend_port)."""

    index = int(adw_id[:4], 16) % MAX_CONCURRENT
    backend = BACKEND_PORT_BASE + index
    frontend = FRONTEND_PORT_BASE + index

    if is_port_available(backend) and is_port_available(frontend):
        logger.debug(f"Allocated ports: backend={backend}, frontend={frontend}")
        return backend, frontend

    # Preferred ports busy — find next available
    logger.debug(
        f"Preferred ports {backend}/{frontend} busy, scanning for available"
    )
    return find_available_ports()


def find_available_ports() -> tuple[int, int]:
    """Scan port ranges for the next available backend+frontend pair.

    Raises RuntimeError if all 15 slots are occupied."""

    for i in range(MAX_CONCURRENT):
        backend = BACKEND_PORT_BASE + i
        frontend = FRONTEND_PORT_BASE + i
        if is_port_available(backend) and is_port_available(frontend):
            logger.debug(f"Found available ports: backend={backend}, frontend={frontend}")
            return backend, frontend

    raise RuntimeError(
        f"All {MAX_CONCURRENT} port slots occupied "
        f"(backend {BACKEND_PORT_BASE}-{BACKEND_PORT_BASE + MAX_CONCURRENT - 1}, "
        f"frontend {FRONTEND_PORT_BASE}-{FRONTEND_PORT_BASE + MAX_CONCURRENT - 1}). "
        f"Clean up old workflows or increase MAX_CONCURRENT."
    )


def is_port_available(port: int) -> bool:
    """Check if a port is free by attempting to bind to it."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False
