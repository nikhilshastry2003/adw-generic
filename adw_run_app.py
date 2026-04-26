"""Phase 3: Run App — start backend + frontend, health-check.

Pure Python implementation — no Claude Code invocation needed.
Starts uvicorn (backend) and vite (frontend) as subprocesses,
polls health endpoints, and returns structured AppStatus.

Usage (called by orchestrator, not directly):
    from adw_run_app import run_app, stop_app
    status = run_app(adw_id)
"""

from __future__ import annotations

import logging
import platform
import subprocess
import time
import urllib.request
import urllib.error
from pathlib import Path

from adw_modules import ADWState
from adw_modules.data_types import AppStatus

logger = logging.getLogger(__name__)

IS_WINDOWS = platform.system() == "Windows"

HEALTH_POLL_INTERVAL = 2   # seconds between health checks
HEALTH_TIMEOUT = 30        # total seconds to wait for healthy


def _kill_pid(pid: int) -> None:
    """Kill a process by PID. Platform-aware (Windows uses taskkill)."""
    try:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/F", "/PID", str(pid)],
                capture_output=True, timeout=10,
            )
        else:
            import signal
            import os
            os.kill(pid, signal.SIGTERM)
        logger.debug(f"Killed PID {pid}")
    except ProcessLookupError:
        logger.debug(f"PID {pid} already dead")
    except OSError as e:
        logger.warning(f"Failed to kill PID {pid}: {e}")


def _poll_health(url: str, timeout: int = HEALTH_TIMEOUT) -> bool:
    """Poll a URL until it returns HTTP 200 or timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = urllib.request.urlopen(url, timeout=3)
            if resp.status == 200:
                return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(HEALTH_POLL_INTERVAL)
    return False


def _capture_startup_error(proc: subprocess.Popen) -> str:
    """Read stderr from a failed/starting process without blocking.

    If process already exited, reads all stderr. If still running,
    returns a generic message (don't block or kill the process)."""
    if proc.stderr is None:
        return "no stderr captured"
    try:
        if proc.poll() is not None:
            # Process exited — safe to read all stderr
            error = proc.stderr.read()
            error = (error or "").strip()
            if len(error) > 2000:
                error = error[:2000] + "\n... (truncated)"
            return error or "process exited with no stderr"
        else:
            # Process still running — don't block on readline()
            return "process running but health check failed"
    except Exception as e:
        return f"could not read stderr: {e}"


def run_app(adw_id: str) -> AppStatus:
    """Execute run-app phase — pure Python, no Claude.

    Reads app startup commands from .adw.yml (app.backend_cmd / app.frontend_cmd).
    If commands are empty, marks the respective service as healthy (skipped).

    1. Start backend as subprocess (if configured)
    2. Start frontend as subprocess (if configured)
    3. Poll health endpoints
    4. Return AppStatus with PIDs for cleanup"""

    from adw_modules.config import get_app_config
    state = ADWState.load(adw_id)
    s = state.state
    worktree = Path(s.worktree_path)
    acfg = get_app_config(str(worktree))

    backend_url = f"http://127.0.0.1:{s.backend_port}"
    frontend_url = f"http://localhost:{s.frontend_port}"

    logger.info(f"Run-app: starting on ports {s.backend_port}/{s.frontend_port}")

    startup_errors: list[str] = []
    backend_pid: int | None = None
    frontend_pid: int | None = None
    backend_healthy = False
    frontend_healthy = False

    # ─── Start backend ────────────────────────────────────────────────
    raw_backend_cmd = acfg.get("backend_cmd", "").strip()
    if raw_backend_cmd:
        backend_cmd = raw_backend_cmd.replace("{port}", str(s.backend_port))
        backend_cwd_rel = acfg.get("backend_cwd", "").strip()
        backend_cwd = str(worktree / backend_cwd_rel) if backend_cwd_rel else str(worktree)
        logger.debug(f"Run-app backend cmd: {backend_cmd} (cwd: {backend_cwd})")
        try:
            backend_proc = subprocess.Popen(
                backend_cmd, shell=True, cwd=backend_cwd,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            backend_pid = backend_proc.pid
            logger.debug(f"Run-app: backend started (PID {backend_pid})")
        except Exception as e:
            startup_errors.append(f"Backend failed to start: {e}")
            backend_proc = None
    else:
        logger.info("Run-app: no backend_cmd configured — skipping backend")
        backend_proc = None
        backend_healthy = True  # nothing to start = nothing to fail

    # ─── Start frontend ───────────────────────────────────────────────
    raw_frontend_cmd = acfg.get("frontend_cmd", "").strip()
    if raw_frontend_cmd:
        frontend_cmd = raw_frontend_cmd.replace("{port}", str(s.frontend_port))
        frontend_cwd_rel = acfg.get("frontend_cwd", "").strip()
        frontend_cwd = str(worktree / frontend_cwd_rel) if frontend_cwd_rel else str(worktree)
        logger.debug(f"Run-app frontend cmd: {frontend_cmd} (cwd: {frontend_cwd})")
        try:
            frontend_proc = subprocess.Popen(
                frontend_cmd, shell=True, cwd=frontend_cwd,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            frontend_pid = frontend_proc.pid
            logger.debug(f"Run-app: frontend started (PID {frontend_pid})")
        except Exception as e:
            startup_errors.append(f"Frontend failed to start: {e}")
            frontend_proc = None
    else:
        logger.info("Run-app: no frontend_cmd configured — skipping frontend")
        frontend_proc = None
        frontend_healthy = True  # nothing to start = nothing to fail

    # ─── Health checks ────────────────────────────────────────────────
    health_path = acfg.get("backend_health", "/health").strip()
    if backend_proc is not None:
        if backend_proc.poll() is None:
            health_url = f"{backend_url}{health_path}"
            logger.debug(f"Run-app: polling {health_url}")
            backend_healthy = _poll_health(health_url)
            if not backend_healthy:
                err = _capture_startup_error(backend_proc)
                startup_errors.append(f"Backend unhealthy after {HEALTH_TIMEOUT}s: {err}")
        else:
            err = _capture_startup_error(backend_proc)
            startup_errors.append(f"Backend exited immediately: {err}")

    # Frontend: poll root
    if frontend_proc is not None:
        if frontend_proc.poll() is None:
            logger.debug(f"Run-app: polling {frontend_url}")
            frontend_healthy = _poll_health(frontend_url)
            if not frontend_healthy:
                err = _capture_startup_error(frontend_proc)
                startup_errors.append(f"Frontend unhealthy after {HEALTH_TIMEOUT}s: {err}")
        else:
            err = _capture_startup_error(frontend_proc)
            startup_errors.append(f"Frontend exited immediately: {err}")

    # ─── Build result ─────────────────────────────────────────────────
    result = AppStatus(
        backend_url=backend_url,
        frontend_url=frontend_url,
        backend_healthy=backend_healthy,
        frontend_healthy=frontend_healthy,
        backend_pid=backend_pid,
        frontend_pid=frontend_pid,
        startup_errors=startup_errors,
    )

    # Save artifact
    state.save_artifact("app_status.json", result.model_dump())

    # Update state
    if backend_healthy and frontend_healthy:
        state.save("run_app")
        logger.info(
            f"Run-app: HEALTHY — backend {backend_url}, "
            f"frontend {frontend_url}"
        )
    else:
        state.save("run_app_failed")
        for err in startup_errors:
            logger.warning(f"Run-app: {err[:200]}")

    return result


def stop_app(adw_id: str) -> None:
    """Kill the backend and frontend processes started by run_app.

    Called by the orchestrator after UI validation and acceptance
    phases complete, or when the workflow halts. Uses PIDs stored
    in the app_status.json artifact."""

    state = ADWState.load(adw_id)

    if not state.artifact_exists("app_status.json"):
        logger.debug("Stop-app: no app_status.json — nothing to kill")
        return

    status_data = state.load_artifact("app_status.json")

    for key in ("backend_pid", "frontend_pid"):
        pid = status_data.get(key)
        if pid is None:
            continue
        _kill_pid(pid)
        logger.info(f"Stop-app: killed {key}={pid}")
