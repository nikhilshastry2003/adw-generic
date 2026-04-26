"""Shared utilities for ADW orchestration.

Small functions used across all phases and modules:
  - make_adw_id()  — unique 8-char workflow identifier
  - setup_logger() — file + console logger per workflow run
  - parse_json()   — extract JSON from Claude Code output (handles markdown fences)
  - check_env()    — validate required environment variables before starting"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel


T = TypeVar("T", bound=BaseModel)

AGENTS_DIR = Path("agents")


# ─── ADW ID ─────────────────────────────────────────────────────────────────


def make_adw_id() -> str:
    """Generate an 8-character unique workflow identifier.

    Used as the key for everything: state directory, worktree name,
    port allocation, log files. Short enough to type, unique enough
    to not collide across concurrent runs."""
    return uuid.uuid4().hex[:8]


# ─── Logger ──────────────────────────────────────────────────────────────────


def setup_logger(adw_id: str) -> logging.Logger:
    """Create a logger that writes to both console and file.

    Console: INFO level — human sees phase transitions and results.
    File: DEBUG level — full trace for post-mortem debugging.

    Log file: agents/{adw_id}/execution.log"""
    logger = logging.getLogger(f"adw.{adw_id}")
    logger.setLevel(logging.DEBUG)

    # Don't add handlers if they already exist (re-entrant safety)
    if logger.handlers:
        return logger

    # Console handler — concise, INFO only
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter(
        f"[{adw_id[:8]}] %(levelname)s  %(message)s"
    ))
    logger.addHandler(console)

    # File handler — verbose, DEBUG level
    log_dir = AGENTS_DIR / adw_id
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(
        log_dir / "execution.log", encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(
        "%(asctime)s  %(levelname)-8s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    logger.addHandler(file_handler)

    return logger


# ─── JSON Parsing ────────────────────────────────────────────────────────────


def parse_json(text: str, model: type[T] | None = None) -> T | dict | list:
    """Extract JSON from Claude Code output and optionally validate to a Pydantic model.

    Claude Code often wraps JSON in markdown fences:
        ```json
        {"key": "value"}
        ```

    This function strips the fences, finds the JSON, parses it,
    and optionally validates it against a Pydantic model.

    Args:
        text: Raw output from Claude Code (may contain markdown, prose, etc.)
        model: Optional Pydantic model class to validate against.

    Returns:
        Validated model instance if model is provided, otherwise raw dict/list.

    Raises:
        ValueError: If no valid JSON found in text.
        pydantic.ValidationError: If JSON doesn't match model schema."""

    # Try to extract JSON from markdown code fence first
    fence_pattern = r"```(?:json)?\s*\n([\s\S]*?)\n\s*```"
    matches = re.findall(fence_pattern, text)

    if matches:
        # Use the last JSON block (most likely the final output)
        raw = matches[-1].strip()
    else:
        # No fence — try to find raw JSON (object or array)
        raw = text.strip()

    # Find the JSON object or array boundary
    json_str = _extract_json_value(raw)
    if json_str is None:
        raise ValueError(
            f"No valid JSON found in output. First 200 chars: {text[:200]}"
        )

    parsed = json.loads(json_str)

    if model is not None:
        if isinstance(parsed, list):
            # For list types, caller should handle list[Model] manually
            return parsed
        return model.model_validate(parsed)

    return parsed


def _extract_json_value(text: str) -> str | None:
    """Find the first complete JSON object or array in text.

    Walks character by character counting braces/brackets to find
    the matching close. Handles nested structures correctly."""
    for i, char in enumerate(text):
        if char == "{":
            return _find_matching(text, i, "{", "}")
        if char == "[":
            return _find_matching(text, i, "[", "]")
    return None


def _find_matching(text: str, start: int, open_ch: str, close_ch: str) -> str:
    """Find the substring from start to matching close bracket/brace."""
    depth = 0
    in_string = False
    escape = False

    for i in range(start, len(text)):
        ch = text[i]

        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue

        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start : i + 1]

    # Unbalanced — return what we have (json.loads will catch it)
    return text[start:]


# ─── Environment ─────────────────────────────────────────────────────────────


def check_env(logger: logging.Logger) -> bool:
    """Validate that the claude CLI is available and authenticated.

    The ADW system calls `claude -p` as a subprocess — auth is handled
    by the CLI (subscription/OAuth), not by an API key env var."""
    import subprocess as _sp

    # Check claude CLI exists
    result = _sp.run(
        ["claude", "--version"],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode != 0:
        logger.error("claude CLI not found or not working")
        return False

    logger.info(f"claude CLI: {result.stdout.strip()}")

    if not os.environ.get("GITHUB_TOKEN"):
        logger.warning("Optional env var not set: GITHUB_TOKEN")

    return True
