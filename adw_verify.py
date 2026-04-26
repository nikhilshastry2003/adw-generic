"""Phase 2: Verify — build, generate, typecheck.

Runs the verification stack directly as subprocesses — no Claude Code
invocation needed. This is a deterministic sequence of three commands:

    1. cd compiler && uv build
    2. just generate {client}
    3. just typecheck

Returns structured VerifyResult for the orchestrator.

Usage (called by orchestrator, not directly):
    from adw_verify import run_verify
    result = run_verify(adw_id)
"""

from __future__ import annotations

import logging
import subprocess
from datetime import datetime, timezone

from adw_modules import ADWState
from adw_modules.data_types import StepResult, VerifyResult

logger = logging.getLogger(__name__)


def _run_step(
    step_name: str,
    command: str,
    cwd: str,
    timeout: int = 300,
    skip_reason: str | None = None,
) -> StepResult:
    """Run a single verification step as a subprocess.

    Returns StepResult with pass/fail and captured error output."""
    if skip_reason:
        return StepResult(
            step=step_name,
            passed=False,
            command=command,
            error=f"skipped: {skip_reason}",
        )

    logger.debug(f"Verify step '{step_name}': {command}")

    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return StepResult(
            step=step_name,
            passed=False,
            command=command,
            error=f"Timed out after {timeout}s",
        )

    if result.returncode == 0:
        logger.debug(f"Verify step '{step_name}': PASSED")
        return StepResult(step=step_name, passed=True, command=command, error=None)

    # Capture meaningful error output (stderr first, fallback to stdout)
    error = (result.stderr or result.stdout or "unknown error").strip()
    if len(error) > 2000:
        error = error[:2000] + "\n... (truncated)"

    logger.debug(f"Verify step '{step_name}': FAILED — {error[:200]}")
    return StepResult(step=step_name, passed=False, command=command, error=error)


def _resolve_repo_root(worktree: str) -> str:
    """Resolve the git repo root from the worktree path.

    In worktree mode, worktree IS the repo root (full checkout).
    In branch verification mode, worktree may be a subdirectory —
    use git rev-parse to find the actual root."""
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, cwd=worktree,
    )
    if result.returncode == 0:
        return result.stdout.strip()
    # Fallback: assume worktree is the root
    return worktree


def run_verify(adw_id: str) -> VerifyResult:
    """Execute verification phase — pure Python, no Claude.

    Runs build → generate → typecheck as subprocesses in the worktree.
    Saves artifact and updates state."""

    state = ADWState.load(adw_id)
    delta_id = state.state.delta_id
    worktree = _resolve_repo_root(state.state.worktree_path)

    logger.info(f"Verify: starting for {delta_id}")

    from adw_modules.config import get_verify_commands
    vcfg = get_verify_commands(worktree)

    results: list[StepResult] = []

    # Step 1: Build (optional — skip if command not set)
    build_cmd = vcfg.get("build", "").strip()
    if build_cmd:
        build = _run_step("build", build_cmd, cwd=worktree)
        results.append(build)
        build_passed = build.passed
    else:
        build_passed = True

    # Step 2: Generate (optional — skip if command not set or build failed)
    gen_cmd = vcfg.get("generate", "").strip()
    if gen_cmd:
        if build_passed:
            gen = _run_step("generation", gen_cmd, cwd=worktree)
        else:
            gen = _run_step("generation", gen_cmd, cwd=worktree,
                            skip_reason="build step failed")
        results.append(gen)

    # Step 3: Check (required)
    check_cmd = vcfg.get("check", "").strip()
    if check_cmd:
        tc = _run_step("typecheck", check_cmd, cwd=worktree)
        results.append(tc)

    # Build result
    new_failures = sum(1 for r in results if not r.passed)
    result = VerifyResult(
        delta_id=delta_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        results=results,
        new_failures=new_failures,
        all_passed=all(r.passed for r in results),
    )

    # Save artifact
    state.save_artifact("verify_result.json", result.model_dump())

    # Update state
    if result.all_passed:
        state.save("verify")
        logger.info(
            f"Verify: PASSED — {len(results)} steps, 0 new failures"
        )
    else:
        state.save("verify_failed")
        failed_steps = [r.step for r in results if not r.passed]
        logger.warning(
            f"Verify: FAILED — {new_failures} new failure(s) "
            f"in: {', '.join(failed_steps)}"
        )

    return result
