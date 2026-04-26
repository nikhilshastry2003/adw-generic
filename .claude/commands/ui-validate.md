---
description: "Screenshot screens, check UI structure against manifest (ADW)"
argument-hint: "<ui-validate-json>"
allowed-tools: ["Bash", "Read", "Glob", "Grep"]
---

# /adw:ui-validate — UI Structural Validation

Navigates to each screen defined in the manifest, takes a screenshot of EVERY screen, and checks that the expected UI elements are present. Returns structured `UIValidation` JSON.

**Critical rule:** This command only observes and reports. It does NOT fix anything. If a screen is missing or broken, the orchestrator feeds the finding to `/adw:trace-fix`.

---

## Input

`$ARGUMENTS` = JSON with app URLs, position info, and output directory.

```json
{
  "frontend_url": "http://localhost:3003",
  "backend_url": "http://localhost:4003",
  "task_id": "TASK-001",
  "client": "{project}",
  "spec_path": "{delta_folder}/spec.md",
  "screenshot_dir": "agents/abc12345/screenshots"
}
```

---

## Execution

### Step 1: Read the manifest

Read `manifest_path` and extract the screen list:

```json
{
  "screens": [
    { "screenId": "dashboard", "route": "/", "label": "Dashboard", "sections": [...] },
    { "screenId": "actions", "route": "/actions", "label": "Actions", "sections": [...] }
  ]
}
```

Each screen has a `screenId`, a `route` (the URL path), a `label`, and `sections[]` describing expected content areas.

**Count the total screens.** You MUST screenshot and check every single one. No exceptions.

### Step 2: Verify the app is reachable

Before navigating screens, confirm the frontend responds:

```bash
curl -sf {frontend_url}/ >/dev/null 2>&1
```

If the app isn't reachable, return immediately with all screens marked `broken` and note `"App not reachable at {frontend_url}"`.

### Step 3: Ensure Playwright is installed

Before taking screenshots, check if Playwright is available. If not, install it automatically.

```bash
# Check if playwright CLI exists
npx playwright --version 2>/dev/null
```

If the command fails (not installed):

```bash
# Install Playwright and its browser binaries
npm install -D playwright
npx playwright install chromium
```

This is a one-time setup cost. Subsequent runs reuse the installed browser. If installation fails (network issue, permissions), log the error and continue with structural checks only — don't abort the entire validation.

### Step 4: Use pre-captured screenshots

Screenshots are captured BEFORE this command runs, by the orchestrator using Playwright Python. The input JSON includes `pre_captured_screenshots` with the list of paths.

Check that the screenshots exist in `screenshot_dir`:

```bash
ls -la {screenshot_dir}/
```

Use these pre-captured screenshots as the `screenshots` array in your output. If `pre_captured_screenshots` is empty or missing, fall back to capturing them yourself:

For EACH screen in the manifest (do not skip any):

1. **Build the URL**: `{frontend_url}{route}` (e.g., `http://localhost:3003/actions`)
2. **Take the screenshot**:
   ```bash
   npx playwright screenshot --viewport-size="390,844" "{frontend_url}{route}" "{screenshot_dir}/{screenId}.png"
   ```
3. **Record the screenshot path** in the screenshots array

**Do NOT skip screens. Every screen MUST have a screenshot.**

### Step 5: Structural check per screen

For each screen, check whether the generated `.tsx` file exists:

```
clients/{client}/apps/{app_name}/src/routes/screens/{screenId}.tsx
```

Derive app directory from config (app.frontend_cwd in .adw.yml):
- `pos-shift-supervisors-001` -> `shift-supervisors`

For each screen:
- **File exists** -> read it and check:
  - Does it import/reference the sections from the manifest? (section IDs, widget IDs)
  - Does it export a component?
  - Does it have data-fetching hooks for any entity-backed sections?
  - Are ALL sections from the manifest represented in the component? Compare manifest `sections[]` against actual JSX structure.
- **File missing** -> mark as `missing`
- **File exists but empty or has obvious issues** (no export, syntax error markers) -> mark as `broken`

### Step 6: Check screen routes are registered

Read the app's router file to confirm each manifest screen has a route entry:

```
clients/{client}/apps/{app_name}/src/routes/index.tsx
```

or

```
clients/{client}/apps/{app_name}/src/App.tsx
```

If a manifest screen's route is not registered -> mark as `missing` with note `"Route not registered in router"`.

### Step 7: Build findings

For each screen, assign a status:

| Condition | Status |
|-----------|--------|
| File exists, route registered, ALL manifest sections present | `match` |
| File exists, route registered, some manifest sections missing or placeholder | `minor_diff` |
| File or route missing entirely | `missing` |
| File exists but crashes / empty / no export | `broken` |

**Important:** `minor_diff` is actionable. The orchestrator WILL feed `minor_diff` findings to trace-fix for resolution. Be precise about what's missing in the `note` field — trace-fix needs this detail to fix the issue.

---

## Output Contract

Return JSON in exactly this format:

```json
{
  "screens_checked": 6,
  "screenshots": [
    "agents/abc12345/screenshots/dashboard.png",
    "agents/abc12345/screenshots/actions.png",
    "agents/abc12345/screenshots/reports.png",
    "agents/abc12345/screenshots/production-plan.png",
    "agents/abc12345/screenshots/check-water-temp-form.png",
    "agents/abc12345/screenshots/batch-detail.png"
  ],
  "findings": [
    {
      "screen": "dashboard",
      "status": "match",
      "note": "All 3 sections present, route registered"
    },
    {
      "screen": "reports",
      "status": "minor_diff",
      "note": "Screen shows placeholder 'under development' — manifest defines no sections but screen should show empty state, not placeholder text"
    }
  ],
  "all_screens_pass": false
}
```

**Validation checklist before returning:**
- `screens_checked` == number of screens in manifest
- `screenshots` array length == `screens_checked` (one screenshot per screen)
- `findings` array length == `screens_checked` (one finding per screen)
- `all_screens_pass` is `true` ONLY if every finding has status `match`

---

## Rules

1. **Always return JSON.** Even if the app is down, even if Playwright isn't installed. The orchestrator needs structured data.
2. **No fixes.** Report what's wrong. Don't edit `.tsx` files, don't edit the router, don't touch the manifest. That's `/adw:trace-fix`.
3. **Auto-install Playwright.** If Playwright is not installed, install it (`npm install -D playwright && npx playwright install chromium`). Only fall back to structural-check-only if the installation itself fails (network, permissions).
4. **Manifest is truth.** The manifest defines what screens SHOULD exist. Compare generated output against manifest, not the other way around.
6. **Screenshots go to the agent directory.** Use `screenshot_dir` from input — the orchestrator created this path under `agents/{adw_id}/screenshots/`.
7. **EVERY screen gets a screenshot.** Do NOT skip screens. Do NOT stop after a few. The screenshot count MUST equal the manifest screen count. This is non-negotiable.
8. **`minor_diff` is actionable.** Be specific in the `note` about what's missing or wrong — the trace-fix agent uses this detail to locate and fix the issue.
