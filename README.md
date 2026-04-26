# ADW — Agent-Driven Workflow

## What this is

Software development has a lot of repetitive, mechanical work: implement a feature, run the build, fix the errors, start the app, check the UI, verify it meets the spec, open a PR. Developers do this loop manually, dozens of times a week. It's slow, it's tedious, and mistakes slip through.

ADW automates this entire loop using Claude Code CLI as the reasoning engine.

You write a plan describing what needs to be built. ADW takes it from there — it implements the code, runs your build and test commands, starts the app, validates the UI against specs, checks acceptance criteria, and opens a PR. At every step, if something breaks, ADW doesn't stop — it uses Claude to diagnose the failure, trace it to the root cause in your source code, patch it, and retry. This feedback loop runs automatically until the task is done or it genuinely cannot proceed.

Over time, ADW gets better at working with your codebase. After each completed task, it updates `expertise/repo-expertise.yaml` — a living knowledge file that captures your project's layer structure, common pitfalls, and known failure patterns. The next run reads this file and makes fewer mistakes.

**What it does:**
- Implements code from a plan file using Claude Code
- Runs your build, generate, and typecheck commands automatically
- Starts your app and health-checks it
- Takes screenshots and validates UI against wireframes
- Checks that acceptance criteria in your spec are met
- Self-heals: diagnoses failures, patches source, retries — up to N times
- Opens a pull request when everything passes
- Learns from each run to improve the next one

**What it requires:** Claude Code CLI (installed and authenticated) + Python 3.11+ + git + gh CLI.

**What it doesn't require:** any changes to your existing codebase. Drop it in, fill in `.adw.yml` with your build commands, and it works.

---

## How it works

```
you write tasks/TASK-001/plan.md
              ↓
python adw_delta.py TASK-001
              ↓
Phase 1 — implement      Claude reads plan.md, writes the code
Phase 2 — verify         runs your build/test commands (pure Python)
Phase 3 — run app        starts your app (pure Python)
Phase 4 — ui validate    takes screenshots, Claude checks them
Phase 5 — acceptance     Claude checks spec criteria are met
Phase 6 — walkthrough    Claude generates walkthrough doc
Phase 7 — self-improve   updates expertise file for next run
Phase 8 — handoff        opens a PR
```

At every phase: if something fails → `trace-fix` (Claude diagnoses + patches source) → retry. Up to N times before halting and asking you.

**Two feedback loops:**
- **Inner** — fixes failures within a single run
- **Outer** — `expertise/repo-expertise.yaml` learns from each run, fewer mistakes next time

---

## Requirements

- Python 3.11+
- `pydantic` and `pyyaml` — `pip install pydantic pyyaml`
- Claude Code CLI — installed and authenticated (`claude --version`)
- `git` with worktree support
- `gh` CLI — for PR creation

---

## Setup for your repo

### 1. Drop this folder into your repo

```
your-repo/
├── adw_delta.py
├── adw_*.py
├── adw_modules/
├── expertise/
├── .claude/commands/
└── .adw.yml          ← fill this in
```

### 2. Fill in `.adw.yml`

```yaml
name: your-project

verify:
  build: "cd compiler && uv build"   # optional pre-build
  generate: "just generate"          # optional codegen
  check: "just typecheck"            # required: lint/type check

app:
  backend_cmd: "uvicorn main:app --port {port}"
  backend_cwd: "src/backend"
  backend_health: "/health"
  frontend_cmd: "npx vite --port {port}"
  frontend_cwd: "src/frontend"

tasks:
  folder: tasks        # where your task specs live
  plan_file: plan.md
  spec_file: spec.md
```

### 3. Fill in `expertise/repo-expertise.yaml`

Describe your project's layer stack. This is what `trace-fix` reads to diagnose failures. The more accurate this is, the fewer retries needed.

### 4. Create a task

```
tasks/
└── TASK-001-add-login/
    ├── plan.md    ← implementation blueprint (steps + files to change)
    └── spec.md    ← acceptance criteria (what "done" looks like)
```

### 5. Run

```bash
python adw_delta.py TASK-001
```

---

## Other modes

```bash
# Verify current branch before pushing (skip implement)
python adw_delta.py --branch --spec tasks/TASK-001/spec.md

# Resume a halted workflow
python adw_delta.py --resume <adw-id>

# Heavy mode (opus everywhere)
python adw_delta.py TASK-001 --model-set heavy
```

---

## Slash commands

The `.claude/commands/` folder contains the prompts ADW uses. These are generic and work on any project. You can customize them if your project has specific patterns.

| Command | When used |
|---------|-----------|
| `implement.md` | Writing code from plan.md |
| `verify.md` | Structured build/check output |
| `trace-fix.md` | Diagnosing and fixing failures |
| `implement-verify.md` | Independent falsification after implement |
| `run-app.md` | App startup validation |
| `ui-validate.md` | Screenshot comparison |
| `acceptance-check.md` | Spec criteria verification |
| `walkthrough.md` | Walkthrough doc generation |

---

## If you're NOT using Claude

ADW is built around Claude Code CLI — every phase that requires reasoning calls `claude -p`. Without it, the system won't run.

**Options:**

### Option A: Replace with another LLM CLI
Any CLI that accepts `claude -p "prompt"` style invocation works. In `adw_modules/agent.py`, change the subprocess call:
```python
# current
["claude", "-p", prompt, "--model", model, "--output-format", "text"]

# replace with your CLI, e.g. a wrapper around GPT-4 or a local model
["your-llm-cli", "--prompt", prompt]
```

### Option B: Use a local model via ollama
```python
["ollama", "run", "llama3", prompt]
```
Note: local models will struggle with the code-editing phases (implement, trace-fix) unless they're strong coding models.

### Option C: Remove the AI phases, keep the pipeline
If you only want the verify → run → test → PR pipeline without AI:
- Remove Phase 1 (implement) — developer writes code manually
- Remove trace-fix calls — developer fixes failures manually
- Keep Phases 2, 3, 4, 5, 8 as automated checks
- Run with `--branch` mode only

This turns ADW into an automated CI-style pre-push checker without any AI.

---

## Workflow state

Each run creates `agents/{adw-id}/` containing:
- `adw_state.json` — current phase and all state
- `execution.log` — full debug log
- `verify_result.json`, `app_status.json` etc. — phase artifacts

If a run halts, resume it:
```bash
python adw_delta.py --resume <adw-id shown in halt message>
```
