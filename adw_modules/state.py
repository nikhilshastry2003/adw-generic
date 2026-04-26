"""Persistent state management for ADW workflows.

Each workflow run gets a directory at agents/{adw_id}/ containing:
  - adw_state.json   — the DeltaState, updated after every phase
  - baseline.json     — pre-existing errors snapshot (Phase -1)
  - verify_result.json — latest verification output (Phase 2)
  - review_result.json — acceptance check output (Phase 5)
  - screenshots/       — Playwright captures (Phase 4)
  - execution.log      — combined workflow log

State flows between phases via the filesystem, not in-memory —
because each phase runs as a separate Claude Code subprocess."""

from __future__ import annotations

import json
from pathlib import Path

from .data_types import ADWStatus, DeltaState


AGENTS_DIR = Path("agents")


class ADWState:
    """Manages persistent DeltaState for a single workflow run."""

    STATE_FILENAME = "adw_state.json"

    def __init__(self, adw_id: str) -> None:
        self.adw_id = adw_id
        self.state_dir = AGENTS_DIR / adw_id
        self.state = DeltaState(
            adw_id=adw_id,
            delta_id="",
            branch_name="",
            worktree_path="",
            delta_folder="",
            plan_file="",
            analysis_file="",
            backend_port=0,
            frontend_port=0,
        )

    # ─── Core operations ─────────────────────────────────────────────────

    def update(self, **kwargs) -> None:
        """Update state fields. Validates via Pydantic — bad values raise."""
        for key, value in kwargs.items():
            if not hasattr(self.state, key):
                raise AttributeError(f"DeltaState has no field '{key}'")
            setattr(self.state, key, value)

    def save(self, phase: str) -> None:
        """Persist state after a phase completes.

        Appends the phase name to phases_completed and updates current_phase.
        Creates the agents/{adw_id}/ directory if it doesn't exist."""
        if phase not in self.state.phases_completed:
            self.state.phases_completed.append(phase)
        self.state.current_phase = phase

        self.state_dir.mkdir(parents=True, exist_ok=True)
        state_path = self.state_dir / self.STATE_FILENAME
        state_path.write_text(self.state.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, adw_id: str) -> ADWState:
        """Load existing state for a workflow run.

        Used by dependent phases (verify, test, review, etc.) that need
        to know the worktree path, ports, and what phases already ran."""
        state_path = AGENTS_DIR / adw_id / cls.STATE_FILENAME
        if not state_path.exists():
            raise FileNotFoundError(
                f"No state found for ADW {adw_id} at {state_path}"
            )

        data = state_path.read_text(encoding="utf-8")
        instance = cls(adw_id)
        instance.state = DeltaState.model_validate_json(data)
        return instance

    @classmethod
    def exists(cls, adw_id: str) -> bool:
        """Check if state exists for a given ADW ID."""
        return (AGENTS_DIR / adw_id / cls.STATE_FILENAME).exists()

    # ─── Artifact storage ────────────────────────────────────────────────

    def save_artifact(self, filename: str, data: dict | list | str) -> Path:
        """Save a phase artifact (verify result, review result, etc.)
        to agents/{adw_id}/{filename}.

        Returns the path to the saved file."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        artifact_path = self.state_dir / filename

        if isinstance(data, str):
            artifact_path.write_text(data, encoding="utf-8")
        else:
            artifact_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

        return artifact_path

    def load_artifact(self, filename: str) -> dict | list:
        """Load a previously saved artifact."""
        artifact_path = self.state_dir / filename
        if not artifact_path.exists():
            raise FileNotFoundError(
                f"Artifact {filename} not found for ADW {self.adw_id}"
            )
        return json.loads(artifact_path.read_text(encoding="utf-8"))

    def artifact_exists(self, filename: str) -> bool:
        """Check if an artifact file exists."""
        return (self.state_dir / filename).exists()

    def ensure_dir(self, subdir: str) -> Path:
        """Create a subdirectory under agents/{adw_id}/ and return its path.

        Used for screenshots/, logs/, etc."""
        dir_path = self.state_dir / subdir
        dir_path.mkdir(parents=True, exist_ok=True)
        return dir_path

    # ─── Status helpers ──────────────────────────────────────────────────

    def start_phase(self, phase: str) -> None:
        """Update current_phase when a new phase begins (for dashboard).

        Reloads from disk first to pick up phases_completed updates
        written by phase scripts (which load their own ADWState copy)."""
        state_path = self.state_dir / self.STATE_FILENAME
        if state_path.exists():
            self.state = DeltaState.model_validate_json(state_path.read_text(encoding="utf-8"))
        self.state.current_phase = phase
        self.state_dir.mkdir(parents=True, exist_ok=True)
        state_path.write_text(self.state.model_dump_json(indent=2), encoding="utf-8")

    def halt(self, phase: str) -> None:
        """Mark workflow as blocked at a specific phase."""
        self.state.status = ADWStatus.blocked
        self.save(f"{phase}_blocked")

    def is_blocked(self) -> bool:
        return self.state.status == ADWStatus.blocked

    # ─── Display ─────────────────────────────────────────────────────────

    def summary(self) -> str:
        """One-line status summary for logging."""
        phases = " → ".join(self.state.phases_completed) or "(none)"
        return (
            f"[{self.adw_id}] {self.state.delta_id} | "
            f"{self.state.status.value} | {phases}"
        )
