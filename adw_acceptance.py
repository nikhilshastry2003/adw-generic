"""Phase 5: Acceptance Check — verify criteria from delta spec.

Calls /adw:acceptance-check via Claude Code CLI with the delta's
spec file path. Parses AcceptanceResult, returns it so the orchestrator
can decide: all met → walkthrough, gaps/blockers → trace-fix loop.

Usage (called by orchestrator, not directly):
    from adw_acceptance import run_acceptance
    result = run_acceptance(adw_id)
"""

from __future__ import annotations

import json
import logging

from adw_modules import ADWState, run_claude
from adw_modules.data_types import AcceptanceResult
from adw_modules.utils import parse_json

logger = logging.getLogger(__name__)


def run_acceptance(adw_id: str) -> AcceptanceResult:
    """Execute acceptance check phase for a workflow run.

    1. Load state for delta folder, spec path, position, client
    2. Build input JSON for /adw:acceptance-check
    3. Call Claude Code
    4. Parse AcceptanceResult from output
    5. Save artifact + update state
    6. Return result for orchestrator decision"""

    # Load state
    state = ADWState.load(adw_id)
    s = state.state

    # Derive spec file path from delta folder (handle both naming conventions)
    from pathlib import Path as _Path
    spec_path = _Path(s.worktree_path) / s.delta_folder / "2-spec.md"
    if not spec_path.exists():
        spec_path = _Path(s.worktree_path) / s.delta_folder / "2-analysis.md"
    spec_file = f"{s.delta_folder}/{spec_path.name}"

    logger.info(f"Acceptance: checking criteria for {s.delta_id}")

    # Build input JSON for the slash command
    input_json = json.dumps({
        "delta_id": s.delta_id,
        "delta_folder": s.delta_folder,
        "spec_file": spec_file,
        "position_id": s.delta_id,
        "client": s.client,
    })

    # Call Claude Code with /adw:acceptance-check
    response = run_claude(
        command="/adw:acceptance-check",
        args=input_json,
        working_dir=s.worktree_path,
        model_set=s.model_set,
        timeout=600,  # 10 min — reads many files across compiler layers
    )

    # Parse structured result — fall back on parse failure
    try:
        result = parse_json(response.text, AcceptanceResult)
    except (ValueError, Exception) as e:
        logger.warning(f"Acceptance: failed to parse output — {e}")
        result = AcceptanceResult(delta_id=s.delta_id, all_criteria_met=False)

    # Save artifact
    state.save_artifact("acceptance_result.json", result.model_dump())

    # Update state
    if result.all_criteria_met:
        state.save("acceptance")
        logger.info(
            f"Acceptance: PASSED — {result.criteria_met}/{result.criteria_total} "
            f"criteria met"
        )
    else:
        state.save("acceptance_failed")
        logger.warning(
            f"Acceptance: FAILED — {result.criteria_gap} gap(s), "
            f"{result.criteria_blocker} blocker(s), "
            f"{result.criteria_unverifiable} unverifiable"
        )

    return result


def get_acceptance_failures(result: AcceptanceResult) -> list[dict]:
    """Extract actionable failures from acceptance result.

    Returns dicts suitable for feeding to trace-fix. Only includes
    'gap' and 'blocker' criteria — 'unverifiable' is noted in the
    walkthrough for manual testing but doesn't trigger a fix cycle."""
    failures = []
    for cr in result.results:
        if cr.status.value in ("gap", "blocker"):
            failures.append({
                "criterion": cr.criterion,
                "status": cr.status.value,
                "evidence": cr.evidence,
            })
    return failures
