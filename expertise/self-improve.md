---
description: "Update compiler expertise with learnings from latest delta run"
argument-hint: "<input-json>"
allowed-tools: ["Read", "Glob", "Grep", "Bash", "Edit", "Write"]
---

# /adw:self-improve — Compiler Expertise Self-Improvement

You maintain the compiler expert system's accuracy by validating expertise against the actual codebase and incorporating learnings from the latest delta run. The expertise file is the compiler's **mental model** — keep it accurate, concise, and actionable.

---

## Variables

EXPERTISE_FILE: `adws/expertise/repo-expertise.yaml`
MAX_LINES: 500

## Input

`$ARGUMENTS` = JSON (optional):
- `delta_id`: Delta that just completed
- `trace_fix_history`: Array of trace-fix result objects (from `agents/{adw_id}/trace_fix_*.json`)
- `verification_findings`: Output from `/adw:implement-verify` (if run)
- `check_git_diff`: "true" to check recent changes (default: "false")

If no arguments provided, run in standalone validation mode (skip steps 2-3, do steps 1 and 4-7).

---

## Workflow

### 1. Read Current Expertise

Read EXPERTISE_FILE. Understand what's documented — layers, pitfalls, failure patterns, verification focus.

### 2. Ingest Delta Learnings (if input provided)

From `trace_fix_history`:
- Extract each `root_cause`, `compiler_layer`, `failure_source`
- Look for NEW failure patterns not already in `known_failure_patterns`
- Look for NEW pitfalls not already in `common_pitfalls`

From `verification_findings`:
- Extract any `learnings[]` the verifier discovered
- Check if findings reveal gaps in the expertise

### 3. Identify New Knowledge

For each learning candidate, check:
- Is it already documented in expertise? → skip
- Is it a one-off or a pattern? → only add if likely to recur
- Is it specific enough to be actionable? → vague insights don't help

New pitfalls get the next available PIT-NNN ID.
New failure patterns get delta ID and layer attribution.

### 4. Validate Against Codebase

Read the key files documented in expertise:
- Check `layer_stack` paths still exist and descriptions are accurate
- Check `build_commands` still work (just verify they exist, don't run them)
- Grep for key functions/patterns mentioned in pitfalls

If something changed:
- Update the path, description, or detail
- Remove stale entries

### 5. Update Expertise File

Apply all changes:
- Add new pitfalls to `common_pitfalls`
- Add new failure patterns to `known_failure_patterns`
- Update stale paths or descriptions
- Remove obsolete entries
- Update `self_improve.total_improvements` += 1
- Update `self_improve.last_improved_at` to today
- Update `self_improve.last_delta` to delta_id

### 6. Enforce Line Limit

Run via Bash: `wc -l adws/expertise/repo-expertise.yaml`

If > MAX_LINES (500):
- Trim least critical entries (old failure patterns, info-level pitfalls)
- Repeat until ≤ 500 lines

### 7. Validate YAML

Run via Bash: `python -c "import yaml; yaml.safe_load(open('adws/expertise/repo-expertise.yaml'))"`

Fix any syntax errors if raised.

---

## Output

Return a JSON object summarizing what changed:

```json
{
  "status": "improved",
  "delta_id": "RD-009",
  "discrepancies_found": 2,
  "pitfalls_added": 1,
  "failure_patterns_added": 1,
  "entries_updated": 0,
  "entries_removed": 0,
  "line_count": 142,
  "total_improvements": 1,
  "summary": "Added PIT-022 (null guard in condition evaluator). Added RD-009 failure pattern (missing resolver field mapping)."
}
```

If nothing to update:

```json
{
  "status": "current",
  "delta_id": "RD-009",
  "discrepancies_found": 0,
  "line_count": 130,
  "total_improvements": 0,
  "summary": "Expertise is current. No updates needed."
}
```

---

## Rules

1. **Expertise = mental model, not documentation.** Keep it actionable, not verbose.
2. **Only add patterns likely to recur.** One-off issues don't belong.
3. **Validate before updating.** Don't add stale info.
4. **Enforce the line limit.** 500 lines max, no exceptions.
5. **Preserve YAML structure.** Don't break the schema.
6. **Increment the counter.** Always update `self_improve` metadata.
