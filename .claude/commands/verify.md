---
description: "Structured build + check verification (ADW)"
argument-hint: "<task-id>"
allowed-tools: ["Bash", "Read", "Glob", "Grep"]
---

# /adw:verify — Structured Verification

Run the full verification stack and return **structured JSON output**. Called by the ADW orchestrator — output must be machine-parseable.

---

## Input

`$ARGUMENTS` = task ID

---

## Execution

Read `.adw.yml` to find the verify commands. Run each step in order. If a step fails, still run the remaining ones — the orchestrator needs the full picture.

### Step 1: Build (if `verify.build` is set)

Run `verify.build` command from `.adw.yml`.
- Exit code 0 → `passed: true`
- Non-zero → `passed: false`, capture stderr as `error`
- If not configured → skip, mark as `passed: true`

### Step 2: Generate (if `verify.generate` is set)

Run `verify.generate` command from `.adw.yml`.
- Exit code 0 → `passed: true`
- Non-zero → `passed: false`, capture error
- **Skip if Step 1 failed** — mark as `passed: false, error: "skipped: build failed"`
- If not configured → skip, mark as `passed: true`

### Step 3: Check (`verify.check`)

Run `verify.check` command from `.adw.yml`.
- Exit code 0 → `passed: true`
- Non-zero → check against baseline (see below)

---

## Baseline Comparison

If `agents/{adw_id}/baseline.json` exists, compare check errors against it.

- Pre-existing errors → add to `baseline_errors[]`, do NOT count as failures
- New errors only → count as `new_failures`

If no baseline, treat all errors as new.

---

## Output Contract

Return JSON in exactly this format:

```json
{
  "delta_id": "TASK-001",
  "timestamp": "2026-04-26T10:00:00Z",
  "results": [
    { "step": "build",      "passed": true,  "command": "...", "error": null },
    { "step": "generation", "passed": true,  "command": "...", "error": null },
    { "step": "typecheck",  "passed": true,  "command": "...", "error": null }
  ],
  "baseline_errors": [],
  "new_failures": 0,
  "all_passed": true
}
```

---

## Rules

1. Always return JSON — even on complete failure
2. Run all steps — don't stop at first failure (except: skip generate if build failed)
3. Capture full errors — file path, line number, error message
4. Baseline awareness — only new errors block the pipeline
5. No fixes — observe and report only. Fixes are `/adw:trace-fix`'s job
6. No prose outside the JSON block
