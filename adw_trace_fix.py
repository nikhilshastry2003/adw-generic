"""Phase 2b: Trace-Fix — diagnose and fix failures.

Takes one or more failure objects (from verify, app startup, UI validate,
or acceptance check), feeds them ALL to /adw:trace-fix in a single
Claude invocation, and returns whether the fixes worked.
If resolved, the patches are left in the worktree for the next verify cycle.

The orchestrator calls this once per retry cycle with all failures:
    verify → trace-fix(all_failures) → verify → trace-fix... (up to 4x)

Usage (called by orchestrator, not directly):
    from adw_trace_fix import run_trace_fix
    result = run_trace_fix(adw_id, [failure1, failure2, ...])
"""

from __future__ import annotations

import json
import logging

from adw_modules import ADWState, run_claude
from adw_modules.data_types import TraceFixResult
from adw_modules.utils import parse_json

logger = logging.getLogger(__name__)


def run_trace_fix(
    adw_id: str,
    failures: list[dict] | dict,
) -> TraceFixResult:
    """Execute trace-fix for one or more failures in a single Claude call.

    Args:
        adw_id: Workflow run identifier.
        failures: A single failure dict OR a list of failure dicts.
                  Each can be a StepResult (from verify), an AppStatus error,
                  a UIFinding, or a CriterionResult.

    Returns:
        TraceFixResult with resolved=True/False and fix details.

    Batching: When multiple failures are passed, they are serialized as a
    JSON array. The trace-fix slash command receives all of them at once
    and can address root causes that span multiple symptoms."""

    # Normalize to list
    if isinstance(failures, dict):
        failures = [failures]

    # Load state
    state = ADWState.load(adw_id)
    worktree = state.state.worktree_path
    delta_id = state.state.delta_id

    # Describe failures for logging
    failure_labels = []
    for f in failures:
        label = f.get("step") or f.get("screen") or f.get("criterion", "unknown")
        failure_labels.append(label)

    logger.info(
        f"Trace-fix: diagnosing {len(failures)} failure(s) "
        f"[{', '.join(failure_labels)}] for {delta_id}"
    )

    # Serialize all failures as JSON — single object if 1, array if multiple
    if len(failures) == 1:
        args_json = json.dumps(failures[0])
    else:
        args_json = json.dumps(failures)

    # Call Claude Code with /adw:trace-fix
    response = run_claude(
        command="/adw:trace-fix",
        args=args_json,
        working_dir=worktree,
        model_set=state.state.model_set,
        timeout=900,  # 15 min — trace-fix can take longer (reads many files)
    )

    # Parse structured result — fall back to unresolved on parse failure
    try:
        parsed = parse_json(response.text, TraceFixResult)
        # parse_json returns a raw list if Claude output a JSON array
        if isinstance(parsed, list):
            if parsed:
                result = TraceFixResult.model_validate(parsed[0])
            else:
                raise ValueError("Empty array returned by trace-fix")
        else:
            result = parsed
    except (ValueError, Exception) as e:
        logger.warning(f"Trace-fix: failed to parse output — {e}")
        from adw_modules.data_types import FailureSource
        result = TraceFixResult(
            resolved=False,
            failure_source=FailureSource.unknown,
            root_cause=f"Parse failure: {e}",
            compiler_layer="none",
            fix_applied="none",
        )

    # Save artifact (numbered to keep history of multiple trace-fix runs)
    artifact_name = _next_artifact_name(state)
    state.save_artifact(artifact_name, result.model_dump())

    if result.resolved:
        logger.info(
            f"Trace-fix: RESOLVED — {result.compiler_layer} layer. "
            f"Fix in worktree (not committed)."
        )
    else:
        logger.warning(
            f"Trace-fix: NOT RESOLVED — {result.root_cause[:100]}"
        )

    return result


def _next_artifact_name(state: ADWState) -> str:
    """Generate a numbered artifact name for trace-fix results.

    trace_fix_001.json, trace_fix_002.json, etc.
    Keeps full history — orchestrator can review all attempts."""
    i = 1
    while state.artifact_exists(f"trace_fix_{i:03d}.json"):
        i += 1
    return f"trace_fix_{i:03d}.json"
