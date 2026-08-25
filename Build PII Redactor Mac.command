#!/usr/bin/env bash
# ============================================================
#  Build PII Redactor Mac.command
#  ================================
#  Double-click this file to build the macOS DMG installer.
#  A Terminal window opens, runs the build, then closes.
#
#  Everything is installed automatically -- no setup needed.
#  The finished DMG appears in the pii_redactor/build/dist/ folder.
# ============================================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"
LOG="${PROJECT_ROOT}/build_mac.log"

# Show progress in terminal title
echo -ne "\033]0;PII Redactor Build\007"
clear

echo "=========================================="
echo "  PII Redactor -- macOS Build"
echo "=========================================="
echo ""

# Run the main build script
if [[ ! -f "${PROJECT_ROOT}/build/mac_build.sh" ]]; then
    echo "ERROR: build/mac_build.sh not found."
    echo "Make sure this file is inside the pii_redactor project folder."
    echo ""
    echo "Press any key to close..."
    read -r -n 1
    exit 1
fi

bash "${PROJECT_ROOT}/build/mac_build.sh"
BUILD_EXIT=$?

echo ""
if [[ $BUILD_EXIT -eq 0 ]]; then
    DMG="${PROJECT_ROOT}/build/dist/PII_Redactor_1.0.0.dmg"

    # Open the dist folder in Finder
    if [[ -f "$DMG" ]]; then
        open -R "$DMG"
        osascript -e "display notification \"DMG is ready in build/dist/\" with title \"PII Redactor Build Complete\"" 2>/dev/null || true
    fi

    echo "Build succeeded!"
    echo "The DMG is in: build/dist/"
else
    echo "Build FAILED. See build_mac.log for details."
    osascript -e "display dialog \"Build failed.\n\nSee build_mac.log in the project folder for details.\" with title \"PII Redactor Build\" buttons {\"OK\"} with icon stop" 2>/dev/null || true
fi

echo ""
echo "Press any key to close this window..."
read -r -n 1
