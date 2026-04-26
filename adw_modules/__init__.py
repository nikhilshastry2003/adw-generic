"""ADW core modules — shared infrastructure for all phase scripts.

Phase scripts import from here:
    from adw_modules import ADWState, run_claude, make_adw_id, setup_logger
    from adw_modules.data_types import VerifyResult, AcceptanceResult
"""

from .agent import run_claude, AgentError, AgentTimeout, MaxRetriesExceeded
from .config import load_config, get_verify_commands, get_app_config, get_tasks_config
from .data_types import (
    ADWStatus,
    AcceptanceResult,
    AppStatus,
    ProjectLayer,
    CriterionResult,
    CriterionStatus,
    DeltaState,
    FailureSource,
    StepResult,
    TraceFixResult,
    UIFinding,
    UIFindingStatus,
    UIValidation,
    VerifyResult,
)
from .state import ADWState
from .utils import check_env, make_adw_id, parse_json, setup_logger
from .worktree_ops import (
    cleanup_worktree,
    create_worktree,
    get_ports_for_adw,
    validate_worktree,
)
from .git_ops import (
    get_changed_files,
    get_current_branch,
    get_diff,
    get_diff_stat,
    is_tree_clean,
    stage_and_commit,
    push_branch,
)
