"""ADW configuration loader.

Reads .adw.yml from the current working directory (the repo root).
All phase scripts and agent.py use this to stay project-agnostic."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

CONFIG_FILE = ".adw.yml"

_DEFAULTS = {
    "name": "project",
    "description": "",
    "commands": {
        "implement":        {"base": "sonnet", "heavy": "opus"},
        "implement-verify": {"base": "opus",   "heavy": "opus"},
        "verify":           {"base": "sonnet", "heavy": "sonnet"},
        "trace-fix":        {"base": "opus",   "heavy": "opus"},
        "run-app":          {"base": "sonnet", "heavy": "sonnet"},
        "ui-validate":      {"base": "sonnet", "heavy": "opus"},
        "acceptance-check": {"base": "sonnet", "heavy": "opus"},
        "walkthrough":      {"base": "sonnet", "heavy": "opus"},
    },
    "tasks": {
        "folder":    "tasks",
        "plan_file": "plan.md",
        "spec_file": "spec.md",
    },
    "verify": {
        "build":    "",
        "generate": "",
        "check":    "just typecheck",
    },
    "app": {
        "backend_cmd":    "",
        "backend_cwd":    "",
        "backend_health": "/health",
        "frontend_cmd":   "",
        "frontend_cwd":   "",
    },
}


@lru_cache(maxsize=1)
def load_config(repo_root: str = ".") -> dict:
    """Load and cache .adw.yml from repo_root. Falls back to defaults if missing."""
    path = Path(repo_root) / CONFIG_FILE
    if not path.exists():
        logger.warning(f"{CONFIG_FILE} not found at {path} — using defaults")
        return _deep_merge(_DEFAULTS, {})

    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    config = _deep_merge(_DEFAULTS, raw)
    logger.debug(f"Loaded ADW config from {path}: project={config['name']}")
    return config


def get_command_model_map(repo_root: str = ".") -> dict[str, dict[str, str]]:
    """Build the COMMAND_MODEL_MAP expected by agent.py from .adw.yml."""
    cfg = load_config(repo_root)
    result = {}
    for name, models in cfg["commands"].items():
        cmd = f"/adw:{name}"
        result[cmd] = {
            "base":  models.get("base", "sonnet"),
            "heavy": models.get("heavy", "opus"),
        }
    return result


def get_verify_commands(repo_root: str = ".") -> dict[str, str]:
    return load_config(repo_root)["verify"]


def get_app_config(repo_root: str = ".") -> dict[str, str]:
    return load_config(repo_root)["app"]


def get_tasks_config(repo_root: str = ".") -> dict[str, str]:
    return load_config(repo_root)["tasks"]


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge override into base (override wins)."""
    result = dict(base)
    for key, val in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(val, dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = val
    return result
