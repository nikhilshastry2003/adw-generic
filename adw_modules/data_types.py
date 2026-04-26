"""Shared data types for the ADW orchestration system.

Every phase produces and consumes these types. The orchestrator reads their
fields to decide: proceed, retry, or halt. Pydantic validates structure
at boundaries so malformed JSON fails fast instead of cascading."""

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel


# ─── Enums ───────────────────────────────────────────────────────────────────


class ADWStatus(str, Enum):
    """Workflow lifecycle states."""
    running = "running"
    blocked = "blocked"
    completed = "completed"
    ready_for_review = "ready_for_review"
    ready_for_pr = "ready_for_pr"


class FailureSource(str, Enum):
    """Where a failure originated — determines how trace-fix investigates."""
    compiler_build = "compiler_build"
    generation = "generation"
    typecheck = "typecheck"
    app_startup = "app_startup"
    ui_validation = "ui_validation"
    acceptance = "acceptance"
    environment = "environment"
    unknown = "unknown"


class ProjectLayer(str, Enum):
    """Project layer stack — trace-fix walks these to find root cause.
    Generic names; map to your project's actual layers in repo-expertise.yaml."""
    source = "source"
    schema = "schema"
    pipeline = "pipeline"
    template = "template"
    runtime = "runtime"
    config = "config"
    environment = "environment"
    none = "none"


class CriterionStatus(str, Enum):
    """How an acceptance criterion was classified."""
    met = "met"
    unverifiable = "unverifiable"
    gap = "gap"
    blocker = "blocker"


class UIFindingStatus(str, Enum):
    """How a UI screen compared against the wireframe."""
    match = "match"
    minor_diff = "minor_diff"
    missing = "missing"
    broken = "broken"


# ─── Workflow State ──────────────────────────────────────────────────────────


class DeltaState(BaseModel):
    """Persistent state for a single delta workflow run.

    Saved to agents/{adw_id}/adw_state.json after every phase transition.
    The orchestrator loads this to resume or to pass context to phase scripts."""

    adw_id: str
    delta_id: str
    branch_name: str
    worktree_path: str
    delta_folder: str
    plan_file: str
    analysis_file: str
    backend_port: int = 0
    frontend_port: int = 0
    model_set: str = "base"
    phases_completed: list[str] = []
    current_phase: str = "setup"
    status: ADWStatus = ADWStatus.running


# ─── Phase 2: Verify ────────────────────────────────────────────────────────


class StepResult(BaseModel):
    """Result of a single verification step (build, generate, or typecheck).

    The orchestrator checks `passed` — if False, it feeds this object
    to trace-fix as the failure to diagnose."""

    step: str
    passed: bool
    command: str
    error: str | None = None


class VerifyResult(BaseModel):
    """Output from Phase 2: build + generate + typecheck.

    The orchestrator reads `all_passed` to decide: proceed to Phase 3,
    or enter the trace-fix loop. `baseline_errors` lets it distinguish
    pre-existing failures from new ones introduced by this delta."""

    delta_id: str
    timestamp: str
    results: list[StepResult]
    baseline_errors: list[str] = []
    new_failures: int = 0
    all_passed: bool = False


# ─── Phase 3: Run App ───────────────────────────────────────────────────────


class AppStatus(BaseModel):
    """Output from Phase 3: app startup health check.

    Both backend and frontend must be healthy to proceed to UI validation.
    startup_errors are fed to trace-fix if either fails.
    PIDs are tracked so the orchestrator can kill processes after downstream phases."""

    backend_url: str
    frontend_url: str
    backend_healthy: bool = False
    frontend_healthy: bool = False
    backend_pid: int | None = None
    frontend_pid: int | None = None
    startup_errors: list[str] = []


# ─── Phase 4: UI Validate ───────────────────────────────────────────────────


class UIFinding(BaseModel):
    """Single screen comparison result.

    `missing`, `broken`, and `minor_diff` findings trigger trace-fix.
    Only `match` is informational (no action needed)."""

    screen: str
    status: UIFindingStatus
    note: str


class UIValidation(BaseModel):
    """Output from Phase 4: Playwright screenshots + wireframe comparison.

    The orchestrator checks `all_screens_pass`. Screenshots are attached
    to the PR body and referenced in walkthrough.md."""

    screens_checked: int = 0
    screenshots: list[str] = []
    findings: list[UIFinding] = []
    all_screens_pass: bool = False


# ─── Phase 5: Acceptance Check ──────────────────────────────────────────────


class CriterionResult(BaseModel):
    """Single acceptance criterion evaluation.

    `gap` or `blocker` criteria are fed to trace-fix.
    `evidence` shows what the check found (grep match, file path, etc.)."""

    criterion: str
    status: CriterionStatus
    evidence: str


class AcceptanceResult(BaseModel):
    """Output from Phase 5: acceptance criteria from 2-analysis.md.

    The orchestrator checks `all_criteria_met`. If False, it feeds each
    gap/blocker to trace-fix, then re-runs acceptance check."""

    delta_id: str
    criteria_total: int = 0
    criteria_met: int = 0
    criteria_gap: int = 0
    criteria_unverifiable: int = 0
    criteria_blocker: int = 0
    results: list[CriterionResult] = []
    all_criteria_met: bool = False


# ─── Trace-Fix ───────────────────────────────────────────────────────────────


class TraceFixResult(BaseModel):
    """Output from trace-fix: the feedback mechanism.

    Every phase can produce failures. Trace-fix takes a failure,
    walks the compiler layer stack to find root cause, patches the source,
    and re-runs the failing command to confirm the fix.

    `compiler_layer` tells the developer which part of the compiler was wrong.
    `files_changed` shows exactly what was patched."""

    resolved: bool
    failure_source: FailureSource
    root_cause: str
    compiler_layer: str
    fix_applied: str
    files_changed: list[str] = []
    verification_passed: bool = False
