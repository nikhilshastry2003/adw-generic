"""Phase 6: Walkthrough — generate code walkthrough document.

Calls /adw:walkthrough via Claude Code CLI. Produces a walkthrough.md
with code snippets grouped by compiler layer, linked to acceptance criteria.
This is the educational artifact that helps the human reviewer understand
what changed and why.

Usage (called by orchestrator, not directly):
    from adw_walkthrough import run_walkthrough
    result = run_walkthrough(adw_id)
"""

from __future__ import annotations

import json
import logging

from adw_modules import ADWState, run_claude
from adw_modules.utils import parse_json

logger = logging.getLogger(__name__)


def run_walkthrough(adw_id: str) -> dict:
    """Execute walkthrough generation phase for a workflow run.

    1. Load state for delta folder, spec path, position, client
    2. Build input JSON with output file path
    3. Call Claude Code with /adw:walkthrough
    4. Parse confirmation JSON (file path + stats)
    5. Save artifact reference + update state
    6. Return result dict for orchestrator

    Returns:
        Dict with walkthrough_file, layers_covered, files_documented,
        criteria_mapped, line_count."""

    # Load state
    state = ADWState.load(adw_id)
    s = state.state

    # Output path — under the agent directory
    output_file = str(state.state_dir / "walkthrough.md")

    # Derive spec file path — may not exist in branch mode
    spec_file = ""
    if s.delta_folder:
        candidate = f"{s.delta_folder}/2-spec.md"
        from pathlib import Path as _Path
        if _Path(s.worktree_path, candidate).exists():
            spec_file = candidate

    logger.info(f"Walkthrough: generating for {s.delta_id}")

    # Build input JSON for the slash command
    input_data = {
        "delta_id": s.delta_id,
        "delta_folder": s.delta_folder,
        "output_file": output_file,
        "position_id": s.delta_id,
        "client": s.client,
    }
    if spec_file:
        input_data["spec_file"] = spec_file
    input_json = json.dumps(input_data)

    # Call Claude Code with /adw:walkthrough
    # Uses opus — needs to read diffs, understand layers, write prose
    response = run_claude(
        command="/adw:walkthrough",
        args=input_json,
        working_dir=s.worktree_path,
        model_set=s.model_set,
        timeout=900,  # 15 min — reads many files, writes long document
    )

    # Parse the confirmation JSON — fall back on parse failure
    try:
        result = parse_json(response.text)
    except (ValueError, Exception) as e:
        logger.warning(f"Walkthrough: failed to parse output — {e}")
        result = {"walkthrough_file": output_file, "error": str(e)}

    # Verify the walkthrough file was actually written
    from pathlib import Path as _Path
    wt_path = _Path(output_file)
    if wt_path.exists() and wt_path.stat().st_size > 0:
        result["line_count"] = len(wt_path.read_text(encoding="utf-8").splitlines())
        logger.info(f"Walkthrough: file confirmed at {output_file}")
    else:
        logger.warning(
            f"Walkthrough: file NOT created at {output_file} — "
            "Claude may have failed to write it. Saving raw response as fallback."
        )
        # Save Claude's raw response as the walkthrough if no file was written
        wt_path.parent.mkdir(parents=True, exist_ok=True)
        wt_path.write_text(
            f"# Walkthrough: {s.delta_id}\n\n"
            f"> Auto-generated walkthrough (raw output — structured generation failed)\n\n"
            f"{response.text}\n",
            encoding="utf-8",
        )
        result["line_count"] = len(response.text.splitlines()) + 3
        result["fallback"] = True

    # Save a reference to the walkthrough location
    state.save_artifact("walkthrough_meta.json", result)

    # Update state
    state.save("walkthrough")
    logger.info(
        f"Walkthrough: DONE — {result.get('layers_covered', [])} layers, "
        f"{result.get('files_documented', 0)} files, "
        f"{result.get('line_count', 0)} lines"
    )

    return result
