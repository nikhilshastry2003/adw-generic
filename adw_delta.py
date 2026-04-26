"""ADW Orchestrator — task lifecycle or pre-push verification.

Two modes:

  Task mode — implement a task from blueprint, verify, validate, handoff:
    python adw_delta.py TASK-001 [--model-set base|heavy]

  Branch mode — verify an existing branch before push (skip implement):
    python adw_delta.py --branch [--spec path/to/spec.md]

  Resume a halted workflow:
    python adw_delta.py --resume <adw-id>

Both modes run the same phase pipeline. Branch mode skips Phase 1 (implement)
and optionally skips Phase 5 (acceptance) if no --spec is provided.

Requires .adw.yml in the repo root. Run from the repo root.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from adw_modules import (
    ADWState,
    make_adw_id,
    setup_logger,
    check_env,
    create_worktree,
    get_ports_for_adw,
    run_claude,
)
from adw_modules.data_types import ADWStatus
from adw_modules.utils import parse_json

from adw_implement import run_implement
from adw_verify import run_verify
from adw_trace_fix import run_trace_fix
from adw_run_app import run_app, stop_app
from adw_ui_validate import run_ui_validate, get_ui_failures
from adw_acceptance import run_acceptance, get_acceptance_failures
from adw_walkthrough import run_walkthrough
from adw_handoff import run_handoff


# ─── Retry limits ───────────────────────────────────────────────────────────

MAX_VERIFY_FIX = 4       # verify → trace-fix → verify (cascading build/type fixes)
MAX_APP_FIX = 3           # start → trace-fix → verify → start (runtime errors)
MAX_UI_FIX = 2            # screenshot → trace-fix → verify → start → screenshot
MAX_ACCEPTANCE_FIX = 3    # check → trace-fix → verify → check (feature gaps)
MAX_IMPLEMENT_VERIFY_FIX = 2  # implement-verify → trace-fix → implement-verify


# ─── Delta discovery ────────────────────────────────────────────────────────


def find_delta_folder(delta_id: str) -> str:
    """Find the task/delta folder from an ID.

    Searches the tasks.folder defined in .adw.yml for a subfolder
    starting with the given ID. Returns the relative path."""
    from adw_modules.config import get_tasks_config
    tasks_cfg = get_tasks_config()
    tasks_dir = Path(tasks_cfg["folder"])

    if not tasks_dir.exists():
        raise FileNotFoundError(
            f"Tasks directory not found: {tasks_dir}. "
            f"Set tasks.folder in .adw.yml."
        )

    matches = list(tasks_dir.glob(f"{delta_id}*"))
    if not matches:
        raise FileNotFoundError(
            f"No task folder found for '{delta_id}' in {tasks_dir}"
        )
    if len(matches) > 1:
        raise ValueError(
            f"Multiple task folders match '{delta_id}': {matches}"
        )
    return str(matches[0])


def read_delta_json(delta_folder: str) -> dict:
    """Read delta.json from a delta folder."""
    delta_path = Path(delta_folder) / "delta.json"
    if not delta_path.exists():
        raise FileNotFoundError(f"delta.json not found at {delta_path}")
    return json.loads(delta_path.read_text(encoding="utf-8"))


def derive_branch_name(delta_id: str, delta_folder: str) -> str:
    """Derive branch name from delta ID and folder slug.

    TASK-001 + tasks/TASK-001-add-feature
    → task-001-add-feature"""
    folder_name = Path(delta_folder).name  # RD-003-condition-threshold
    return folder_name.lower()


# ─── Orchestrator ───────────────────────────────────────────────────────────


def run_delta(delta_id: str, model_set: str = "base") -> dict:
    """Orchestrate full delta lifecycle.

    Returns the handoff summary dict, or halts with status info."""

    adw_id = make_adw_id()
    logger = setup_logger(adw_id)

    logger.info(f"Starting ADW for {delta_id} (adw_id={adw_id})")

    # ─── Pre-flight ─────────────────────────────────────────────────
    if not check_env(logger):
        logger.error("Environment check failed — aborting")
        sys.exit(1)

    # ─── Discover delta ─────────────────────────────────────────────
    delta_folder = find_delta_folder(delta_id)
    delta_json = read_delta_json(delta_folder)
    logger.info(f"Delta folder: {delta_folder}")

    # Branch: use delta.json branch if set, otherwise derive from folder
    branch_name = delta_json.get("branch") or derive_branch_name(
        delta_id, delta_folder
    )
    logger.info(f"Branch: {branch_name}")

    # ─── Create worktree + allocate ports ───────────────────────────
    worktree_path = create_worktree(adw_id, branch_name)
    backend_port, frontend_port = get_ports_for_adw(adw_id)
    logger.info(
        f"Worktree: {worktree_path} | "
        f"Ports: {backend_port}/{frontend_port}"
    )

    # ─── Initialize state ───────────────────────────────────────────
    from adw_modules.config import get_tasks_config
    tasks_cfg = get_tasks_config()
    state = ADWState(adw_id)
    state.update(
        delta_id=delta_id,
        branch_name=branch_name,
        worktree_path=worktree_path,
        delta_folder=delta_folder,
        plan_file=f"{delta_folder}/{tasks_cfg['plan_file']}",
        analysis_file=f"{delta_folder}/{tasks_cfg['spec_file']}",
        backend_port=backend_port,
        frontend_port=frontend_port,
        model_set=model_set,
    )
    state.save("setup")

    return _run_phases(adw_id, state, logger, completed=set())


def resume_delta(adw_id: str) -> dict:
    """Resume a halted/crashed workflow from the last completed phase.

    Loads existing state (worktree, ports, delta info) and skips all
    phases that already completed successfully."""

    state = ADWState.load(adw_id)
    logger = setup_logger(adw_id)

    completed = set(state.state.phases_completed)
    delta_id = state.state.delta_id

    # Un-block the state so phases can proceed
    if state.is_blocked():
        state.state.status = ADWStatus.running

    logger.info(
        f"Resuming ADW {adw_id} for {delta_id} — "
        f"completed phases: {', '.join(completed) or '(none)'}"
    )

    # Pre-flight
    if not check_env(logger):
        logger.error("Environment check failed — aborting")
        sys.exit(1)

    return _run_phases(adw_id, state, logger, completed=completed)


def run_branch(
    spec_file: str = "",
    model_set: str = "base",
) -> dict:
    """Pre-push verification — run pipeline on the current branch.

    Skips Phase 1 (implement — code is already written by the developer).
    Skips Phase 5 (acceptance) if no spec_file is provided.
    Runs: verify → run-app → UI validate → [acceptance] → walkthrough → handoff."""

    adw_id = make_adw_id()
    logger = setup_logger(adw_id)

    # ─── Pre-flight ─────────────────────────────────────────────────
    if not check_env(logger):
        logger.error("Environment check failed — aborting")
        sys.exit(1)

    # ─── Detect current branch ───────────────────────────────────────
    result = subprocess.run(
        ["git", "branch", "--show-current"],
        capture_output=True, text=True,
    )
    branch_name = result.stdout.strip()
    if not branch_name:
        logger.error("Not on a branch (detached HEAD?) — aborting")
        sys.exit(1)

    logger.info(
        f"Starting ADW branch verification for '{branch_name}' "
        f"(adw_id={adw_id})"
    )

    # ─── Use current directory (deps already installed) ─────────────
    worktree_path = str(Path.cwd().resolve())
    backend_port, frontend_port = get_ports_for_adw(adw_id)
    logger.info(
        f"Working dir: {worktree_path} | "
        f"Ports: {backend_port}/{frontend_port}"
    )

    # ─── Initialize state ───────────────────────────────────────────
    state = ADWState(adw_id)
    state.update(
        delta_id=branch_name,
        branch_name=branch_name,
        worktree_path=worktree_path,
        delta_folder="",
        plan_file="",
        analysis_file=spec_file,
        backend_port=backend_port,
        frontend_port=frontend_port,
        model_set=model_set,
    )
    state.save("setup")

    # Pre-populate completed phases: skip implement + independent verify
    # (code already exists in branch mode — nothing to falsify)
    skip = {"implement", "implement_verify"}

    # Skip acceptance if no spec file
    if not spec_file:
        skip.add("acceptance")
        logger.info("Branch mode: no --spec provided, skipping acceptance")

    return _run_phases(adw_id, state, logger, completed=skip)


def _run_phases(
    adw_id: str,
    state: ADWState,
    logger,
    completed: set[str],
) -> dict:
    """Execute the phase pipeline, skipping any phases in `completed`.

    This is the shared core for both run_delta (fresh) and resume_delta."""

    def _done(phase: str) -> bool:
        """Check if a phase was already completed (for resume)."""
        return phase in completed

    # ─── PHASE 1: IMPLEMENT ────────────────────────────────────────
    if _done("implement"):
        logger.info("═══ Phase 1: Implement (skipped — already done) ═══")
    else:
        state.start_phase("implement")
        logger.info("═══ Phase 1: Implement ═══")
        try:
            run_implement(adw_id)
            logger.info("Phase 1: Implementation committed")
        except Exception as e:
            logger.error(f"Phase 1 failed: {e}")
            return _halt(state, "implement", str(e))

    # ─── PHASE 1.5: INDEPENDENT VERIFY (feedback loop) ─────────────
    # Cognitively isolated falsification — different model, read-only tools
    if _done("implement_verify"):
        logger.info("═══ Phase 1.5: Independent Verify (skipped) ═══")
    else:
        state.start_phase("implement_verify")
        logger.info("═══ Phase 1.5: Independent Verification ═══")
        s = state.state

        for iv_attempt in range(1, MAX_IMPLEMENT_VERIFY_FIX + 1):
            iv_input = json.dumps({
                "delta_id": s.delta_id,
                "delta_folder": s.delta_folder,
                "spec_file": s.analysis_file,
                "plan_file": s.plan_file,
                "position_id": s.delta_id,
                "client": s.client,
                "iteration": iv_attempt,
            })

            iv_response = run_claude(
                command="/adw:implement-verify",
                args=iv_input,
                working_dir=s.worktree_path,
                model_set=s.model_set,
                timeout=600,
            )

            try:
                iv_result = parse_json(iv_response.text)
            except (ValueError, Exception) as e:
                logger.warning(f"Phase 1.5: parse failed — {e}")
                iv_result = {"outcome": "proceed", "findings": [], "learnings": []}

            state.save_artifact(f"implement_verify_v{iv_attempt:02d}.json", iv_result)
            outcome = iv_result.get("outcome", "proceed")
            findings = iv_result.get("findings", [])

            if outcome == "proceed":
                logger.info(f"Phase 1.5: PROCEED — {len(findings)} finding(s)")
                break

            if outcome == "escalate":
                logger.error("Phase 1.5: ESCALATE — architectural issues")
                return _halt(state, "implement_verify", "Verifier escalated")

            # fix_needed → feed findings to trace-fix, retry
            logger.warning(
                f"Phase 1.5: fix_needed — {len(findings)} finding(s) "
                f"(attempt {iv_attempt}/{MAX_IMPLEMENT_VERIFY_FIX})"
            )
            if iv_attempt < MAX_IMPLEMENT_VERIFY_FIX:
                run_trace_fix(adw_id, findings)

    # ─── PHASE 2: VERIFY (feedback loop) ───────────────────────────
    if _done("verify"):
        logger.info("═══ Phase 2: Verify (skipped — already done) ═══")
    else:
        state.start_phase("verify")
        logger.info("═══ Phase 2: Build → Generate → Typecheck ═══")
        verify_passed = False

        for attempt in range(1, MAX_VERIFY_FIX + 1):
            verify = run_verify(adw_id)

            if verify.all_passed:
                logger.info(f"Phase 2: PASSED (attempt {attempt})")
                verify_passed = True
                break

            logger.warning(
                f"Phase 2: {verify.new_failures} failure(s) "
                f"(attempt {attempt}/{MAX_VERIFY_FIX})"
            )

            if attempt == MAX_VERIFY_FIX:
                break

            # Feed all failures to trace-fix in one call
            failed_steps = [r.model_dump() for r in verify.results if not r.passed]
            run_trace_fix(adw_id, failed_steps)

        if not verify_passed:
            return _halt(state, "verify", "Max verify retries exceeded")

    # ─── PHASE 3: RUN APP (feedback loop) ──────────────────────────
    if _done("run_app"):
        logger.info("═══ Phase 3: Run App (skipped — already done) ═══")
    else:
        state.start_phase("run_app")
        logger.info("═══ Phase 3: Start App ═══")
        app_healthy = False

        for attempt in range(1, MAX_APP_FIX + 1):
            app_status = run_app(adw_id)

            if app_status.backend_healthy and app_status.frontend_healthy:
                logger.info(f"Phase 3: HEALTHY (attempt {attempt})")
                app_healthy = True
                break

            logger.warning(
                f"Phase 3: startup failed (attempt {attempt}/{MAX_APP_FIX})"
            )

            if attempt == MAX_APP_FIX:
                break

            # Feed all startup errors to trace-fix in one call
            startup_failures = [
                {"step": "app_startup", "passed": False,
                 "command": "uvicorn main:app", "error": error}
                for error in app_status.startup_errors
            ]
            if startup_failures:
                run_trace_fix(adw_id, startup_failures)

            # Re-verify after fix before retrying app start
            re_verify = run_verify(adw_id)
            if not re_verify.all_passed:
                logger.warning("Phase 3: re-verify failed after trace-fix")

        if not app_healthy:
            stop_app(adw_id)
            return _halt(state, "run_app", "App failed to start")

    # ─── PHASE 4: UI VALIDATE (feedback loop) ─────────────────────
    if _done("ui_validate"):
        logger.info("═══ Phase 4: UI Validate (skipped — already done) ═══")
    else:
        state.start_phase("ui_validate")
        logger.info("═══ Phase 4: UI Validation ═══")
        ui_passed = False

        for attempt in range(1, MAX_UI_FIX + 1):
            ui_result = run_ui_validate(adw_id)

            if ui_result.all_screens_pass:
                logger.info(f"Phase 4: PASSED (attempt {attempt})")
                ui_passed = True
                break

            failures = get_ui_failures(ui_result)
            logger.warning(
                f"Phase 4: {len(failures)} issue(s) "
                f"(attempt {attempt}/{MAX_UI_FIX})"
            )

            if attempt == MAX_UI_FIX or not failures:
                break

            # Feed all UI failures to trace-fix in one call
            run_trace_fix(adw_id, failures)

            # Re-verify + restart app after fix
            re_verify = run_verify(adw_id)
            if not re_verify.all_passed:
                logger.warning("Phase 4: re-verify failed after trace-fix")

            stop_app(adw_id)
            re_app = run_app(adw_id)
            if not (re_app.backend_healthy and re_app.frontend_healthy):
                logger.warning("Phase 4: app restart failed after trace-fix")

        if not ui_passed:
            stop_app(adw_id)
            # UI issues are non-blocking — proceed with warning
            logger.warning(
                "Phase 4: UI issues remain — proceeding to acceptance"
            )

    # ─── PHASE 5: ACCEPTANCE CHECK (feedback loop) ─────────────────
    if _done("acceptance"):
        logger.info("═══ Phase 5: Acceptance (skipped — already done) ═══")
    else:
        state.start_phase("acceptance")
        logger.info("═══ Phase 5: Acceptance Criteria ═══")
        acceptance_passed = False

        for attempt in range(1, MAX_ACCEPTANCE_FIX + 1):
            acceptance = run_acceptance(adw_id)

            if acceptance.all_criteria_met:
                logger.info(f"Phase 5: ALL MET (attempt {attempt})")
                acceptance_passed = True
                break

            failures = get_acceptance_failures(acceptance)
            logger.warning(
                f"Phase 5: {len(failures)} gap(s) "
                f"(attempt {attempt}/{MAX_ACCEPTANCE_FIX})"
            )

            if attempt == MAX_ACCEPTANCE_FIX:
                break

            # Feed all gaps/blockers to trace-fix in one call
            run_trace_fix(adw_id, failures)

            # Re-verify after fix
            re_verify = run_verify(adw_id)
            if not re_verify.all_passed:
                logger.warning("Phase 5: re-verify failed after trace-fix")

        if not acceptance_passed:
            stop_app(adw_id)
            return _halt(state, "acceptance", "Acceptance criteria not met")

    # ─── PHASE 6: WALKTHROUGH ──────────────────────────────────────
    if _done("walkthrough"):
        logger.info("═══ Phase 6: Walkthrough (skipped — already done) ═══")
    else:
        state.start_phase("walkthrough")
        logger.info("═══ Phase 6: Walkthrough Generation ═══")
        try:
            run_walkthrough(adw_id)
        except Exception as e:
            # Walkthrough failure is non-blocking — the code is ready
            logger.warning(f"Phase 6: walkthrough generation failed: {e}")

    # ─── CLEANUP: Stop app ─────────────────────────────────────────
    stop_app(adw_id)

    # ─── PHASE 7: SELF-IMPROVE (non-blocking) ────────────────────
    # ACT → LEARN → REUSE: update compiler expertise with delta learnings
    if _done("self_improve"):
        logger.info("═══ Phase 7: Self-Improve (skipped) ═══")
    else:
        state.start_phase("self_improve")
        logger.info("═══ Phase 7: Self-Improve (Expertise Update) ═══")
        try:
            s = state.state

            # Collect trace-fix history for learning material
            trace_fixes = []
            i = 1
            while state.artifact_exists(f"trace_fix_{i:03d}.json"):
                trace_fixes.append(state.load_artifact(f"trace_fix_{i:03d}.json"))
                i += 1

            # Collect verification findings
            verify_data = None
            if state.artifact_exists("implement_verify_v01.json"):
                verify_data = state.load_artifact("implement_verify_v01.json")

            si_input = json.dumps({
                "delta_id": s.delta_id,
                "trace_fix_history": trace_fixes,
                "verification_findings": verify_data,
            })

            # Read prompt from expertise .md file (not a slash command)
            si_prompt_file = Path("adws/expertise/self-improve.md")
            si_prompt = si_prompt_file.read_text(encoding="utf-8")

            import os
            env = {**os.environ}
            env.pop("CLAUDECODE", None)

            si_proc = subprocess.run(
                ["claude", "-p", f"{si_prompt}\n\n{si_input}",
                 "--model", "sonnet", "--output-format", "text"],
                cwd=s.worktree_path,
                capture_output=True, text=True,
                timeout=300, env=env,
                encoding="utf-8", errors="replace",
            )

            if si_proc.returncode == 0:
                try:
                    si_result = parse_json(si_proc.stdout)
                except (ValueError, Exception):
                    si_result = {"status": "completed", "summary": "Output not parseable"}
                state.save_artifact("self_improve_report.json", si_result)
                logger.info(f"Phase 7: {si_result.get('status', 'done')} — {si_result.get('summary', '')}")
            else:
                logger.warning(f"Phase 7: claude returned {si_proc.returncode}")

        except Exception as e:
            # Non-blocking — failure doesn't halt workflow
            logger.warning(f"Phase 7: self-improve failed: {e}")

    # ─── PHASE 8: HANDOFF ─────────────────────────────────────────
    if _done("handoff"):
        logger.info("═══ Phase 8: Handoff (skipped — already done) ═══")
        return {"halted": False, "adw_id": adw_id, "resumed": True}
    else:
        state.start_phase("handoff")
        logger.info("═══ Phase 8: Handoff ═══")
        summary = run_handoff(adw_id)
        return summary


def _halt(state: ADWState, phase: str, reason: str) -> dict:
    """Mark workflow as blocked and return halt info."""
    state.halt(phase)
    logger = state.state  # for delta_id
    print(f"\n{'=' * 60}")
    print(f"  ADW HALTED at phase: {phase}")
    print(f"  Delta: {state.state.delta_id}")
    print(f"  ADW ID: {state.adw_id}")
    print(f"  Reason: {reason}")
    print(f"  Worktree: {state.state.worktree_path}")
    print(f"\n  Artifacts: agents/{state.adw_id}/")
    print(f"  Log: agents/{state.adw_id}/execution.log")
    print(f"{'=' * 60}\n")

    return {
        "halted": True,
        "phase": phase,
        "reason": reason,
        "adw_id": state.adw_id,
        "delta_id": state.state.delta_id,
    }


# ─── CLI Entry Point ───────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="ADW Orchestrator — delta lifecycle or pre-push verification"
    )
    parser.add_argument(
        "delta_id",
        nargs="?",
        help="Delta ID (e.g., RD-003) — runs full delta lifecycle",
    )
    parser.add_argument(
        "--model-set",
        choices=["base", "heavy"],
        default="base",
        help="Model tier: base (sonnet default) or heavy (opus where it matters)",
    )
    parser.add_argument(
        "--resume",
        metavar="ADW_ID",
        help="Resume a halted/crashed workflow by its ADW ID",
    )
    parser.add_argument(
        "--branch",
        action="store_true",
        help="Branch mode: verify current branch before push (skip implement)",
    )
    parser.add_argument(
        "--spec",
        metavar="PATH",
        default="",
        help="Path to spec/analysis file for acceptance criteria (branch mode)",
    )

    args = parser.parse_args()

    if args.resume:
        result = resume_delta(args.resume)
    elif args.branch:
        result = run_branch(
            spec_file=args.spec,
            model_set=args.model_set,
        )
    elif args.delta_id:
        result = run_delta(args.delta_id, args.model_set)
    else:
        parser.error("one of: delta_id, --branch, or --resume is required")
        return

    # Exit code: 0 for success, 1 for halt
    if result.get("halted"):
        sys.exit(1)


if __name__ == "__main__":
    main()
