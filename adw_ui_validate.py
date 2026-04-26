"""Phase 4: UI Validate — screenshot screens, structural check against manifest.

Screenshots are captured deterministically via Playwright Python (adw_screenshot.py).
Structural checks are done by /adw:ui-validate slash command via Claude Code CLI.
The slash command receives pre-captured screenshot paths so it focuses on analysis.

Usage (called by orchestrator, not directly):
    from adw_ui_validate import run_ui_validate
    result = run_ui_validate(adw_id)
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from adw_modules import ADWState, run_claude
from adw_modules.data_types import UIValidation
from adw_modules.utils import parse_json
from adw_screenshot import capture_all_screens

logger = logging.getLogger(__name__)


def _derive_app_name(position_id: str) -> str:
    """Derive app directory name from position ID.

    task-001-add-feature -> task-001-add-feature (use delta_id directly)
    pos-shift-supervisors-001 -> shift-supervisors"""
    name = position_id
    if name.startswith("pos-"):
        name = name[4:]
    name = re.sub(r"-\d{3}$", "", name)
    return name


def run_ui_validate(adw_id: str) -> UIValidation:
    """Execute UI validation phase for a workflow run.

    1. Load state for ports, position, client
    2. Capture screenshots of ALL screens via Playwright Python
    3. Build input JSON for /adw:ui-validate (with screenshot paths)
    4. Call Claude Code for structural analysis
    5. Parse UIValidation from output
    6. Merge pre-captured screenshot paths into result
    7. Save artifact + update state
    8. Return result for orchestrator decision"""

    # Load state
    state = ADWState.load(adw_id)
    s = state.state
    app_name = _derive_app_name(s.delta_id)

    logger.info(f"UI-validate: checking screens for {app_name}")

    # Ensure screenshots directory
    screenshot_dir = state.ensure_dir("screenshots")

    # Build manifest path (resolve to absolute for Playwright)
    manifest_rel = (
        f"{s.delta_folder}/spec.md"
    )
    manifest_abs = str(Path(s.worktree_path) / manifest_rel)

    frontend_url = f"http://localhost:{s.frontend_port}"

    # ── Step 1: Deterministic screenshot capture ──────────────────────
    try:
        screenshot_paths = capture_all_screens(
            manifest_path=manifest_abs,
            frontend_url=frontend_url,
            screenshot_dir=str(screenshot_dir),
        )
        logger.info(
            f"UI-validate: captured {len(screenshot_paths)} screenshots"
        )
    except Exception as e:
        logger.warning(f"UI-validate: screenshot capture failed — {e}")
        screenshot_paths = []

    # ── Step 2: Structural analysis via Claude ────────────────────────
    input_json = json.dumps({
        "frontend_url": frontend_url,
        "backend_url": f"http://localhost:{s.backend_port}",
        "position_id": s.delta_id,
        "client": s.client,
        "manifest_path": manifest_rel,
        "screenshot_dir": str(screenshot_dir),
        "pre_captured_screenshots": screenshot_paths,
    })

    response = run_claude(
        command="/adw:ui-validate",
        args=input_json,
        working_dir=s.worktree_path,
        model_set=s.model_set,
        timeout=600,  # 10 min
    )

    # Parse structured result — fall back on parse failure
    try:
        result = parse_json(response.text, UIValidation)
    except (ValueError, Exception) as e:
        logger.warning(f"UI-validate: failed to parse output — {e}")
        result = UIValidation(all_screens_pass=False)

    # Merge pre-captured screenshots if Claude's result is missing them
    if screenshot_paths and len(result.screenshots) < len(screenshot_paths):
        result.screenshots = screenshot_paths

    # Save artifact
    state.save_artifact("ui_validation.json", result.model_dump())

    # Update state
    if result.all_screens_pass:
        state.save("ui_validate")
        logger.info(
            f"UI-validate: PASSED — {result.screens_checked} screens, "
            f"{len(result.screenshots)} screenshots"
        )
    else:
        state.save("ui_validate_failed")
        failed = [
            f.screen for f in result.findings
            if f.status.value in ("missing", "broken", "minor_diff")
        ]
        logger.warning(
            f"UI-validate: FAILED — issues in: {', '.join(failed)}"
        )

    return result


def get_ui_failures(result: UIValidation) -> list[dict]:
    """Extract actionable failures from UI validation result.

    Returns a list of failure dicts suitable for feeding to trace-fix.
    Includes 'missing', 'broken', and 'minor_diff' findings — all
    non-match statuses warrant investigation and potential fix."""
    failures = []
    for finding in result.findings:
        if finding.status.value in ("missing", "broken", "minor_diff"):
            failures.append({
                "screen": finding.screen,
                "status": finding.status.value,
                "note": finding.note,
            })
    return failures
