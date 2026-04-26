---
description: "Execute implementation from plan"
argument-hint: "<task-id>"
allowed-tools: ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "Task"]
---

# /adw:implement — Execute Plan

Execute the plan file for the given task ID step-by-step. Pre-flight checks, baseline capture, tiered verification after every step, halt-on-divergence protocol.

---

## Phase 0: Load Expertise

Read `adws/expertise/repo-expertise.yaml`. This is the project's accumulated mental model — layer paths, common pitfalls, known failure patterns.

- Before writing code in any layer, check `common_pitfalls` for relevant warnings
- Use `layer_stack` paths to navigate the codebase accurately
- Check `known_failure_patterns` for similar tasks — avoid repeating documented mistakes

If the file doesn't exist, proceed without it.

---

## Phase 1: Load Plan

1. `$ARGUMENTS` = task ID. Find matching folder under the tasks directory (configured in `.adw.yml` as `tasks.folder`).
2. Read `delta.json` if present — extract branch name, verify current branch matches.
3. Read the plan file (configured as `tasks.plan_file` in `.adw.yml`). Parse:
   - File changes (paths + operations)
   - Implementation sequence (steps)
   - Verification section (commands, smoke tests)
4. Display plan summary:
   ```
   Task:   {id}: {name}
   Steps:  {count}
   Files:  {count} ({create}/{modify})
   Branch: {branch}
   ```

---

## Phase 2: Execute (Step Loop)

### Step -1: Baseline Capture (once, before any source changes)

Read `.adw.yml` to find the verify commands (`verify.build`, `verify.generate`, `verify.check`). Run them and capture pre-existing errors as `baselineErrors`. Don't halt on failures — just record them.

---

For EACH step in the plan's Implementation Sequence:

### Step A: Pre-Flight Check

Before touching any file, verify the plan's assumptions:
1. Every path in this step exists (for modify operations)
2. Code structure matches plan description — find by function/class name, not line numbers (they drift)
3. Types/functions the plan imports exist at expected locations

If divergence detected → execute Halt Protocol (see below).

### Step B: Context Loading

Load only files relevant to the current step. For large files, grep for the relevant function/class first, then read the surrounding section.

Never re-read high-level docs. The plan already encodes their context.

### Step C: Execute Changes

Make the changes described in the plan.

- Never edit generated/output files — trace upstream to the source that produces them
- When plan says "line N" but code shifted: find by pattern (function name, variable name, decorator)
- Maintain existing code style of the file being edited
- Use Task tool for parallel execution only if 3+ independent changes with no type dependencies

### Step D: Verification (Tiered)

After all changes in this step, run the verify commands from `.adw.yml`:

**Tier 1** (always): `verify.build` command if configured  
**Tier 2** (if source files that affect output were touched): `verify.generate` + `verify.check`

**Failure protocol:** Compare against Step -1 baseline. Pre-existing errors → note, don't halt. New errors → fix before proceeding.

**NEVER proceed to next step with broken verification.**

### Step E: Step Report

```
Step {N}: {step name}
  Files modified: {list}
  Build: passed
  Check: passed (or N/A)
  {notes about adaptations}
```

---

## Phase 3: Final Verification

After all steps complete — full verification stack regardless of what steps touched. Run all configured commands from `.adw.yml` verify section.

---

## Phase 4: Summary

```
=== Implementation Complete ===

Task:     {id}: {name}
Steps:    {completed}/{total}
Build:    passed
Check:    passed

Files changed:
  modified:  {path}
  added:     {path}

Adaptations: {count, or "none"}
```

---

## Halt Protocol

When pre-flight or execution detects divergence:

```
PLAN DIVERGENCE

Step:  {N} — {step description}

Expected (from plan):
  {what plan says should be there}

Actual (in code):
  {what the code actually shows}

Analysis:
  {why they differ}

Options:
  1. Adapt — {proposed adaptation that achieves same intent}
  2. Skip — proceed, mark as TODO
  3. Abort — stop, discuss plan revision
```

Wait for user response. Do not proceed without a choice.

**Auto-adaptable (don't halt, just note):** line numbers shifted, import path changed, whitespace differences.
