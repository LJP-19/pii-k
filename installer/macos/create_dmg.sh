#!/usr/bin/env bash
# installer/macos/create_dmg.sh
# ==============================
# Creates a drag-to-install macOS DMG from the PyInstaller .app bundle.
#
# Prerequisites:
#   brew install create-dmg
#   (or: npm install -g create-dmg)
#
# Usage (run from project root after pyinstaller build):
#   bash installer/macos/create_dmg.sh
#
# Output:
#   dist/PII_Redactor_1.0.0.dmg

set -euo pipefail

APP_NAME="PII Redactor"
APP_VERSION="1.0.0"
APP_BUNDLE="build/dist/${APP_NAME}.app"
DMG_OUTPUT="build/dist/PII_Redactor_${APP_VERSION}.dmg"
VOLUME_NAME="${APP_NAME} ${APP_VERSION}"
BACKGROUND="installer/macos/dmg_background.png"  # optional, 540x380 px

# ── Verify the .app exists ────────────────────────────────────────────────
if [ ! -d "$APP_BUNDLE" ]; then
    echo "ERROR: ${APP_BUNDLE} not found."
    echo "       Run:  pyinstaller build/pii_redactor.spec  first."
    exit 1
fi

# ── Code sign (optional — comment out if no Developer ID certificate) ─────
CODESIGN_ID="${CODESIGN_ID:-}"
if [ -n "$CODESIGN_ID" ]; then
    echo "→ Code-signing ${APP_NAME}.app …"
    codesign --deep --force --verify \
        --options runtime \
        --entitlements "installer/macos/entitlements.plist" \
        --sign "$CODESIGN_ID" \
        "$APP_BUNDLE"
    echo "  ✓ Signed."
else
    echo "→ Skipping code signing (CODESIGN_ID not set)."
    echo "  To sign: export CODESIGN_ID='Developer ID Application: Name (TEAM)'"
fi

# ── Create DMG ────────────────────────────────────────────────────────────
echo "→ Creating DMG …"

CREATE_DMG_ARGS=(
    --volname        "$VOLUME_NAME"
    --volicon        "resources/icons/app.icns"
    --window-pos     200 150
    --window-size    540 380
    --icon-size      128
    --icon           "${APP_NAME}.app" 140 180
    --hide-extension "${APP_NAME}.app"
    --app-drop-link  400 180
)

# Add background if it exists
if [ -f "$BACKGROUND" ]; then
    CREATE_DMG_ARGS+=(--background "$BACKGROUND")
fi

create-dmg "${CREATE_DMG_ARGS[@]}" "$DMG_OUTPUT" "$APP_BUNDLE"

echo ""
echo "✅  DMG created: ${DMG_OUTPUT}"

# ── Notarise (optional — requires Apple Developer account) ────────────────
if [ -n "${NOTARIZE_APPLE_ID:-}" ]; then
    echo "→ Notarising …"
    xcrun notarytool submit "$DMG_OUTPUT" \
        --apple-id     "$NOTARIZE_APPLE_ID" \
        --team-id      "$NOTARIZE_TEAM_ID" \
        --password     "@keychain:AC_PASSWORD" \
        --wait

    xcrun stapler staple "$DMG_OUTPUT"
    echo "  ✓ Notarised and stapled."
else
    echo "→ Skipping notarisation (NOTARIZE_APPLE_ID not set)."
    echo "  Users on macOS 15+ will need to right-click → Open on first launch."
fi
