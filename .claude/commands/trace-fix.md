---
description: "Diagnose failure, trace project layers, fix source (ADW)"
argument-hint: "<failure-json>"
allowed-tools: ["Bash", "Read", "Edit", "Write", "Glob", "Grep"]
---

# /adw:trace-fix — Diagnose and Fix Failure

Takes a structured failure from any ADW phase. Traces through the project's layer stack to find the root cause. Applies a minimal fix to source. Re-runs the failing command to confirm.

**Critical rule:** NEVER edit generated/output files. Always trace upstream to the source that produced them.

---

## Input

`$ARGUMENTS` = JSON failure object from any phase. Examples:

**From verify (build failure):**
```json
{ "step": "build", "passed": false, "command": "...", "error": "ImportError: ..." }
```

**From verify (check failure):**
```json
{ "step": "typecheck", "passed": false, "command": "just typecheck", "error": "TS2345: ..." }
```

**From app startup:**
```json
{ "step": "app_startup", "passed": false, "command": "uvicorn main:app", "error": "NameError: ..." }
```

**From UI validation:**
```json
{ "screen": "dashboard", "status": "missing", "note": "Button not rendered when condition false" }
```

**From acceptance check:**
```json
{ "criterion": "Null values return false", "status": "gap", "evidence": "no null check in evaluator.py" }
```

---

## Execution

### Step 0: Load Expertise

Read `adws/expertise/repo-expertise.yaml`:
- Check `known_failure_patterns` — if this failure matches a documented pattern, go directly to the known root cause layer
- Check `common_pitfalls` — scan error message against pitfall descriptions for quick matches
- Use `layer_stack` paths for accurate file navigation

If the file doesn't exist, proceed with standard diagnosis.

### Step 1: Classify the failure

Determine what kind of failure it is and which project layer to start with:

| Input | Failure source | Where to start |
|-------|---------------|----------------|
| `step: "build"` | Syntax/import error in source | Error message names the file directly |
| `step: "generation"` | Pipeline/codegen crashed | Trace pipeline → source that crashed |
| `step: "typecheck"` | Type error in output | Output file → source template that produced it |
| `step: "app_startup"` | Runtime error in output | Output file → source that generated it |
| `screen` + `status` | UI element missing/broken | Spec → source layer that should produce it |
| `criterion` + `status` | Feature not present | Spec → source layer that should implement it |

### Step 2: Trace to root cause

Use `layer_stack` from `adws/expertise/repo-expertise.yaml` to walk the project's layers top-down until you find where the chain breaks.

General principle: if the error is in generated/output files, never fix them there — trace back to the source that produced the wrong output.

See the project's `layer_stack` in the expertise file for the specific layers and paths for this codebase.

### Step 3: Context discovery

Check recent changes:
```bash
git diff origin/main --stat
```

Focus your fix on files changed in this task — don't fix unrelated code.

### Step 4: Apply minimal fix

1. Read the file that needs fixing
2. Find the exact function/class by name (not line number)
3. Make the smallest change that fixes the failure
4. Do NOT refactor, do NOT improve adjacent code, do NOT add features

### Step 5: Confirm fix

Re-run the exact command from the failure JSON. Check exit code.
- Passes → `resolved: true`
- Fails with new error → `resolved: false`, include new error

---

## Output Contract

```json
{
  "resolved": true,
  "failure_source": "build",
  "root_cause": "Missing field mapping in source resolver",
  "compiler_layer": "resolver",
  "fix_applied": "Added field mapping in src/resolvers/action.py:resolve_action()",
  "files_changed": ["src/resolvers/action.py"],
  "verification_passed": true
}
```

---

## Rules

1. **Never edit generated/output files.** Fix the source that produces them.
2. **Minimal fix only.** Fix the specific failure. No drive-by improvements.
3. **One failure at a time.** The orchestrator calls this once per failure.
4. **Always re-run the failing command.** Confirm the fix works.
5. **Always return JSON.** Even if you can't fix it — `resolved: false`.
6. **Name the layer accurately.** Use names from the expertise file's `layer_stack`.
