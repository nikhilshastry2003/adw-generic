"""Phase 7: Handoff — print summary for human review.

This is the final phase. No Claude Code calls — it reads saved artifacts,
builds a summary, and prints it to the console. The human then reviews
the walkthrough, checks the diff, and creates the PR themselves.

Usage (called by orchestrator, not directly):
    from adw_handoff import run_handoff
    run_handoff(adw_id)
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from adw_modules import ADWState
from adw_modules.git_ops import get_changed_files, get_diff_stat

logger = logging.getLogger(__name__)


def run_handoff(adw_id: str) -> dict:
    """Execute handoff phase — build and print the summary.

    1. Load state + all saved artifacts
    2. Get git diff stat from worktree
    3. Build summary with all phase results
    4. Print to console
    5. Save as handoff.md artifact
    6. Update state → completed

    Returns:
        Summary dict with all handoff info."""

    state = ADWState.load(adw_id)
    s = state.state

    # Gather git info from worktree
    diff_stat = get_diff_stat(s.worktree_path)
    changed_files = get_changed_files(s.worktree_path)

    # Load artifacts (if they exist)
    impl_verify = _load_safe(state, "implement_verify_v01.json")
    verify = _load_safe(state, "verify_result.json")
    app_status = _load_safe(state, "app_status.json")
    ui_result = _load_safe(state, "ui_validation.json")
    acceptance = _load_safe(state, "acceptance_result.json")
    walkthrough_meta = _load_safe(state, "walkthrough_meta.json")
    self_improve = _load_safe(state, "self_improve_report.json")

    # Count trace-fix attempts
    trace_fix_count = 0
    while state.artifact_exists(f"trace_fix_{trace_fix_count + 1:03d}.json"):
        trace_fix_count += 1

    # Build summary
    summary = _build_summary(
        state=s,
        diff_stat=diff_stat,
        changed_files=changed_files,
        impl_verify=impl_verify,
        verify=verify,
        app_status=app_status,
        ui_result=ui_result,
        acceptance=acceptance,
        walkthrough_meta=walkthrough_meta,
        trace_fix_count=trace_fix_count,
        self_improve=self_improve,
    )

    # Print to console (force UTF-8 for Windows cp1252 compat)
    out = sys.stdout.buffer if hasattr(sys.stdout, 'buffer') else sys.stdout
    text_bytes = ("\n" + "=" * 60 + "\n" + summary["text"] + "\n" + "=" * 60 + "\n").encode("utf-8", errors="replace")
    out.write(text_bytes)
    out.flush()

    # Save as artifact
    state.save_artifact("handoff.md", summary["text"])

    # Mark workflow complete
    from adw_modules.data_types import ADWStatus
    state.state.status = ADWStatus.completed
    state.save("handoff")

    logger.info(f"Handoff: workflow complete for {s.delta_id}")

    return summary


def _load_safe(state: ADWState, filename: str) -> dict | None:
    """Load an artifact, returning None if it doesn't exist."""
    if state.artifact_exists(filename):
        return state.load_artifact(filename)
    return None


def _build_summary(
    state,
    diff_stat: str,
    changed_files: list[str],
    impl_verify: dict | None,
    verify: dict | None,
    app_status: dict | None,
    ui_result: dict | None,
    acceptance: dict | None,
    walkthrough_meta: dict | None,
    trace_fix_count: int,
    self_improve: dict | None,
) -> dict:
    """Build the handoff summary text and structured data."""

    lines = []
    lines.append(f"# ADW Handoff: {state.delta_id}")
    lines.append("")
    lines.append(f"**Branch:** `{state.branch_name}`")
    lines.append(f"**Worktree:** `{state.worktree_path}`")
    lines.append(f"**Phases completed:** {' -> '.join(state.phases_completed)}")
    lines.append("")

    # ── Phase results ──
    lines.append("## Phase Results")
    lines.append("")

    # Independent Verify
    if impl_verify:
        iv_outcome = impl_verify.get("outcome", "unknown")
        iv_findings = len(impl_verify.get("findings", []))
        lines.append(f"- **Independent Verify:** {iv_outcome.upper()} — {iv_findings} finding(s)")
    else:
        lines.append("- **Independent Verify:** not run")

    # Verify
    if verify:
        passed = "PASS" if verify.get("all_passed") else "FAIL"
        lines.append(f"- **Verify:** {passed} — {verify.get('new_failures', 0)} new failure(s)")
    else:
        lines.append("- **Verify:** not run")

    # App
    if app_status:
        be = "healthy" if app_status.get("backend_healthy") else "FAILED"
        fe = "healthy" if app_status.get("frontend_healthy") else "FAILED"
        lines.append(f"- **App:** backend={be}, frontend={fe}")
    else:
        lines.append("- **App:** not run")

    # UI
    if ui_result:
        ui_pass = "PASS" if ui_result.get("all_screens_pass") else "ISSUES"
        lines.append(
            f"- **UI Validate:** {ui_pass} — "
            f"{ui_result.get('screens_checked', 0)} screens, "
            f"{len(ui_result.get('screenshots', []))} screenshots"
        )
    else:
        lines.append("- **UI Validate:** not run")

    # Acceptance
    if acceptance:
        ac_pass = "PASS" if acceptance.get("all_criteria_met") else "GAPS"
        lines.append(
            f"- **Acceptance:** {ac_pass} — "
            f"{acceptance.get('criteria_met', 0)}/{acceptance.get('criteria_total', 0)} met, "
            f"{acceptance.get('criteria_gap', 0)} gap(s), "
            f"{acceptance.get('criteria_unverifiable', 0)} unverifiable"
        )
    else:
        lines.append("- **Acceptance:** not run")

    # Trace-fix
    lines.append(f"- **Trace-fix runs:** {trace_fix_count}")

    # Self-Improve
    if self_improve:
        si_status = self_improve.get("status", "unknown")
        lines.append(f"- **Self-Improve:** {si_status} — {self_improve.get('summary', '')}")
    else:
        lines.append("- **Self-Improve:** not run")

    # Walkthrough
    if walkthrough_meta:
        lines.append(
            f"- **Walkthrough:** {walkthrough_meta.get('line_count', '?')} lines, "
            f"{len(walkthrough_meta.get('layers_covered', []))} layers"
        )
    else:
        lines.append("- **Walkthrough:** not generated")

    lines.append("")

    # ── Changed files ──
    lines.append("## Changed Files")
    lines.append("")
    lines.append(f"```\n{diff_stat}\n```")
    lines.append("")

    # ── Artifacts ──
    lines.append("## Artifacts")
    lines.append("")
    agent_dir = f"agents/{state.adw_id}"
    lines.append(f"- `{agent_dir}/walkthrough.md` — code walkthrough (read this first)")
    lines.append(f"- `{agent_dir}/verify_result.json` — final verify output")
    lines.append(f"- `{agent_dir}/acceptance_result.json` — criteria check")
    lines.append(f"- `{agent_dir}/ui_validation.json` — screen findings")
    if ui_result and ui_result.get("screenshots"):
        lines.append(f"- `{agent_dir}/screenshots/` — screen captures")
    lines.append(f"- `{agent_dir}/execution.log` — full debug log")
    lines.append("")

    # ── Next steps ──
    lines.append("## Next Steps (Human)")
    lines.append("")
    lines.append(f"1. Read the walkthrough: `{agent_dir}/walkthrough.md`")
    lines.append(f"2. Review the diff: `cd {state.worktree_path} && git diff origin/main`")
    lines.append(f"3. If satisfied, push and create PR:")
    lines.append(f"   ```bash")
    lines.append(f"   cd {state.worktree_path}")
    lines.append(f"   git push -u origin {state.branch_name}")
    lines.append(f"   # Then use /adw:pr or gh pr create")
    lines.append(f"   ```")
    lines.append(f"4. If changes needed, edit in the worktree and commit manually")
    lines.append("")

    text = "\n".join(lines)

    return {
        "text": text,
        "delta_id": state.delta_id,
        "branch": state.branch_name,
        "worktree": state.worktree_path,
        "phases_completed": state.phases_completed,
        "trace_fix_count": trace_fix_count,
        "files_changed": len(changed_files),
        "verify_passed": verify.get("all_passed") if verify else None,
        "acceptance_passed": acceptance.get("all_criteria_met") if acceptance else None,
    }
