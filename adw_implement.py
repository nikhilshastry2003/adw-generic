"""Phase 1: Implement — execute blueprint step by step.

Calls /adw:implement via Claude Code CLI with the delta ID.
Claude reads the 3-blueprint.md and modifies compiler source files
in the worktree. After implementation, commits the changes.

Usage (called by orchestrator, not directly):
    from adw_implement import run_implement
    run_implement(adw_id)
"""

from __future__ import annotations

import logging

from adw_modules import ADWState, run_claude

logger = logging.getLogger(__name__)


def run_implement(adw_id: str) -> None:
    """Execute implementation phase for a workflow run.

    1. Load state to get delta_id and worktree_path
    2. Call /adw:implement {delta_id}
    3. Commit the implementation
    4. Update state"""

    # Load state
    state = ADWState.load(adw_id)
    delta_id = state.state.delta_id
    worktree = state.state.worktree_path

    logger.info(f"Implement: executing blueprint for {delta_id}")

    # Call Claude Code with /adw:implement
    run_claude(
        command="/adw:implement",
        args=delta_id,
        working_dir=worktree,
        model_set=state.state.model_set,
        timeout=1200,  # 20 min — implementation can be lengthy
    )

    logger.info(f"Implement: done for {delta_id} (changes in worktree, not committed)")

    # Update state
    state.save("implement")
