"""Deterministic Playwright screenshot capture for all manifest screens.

Reads the manifest, launches a headless browser, navigates to each screen,
and saves a screenshot. Returns a list of captured screenshot paths.

This replaces the unreliable approach of asking Claude to run individual
npx playwright screenshot commands — a script guarantees ALL screens
get captured.

Usage (called by adw_ui_validate, not directly):
    from adw_screenshot import capture_all_screens
    paths = capture_all_screens(manifest_path, frontend_url, screenshot_dir)
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)


def _derive_app_name(position_id: str) -> str:
    """Use delta_id directly as the app identifier."""
    name = position_id
    if name.startswith("pos-"):
        name = name[4:]
    name = re.sub(r"-\d{3}$", "", name)
    return name


def capture_all_screens(
    manifest_path: str,
    frontend_url: str,
    screenshot_dir: str,
    viewport_width: int = 390,
    viewport_height: int = 844,
    wait_ms: int = 2000,
) -> list[str]:
    """Screenshot every screen defined in the manifest.

    Args:
        manifest_path: Path to the position manifest.json
        frontend_url: Base URL of the running frontend (e.g. http://localhost:3003)
        screenshot_dir: Directory to save screenshots into
        viewport_width: Browser viewport width (mobile default)
        viewport_height: Browser viewport height (mobile default)
        wait_ms: Milliseconds to wait after navigation for rendering

    Returns:
        List of screenshot file paths that were successfully captured.
    """
    from playwright.sync_api import sync_playwright

    # Read manifest
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    screens = manifest.get("screens", [])

    if not screens:
        logger.warning("No screens found in manifest")
        return []

    logger.info(f"Screenshots: capturing {len(screens)} screens from manifest")

    # Ensure output directory exists
    out_dir = Path(screenshot_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    captured = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": viewport_width, "height": viewport_height},
        )
        page = context.new_page()

        for screen in screens:
            screen_id = screen.get("screenId", "unknown")
            route = screen.get("route", "/")

            url = f"{frontend_url}{route}"
            screenshot_path = str(out_dir / f"{screen_id}.png")

            try:
                logger.info(f"Screenshots: navigating to {screen_id} ({url})")
                page.goto(url, wait_until="networkidle", timeout=15000)

                # Extra wait for client-side rendering / data loading
                page.wait_for_timeout(wait_ms)

                page.screenshot(path=screenshot_path, full_page=True)
                captured.append(screenshot_path)
                logger.info(f"Screenshots: captured {screen_id}.png")

            except Exception as e:
                logger.warning(
                    f"Screenshots: failed to capture {screen_id} — {e}"
                )
                # Still try remaining screens
                continue

        context.close()
        browser.close()

    logger.info(f"Screenshots: {len(captured)}/{len(screens)} captured")
    return captured
