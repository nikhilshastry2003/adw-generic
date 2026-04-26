---
description: "Start generated app, health-check backend + frontend (ADW)"
argument-hint: "<app-status-json>"
allowed-tools: ["Bash", "Read", "Glob", "Grep"]
---

# /adw:run-app — Start App and Health Check

Starts the generated FastAPI backend and Vite frontend on specified ports. Polls health endpoints until both are up or timeout expires. Returns structured `AppStatus` JSON.

**Critical rule:** This command only starts and checks. It does NOT fix anything. If startup fails, it reports the error — the orchestrator decides whether to enter trace-fix.

---

## Input

`$ARGUMENTS` = JSON with ports and app info.

```json
{
  "app_dir": "clients/{project}/apps/senior-mixer",
  "backend_port": 4003,
  "frontend_port": 3003,
  "timeout_seconds": 30
}
```

---

## Execution

### Step 1: Kill any existing processes on the ports

```bash
# Check if ports are already in use
lsof -i :4003 2>/dev/null || true
lsof -i :3003 2>/dev/null || true
```

If ports are occupied, note it in output but do NOT kill — let the orchestrator handle conflicts.

### Step 2: Start the backend

```bash
cd shared/mock_bff && uv run --project ../../compiler uvicorn main:app --port 4003 --no-access-log &
```

- Run in background
- Capture PID for later cleanup
- Use `--no-access-log` to reduce noise

### Step 3: Start the frontend

```bash
cd {app_dir} && npx cross-env VITE_DEVICE_TARGET=mobile npx vite --port 3003 &
```

- Run in background
- Capture PID for later cleanup

### Step 4: Health check — backend

Poll `http://localhost:{backend_port}/api/health` every 2 seconds, up to `timeout_seconds`.

```bash
for i in $(seq 1 15); do
  curl -sf http://localhost:4003/api/health && break
  sleep 2
done
```

- Success: response contains `{"status": "healthy"}`
- Failure: timeout expired, or response is error

If backend doesn't come up, capture the uvicorn stderr output as the error.

### Step 5: Health check — frontend

Poll `http://localhost:{frontend_port}/` every 2 seconds, up to `timeout_seconds`.

```bash
for i in $(seq 1 15); do
  curl -sf http://localhost:3003/ && break
  sleep 2
done
```

- Success: HTTP 200 response (Vite dev server serves index.html)
- Failure: timeout expired

If frontend doesn't come up, capture the vite stderr output as the error.

### Step 6: Return PIDs for orchestrator cleanup

Include the backend and frontend PIDs in the output so the orchestrator can stop them after UI validation / acceptance phases complete.

---

## Output Contract

Return JSON in exactly this format:

```json
{
  "backend_url": "http://localhost:4003",
  "frontend_url": "http://localhost:3003",
  "backend_healthy": true,
  "frontend_healthy": true,
  "backend_pid": 12345,
  "frontend_pid": 12346,
  "startup_errors": []
}
```

### Failure example

```json
{
  "backend_url": "http://localhost:4003",
  "frontend_url": "http://localhost:3003",
  "backend_healthy": false,
  "frontend_healthy": true,
  "backend_pid": null,
  "frontend_pid": 12346,
  "startup_errors": [
    "Backend failed: ModuleNotFoundError: No module named 'bread_factory.stores' in main.py line 12"
  ]
}
```

---

## Rules

1. **Always return JSON.** Even if both fail to start. The orchestrator needs structured data to decide next steps.
2. **No fixes.** If the backend crashes on import, report the error. Don't edit files. That's `/adw:trace-fix`.
3. **Capture real errors.** Don't just say "backend failed" — include the Python traceback or error message from stderr. Trace-fix needs the details to diagnose.
4. **Include PIDs.** The orchestrator needs to kill these processes after downstream phases complete. Without PIDs, orphan processes block ports.
5. **Respect the ports.** Use exactly the ports from the input JSON. The orchestrator allocated them via `get_ports_for_adw()` to avoid collisions between concurrent workflows.
6. **Timeout, don't hang.** If a service doesn't respond within `timeout_seconds`, stop polling and report failure. Don't wait forever.
