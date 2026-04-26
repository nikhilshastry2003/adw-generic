---
description: "Verify acceptance criteria from delta spec against generated code (ADW)"
argument-hint: "<acceptance-check-json>"
allowed-tools: ["Bash", "Read", "Glob", "Grep"]
---

# /adw:acceptance-check — Acceptance Criteria Verification

Reads the delta's `2-spec.md` to extract acceptance criteria. For each criterion, searches compiler source and generated code for evidence. Returns structured `AcceptanceResult` JSON.

**Critical rule:** This command only analyzes and reports. It does NOT fix anything. Gaps are fed to `/adw:trace-fix` by the orchestrator.

---

## Input

`$ARGUMENTS` = JSON with delta info and paths.

```json
{
  "delta_id": "RD-003",
  "delta_folder": "tasks/ (configured in .adw.yml)RD-003-condition-threshold",
  "spec_file": "tasks/ (configured in .adw.yml)RD-003-condition-threshold/2-spec.md",
  "task_id": "TASK-001",
  "client": "{project}"
}
```

---

## Execution

### Step 0: Load Expertise

Read `adws/expertise/repo-expertise.yaml`. Before evaluating criteria:
- Check `known_failure_patterns` — if a previous delta had acceptance gaps in specific layers, pay extra attention to those layers for this delta too.
- Check `common_pitfalls` — certain pitfalls (e.g., missing resolver field mappings, wrong import paths) commonly cause acceptance gaps. Knowing these helps you write better evidence.
- Use `layer_stack` paths for accurate file navigation when gathering evidence.

If the file doesn't exist, proceed without it.

### Step 1: Extract acceptance criteria

Read `spec_file` and find the `## Acceptance Criteria` section. Parse the numbered list into individual criteria.

Example from `2-spec.md`:
```
## Acceptance Criteria

1. Action with `guard: { pattern: "GreaterThan", ... }` is blocked when entity field value does not satisfy the condition
2. Null/undefined field values cause all three threshold conditions to evaluate as `false`
3. Gate 1 validates manifest fragments containing `GreaterThan`, `LessThan`, `InRange` without errors
```

Each numbered item becomes one criterion to verify.

### Step 2: For each criterion, gather evidence

For each criterion, search the codebase for evidence that the requirement is satisfied. Search in this order:

**Layer 1 — Compiler source** (most authoritative):
```
compiler/src/foundry_compiler/schemas/      — Does the schema accept the pattern?
compiler/src/foundry_compiler/ir/           — Does the IR carry the data?
compiler/src/foundry_compiler/resolvers/    — Does the resolver map it correctly?
compiler/src/foundry_compiler/templates/    — Does the template generate the code?
compiler/src/foundry_compiler/pipeline/     — Does the pipeline wire it through?
```

**Layer 2 — Generated output** (confirms compiler produced correct code):
```
clients/{client}/apps/*/src/               — Generated React screens
clients/{client}/shared/mock_bff/          — Generated stores, routes, handlers
```

**Layer 3 — Runtime** (confirms execution path exists):
```
shared/mock_bff/core/                      — Runtime evaluators, effects, dispatchers
```

**Layer 4 — Manifest / semantics** (confirms input is correct):
```
clients/{client}/studio/positions/*/manifest.json
clients/{client}/semantics.json
```

### Step 3: Classify each criterion

For each criterion, assign a status based on the evidence found:

| Status | Meaning | When to use |
|--------|---------|-------------|
| `met` | Code proves the criterion is satisfied | Found matching implementation in compiler source AND generated output confirms it |
| `gap` | Code does not handle this case | Searched all layers, no implementation found — or implementation is incomplete |
| `unverifiable` | Cannot determine from static code analysis | Requires runtime testing (e.g., "user sees action disabled") — note what would need to be tested |
| `blocker` | Code contradicts the requirement | Found implementation that does the OPPOSITE of what the criterion requires |

### Step 4: Evidence documentation

For each criterion, write a concise `evidence` string explaining what you found:

**Good evidence (met):**
```
"evaluator.py:45 — GreaterThan handler returns False when value is None. Template condition_evaluator.py.j2 generates this null check."
```

**Good evidence (gap):**
```
"evaluator.py has GreaterThan and LessThan handlers but no InRange handler. Template generates GreaterThan/LessThan but not InRange."
```

**Good evidence (unverifiable):**
```
"Action blocking requires runtime test — generated route has guard check but cannot verify UI disables button without running app."
```

**Good evidence (blocker):**
```
"evaluator.py:45 — GreaterThan returns True when value is None, contradicting criterion 6 which requires False for null values."
```

### Step 5: Compute summary

- `criteria_total` = total number of criteria extracted
- `criteria_met` = count with status `met`
- `criteria_gap` = count with status `gap`
- `criteria_unverifiable` = count with status `unverifiable`
- `criteria_blocker` = count with status `blocker`
- `all_criteria_met` = true only if every criterion is `met` (unverifiable counts as NOT met)

---

## Output Contract

Return JSON in exactly this format:

```json
{
  "delta_id": "RD-003",
  "criteria_total": 9,
  "criteria_met": 7,
  "criteria_gap": 1,
  "criteria_unverifiable": 1,
  "criteria_blocker": 0,
  "results": [
    {
      "criterion": "Action with guard GreaterThan is blocked when entity field value does not satisfy the condition",
      "status": "met",
      "evidence": "resolve_action_contract() in resolvers/contract.py passes guard to template. action_route.py.j2 generates guard evaluation before executing action. evaluator.py handles GreaterThan."
    },
    {
      "criterion": "Null/undefined field values cause all three threshold conditions to evaluate as false",
      "status": "gap",
      "evidence": "evaluator.py has no null check — GreaterThan/LessThan/InRange handlers will raise TypeError on None input."
    },
    {
      "criterion": "All three patterns compose with And/Or/Not once condition-logical ships",
      "status": "unverifiable",
      "evidence": "condition-logical not yet shipped. Evaluator uses pattern dispatch — should compose if pattern names are consistent. Requires integration test after condition-logical lands."
    }
  ],
  "all_criteria_met": false
}
```

---

## Rules

1. **Always return JSON.** Even if you can't find the spec file. The orchestrator needs structured data to decide next steps.
2. **No fixes.** If a criterion has a gap, report it. Don't edit code. That's `/adw:trace-fix`.
3. **Quote file paths and line references.** Evidence must be traceable — name the file and function/line where you found (or didn't find) the implementation.
4. **Be honest about gaps.** Don't mark a criterion as `met` if you only found partial implementation. Partial = `gap` with evidence explaining what's missing.
5. **Distinguish gap from unverifiable.** A `gap` means the code is definitely missing something. `unverifiable` means the code MIGHT be correct but you can't prove it without runtime testing. Don't use `unverifiable` as a catch-all for things you didn't look hard enough for.
6. **Read the full criterion.** Don't pattern-match on keywords. "Action is blocked when condition is false" and "action is available when condition is true" are testing different code paths — check both.
7. **Spec is truth.** The acceptance criteria in `2-spec.md` define what SHOULD be true. Compare generated code against these criteria, not the other way around.
