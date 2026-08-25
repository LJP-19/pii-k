"""
services/updater.py
===================
Update-readiness stub.

The full updater is NOT yet implemented.  This module provides the exact
interface the updater will expose so that:

  1. launcher/app.py can call check_for_updates() today without error.
  2. When the real updater is added, only THIS file changes — no callers
     need to be touched.

Long-term design intent (VS Code / Electron-style):
  - On startup: check a release manifest URL for a newer version.
  - If found: download in the background, notify the user with a banner.
  - On user confirmation (or automatically): replace the bundle and relaunch.
  - The release manifest is a simple JSON file served from a static host
    (GitHub Releases, S3, etc.) — no update server required.

Manifest schema (future):
  {
      "version": "1.2.3",
      "channel": "stable",
      "platforms": {
          "darwin-arm64": {
              "url": "https://..../PIIRedactor-1.2.3-mac-arm64.dmg",
              "sha256": "abc123..."
          },
          "win32-x64": { ... },
          "linux-x86_64": { ... }
      }
  }

The VERSION constant in this file is the authoritative application version
for both the UI about-box and the updater comparison.  Bump it here — only
here — for each release.
"""

import logging

log = logging.getLogger("pii_redactor.updater")

# ── Application version ────────────────────────────────────────────────────
# Semantic version string.  Bump for every release.
VERSION = "1.0.0"

# ── Update manifest URL ────────────────────────────────────────────────────
# Set to a real URL when the updater is implemented.
# Leaving it empty disables update checks entirely (current behaviour).
UPDATE_MANIFEST_URL = ""


# ── Public interface ───────────────────────────────────────────────────────

def check_for_updates(silent: bool = True) -> None:
    """
    Check whether a newer version is available.

    Currently a no-op.  When implemented:
      - Fetch UPDATE_MANIFEST_URL in a background thread.
      - Compare remote version against VERSION.
      - If newer, emit a Qt signal to show a notification banner.
      - Never block the UI.

    Parameters
    ----------
    silent : bool
        When True (default), no UI is shown if already up-to-date.
        When False, show a dialog confirming the current version.
    """
    if not UPDATE_MANIFEST_URL:
        log.debug("Update manifest URL not configured — skipping update check.")
        return

    # Future: spawn a QThread to fetch and compare the manifest.
    log.debug("Update check: not yet implemented.")


def get_version() -> str:
    """Return the current application version string."""
    return VERSION
