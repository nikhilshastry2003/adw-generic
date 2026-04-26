"""Claude Code CLI execution with retry and model selection.

This is the only module that talks to Claude Code. Every phase script
calls run_claude() with a slash command, and gets back the text output.
The caller then uses parse_json() from utils to extract structured data.

Model selection: each slash command maps to a model per model_set.
"base" uses sonnet (fast, cheap) for most tasks.
"heavy" uses opus (slower, smarter) for debugging and review.
Command → model mapping is loaded from .adw.yml, not hardcoded here."""

from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)


# ─── Model mapping ──────────────────────────────────────────────────────────

def _load_command_map() -> dict[str, dict[str, str]]:
    """Load command → model map from .adw.yml. Falls back to defaults if missing."""
    try:
        from .config import get_command_model_map
        return get_command_model_map()
    except Exception:
        return {
            "/adw:implement":        {"base": "sonnet", "heavy": "opus"},
            "/adw:implement-verify": {"base": "opus",   "heavy": "opus"},
            "/adw:verify":           {"base": "sonnet", "heavy": "sonnet"},
            "/adw:trace-fix":        {"base": "opus",   "heavy": "opus"},
            "/adw:run-app":          {"base": "sonnet", "heavy": "sonnet"},
            "/adw:ui-validate":      {"base": "sonnet", "heavy": "opus"},
            "/adw:acceptance-check": {"base": "sonnet", "heavy": "opus"},
            "/adw:walkthrough":      {"base": "sonnet", "heavy": "opus"},
        }


COMMAND_MODEL_MAP: dict[str, dict[str, str]] = _load_command_map()


# ─── Errors ──────────────────────────────────────────────────────────────────


class AgentError(Exception):
    """Claude Code returned a non-zero exit code with a non-transient error."""

    def __init__(self, command: str, stderr: str, returncode: int):
        self.command = command
        self.stderr = stderr
        self.returncode = returncode
        super().__init__(
            f"Claude Code failed on '{command}' (exit {returncode}): "
            f"{stderr[:500]}"
        )


class AgentTimeout(Exception):
    """Claude Code subprocess exceeded the timeout."""

    def __init__(self, command: str, timeout: int):
        self.command = command
        self.timeout = timeout
        super().__init__(
            f"Claude Code timed out on '{command}' after {timeout}s"
        )


class MaxRetriesExceeded(Exception):
    """All retry attempts exhausted."""

    def __init__(self, command: str, attempts: int, last_error: str):
        self.command = command
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(
            f"Claude Code failed on '{command}' after {attempts} attempts. "
            f"Last error: {last_error[:300]}"
        )


# ─── Response ────────────────────────────────────────────────────────────────


@dataclass
class AgentResponse:
    """Raw response from Claude Code CLI."""
    text: str
    returncode: int
    command: str
    model: str
    attempt: int


# ─── Transient error detection ───────────────────────────────────────────────

TRANSIENT_PATTERNS = [
    "overloaded",
    "rate limit",
    "429",
    "500",
    "502",
    "503",
    "504",
    "ECONNRESET",
    "ETIMEDOUT",
    "socket hang up",
    "network error",
]


def _is_transient(stderr: str) -> bool:
    """Check if an error is transient (worth retrying)."""
    lower = stderr.lower()
    return any(pattern in lower for pattern in TRANSIENT_PATTERNS)


# ─── Core execution ─────────────────────────────────────────────────────────


def run_claude(
    command: str,
    args: str = "",
    working_dir: str = ".",
    model_set: str = "base",
    max_retries: int = 3,
    timeout: int = 600,
) -> AgentResponse:
    """Execute a Claude Code slash command with retry on transient failures.

    Args:
        command: Slash command name (e.g., "/adw:verify")
        args: Arguments to pass after the command
        working_dir: Directory to run Claude Code in (usually the worktree)
        model_set: "base" (sonnet-default) or "heavy" (opus where it matters)
        max_retries: Max attempts for transient failures
        timeout: Subprocess timeout in seconds

    Returns:
        AgentResponse with the text output from Claude Code.

    Raises:
        AgentError: Non-transient failure from Claude Code.
        AgentTimeout: Subprocess exceeded timeout.
        MaxRetriesExceeded: All retry attempts failed on transient errors.
        KeyError: Unknown slash command (not in COMMAND_MODEL_MAP)."""

    # Resolve model for this command
    if command not in COMMAND_MODEL_MAP:
        raise KeyError(
            f"Unknown command '{command}'. "
            f"Known: {list(COMMAND_MODEL_MAP.keys())}"
        )
    model = COMMAND_MODEL_MAP[command][model_set]

    # Build the prompt string
    prompt = f"{command} {args}".strip()

    last_error = ""

    for attempt in range(1, max_retries + 1):
        logger.debug(
            f"Attempt {attempt}/{max_retries}: "
            f"claude -p \"{prompt}\" --model {model} "
            f"(cwd: {working_dir})"
        )

        try:
            # Clear CLAUDECODE env var so nested sessions are allowed
            env = {**os.environ}
            env.pop("CLAUDECODE", None)

            result = subprocess.run(
                [
                    "claude",
                    "-p", prompt,
                    "--model", model,
                    "--output-format", "text",
                ],
                cwd=working_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                encoding="utf-8",
                errors="replace",
            )
        except subprocess.TimeoutExpired:
            logger.warning(
                f"Attempt {attempt}: timed out after {timeout}s"
            )
            if attempt == max_retries:
                raise AgentTimeout(command, timeout)
            # Timeout is transient — retry with backoff
            time.sleep(2 ** attempt)
            continue

        # Success
        if result.returncode == 0:
            logger.debug(
                f"Success on attempt {attempt}. "
                f"Output length: {len(result.stdout or '')} chars"
            )
            return AgentResponse(
                text=result.stdout or "",
                returncode=result.returncode,
                command=command,
                model=model,
                attempt=attempt,
            )

        # Failure — check if transient
        stderr = result.stderr or result.stdout or ""
        last_error = stderr

        if _is_transient(stderr):
            wait = 2 ** attempt
            logger.warning(
                f"Attempt {attempt}: transient error, retrying in {wait}s. "
                f"Error: {stderr[:200]}"
            )
            time.sleep(wait)
            continue

        # Non-transient failure — don't retry
        logger.error(
            f"Non-transient failure on attempt {attempt}: {stderr[:500]}"
        )
        raise AgentError(command, stderr, result.returncode)

    # All retries exhausted on transient errors
    raise MaxRetriesExceeded(command, max_retries, last_error)
