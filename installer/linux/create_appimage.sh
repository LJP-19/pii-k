#!/usr/bin/env bash
# installer/linux/create_appimage.sh
# ====================================
# Wraps the PyInstaller one-folder output in an AppImage so Linux users
# get a single portable file with no installation required.
#
# Prerequisites:
#   wget https://github.com/AppImage/appimagetool/releases/latest/download/appimagetool-x86_64.AppImage
#   chmod +x appimagetool-x86_64.AppImage
#   # Tesseract must be installed on the build machine (already bundled by spec)
#
# Usage (run from project root):
#   bash installer/linux/create_appimage.sh
#
# Output:
#   dist/PII_Redactor-1.0.0-x86_64.AppImage

set -euo pipefail

APP_NAME="PII_Redactor"
APP_VERSION="1.0.0"
PYINSTALLER_DIST="build/dist/${APP_NAME}"
APPDIR="build/${APP_NAME}.AppDir"
OUTPUT="build/dist/${APP_NAME}-${APP_VERSION}-x86_64.AppImage"

APPIMAGETOOL="${APPIMAGETOOL:-appimagetool-x86_64.AppImage}"

# ── Verify PyInstaller output exists ──────────────────────────────────────
if [ ! -d "$PYINSTALLER_DIST" ]; then
    echo "ERROR: ${PYINSTALLER_DIST} not found."
    echo "       Run:  pyinstaller build/pii_redactor.spec  first."
    exit 1
fi

# ── Build AppDir structure ────────────────────────────────────────────────
echo "→ Building AppDir …"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
mkdir -p "$APPDIR/usr/share/icons/hicolor/256x256/apps"
mkdir -p "$APPDIR/usr/share/applications"

# Copy PyInstaller bundle into AppDir
cp -r "${PYINSTALLER_DIST}/." "${APPDIR}/usr/bin/"

# AppRun — the executable AppImage launchers call
cat > "${APPDIR}/AppRun" << 'APPRUN'
#!/bin/bash
HERE="$(dirname "$(readlink -f "$0")")"
export LD_LIBRARY_PATH="${HERE}/usr/bin:${LD_LIBRARY_PATH:-}"
export TESSDATA_PREFIX="${HERE}/usr/bin"
export TESSERACT_CMD="${HERE}/usr/bin/tesseract"
exec "${HERE}/usr/bin/pii_redactor" "$@"
APPRUN
chmod +x "${APPDIR}/AppRun"

# Desktop file
cat > "${APPDIR}/usr/share/applications/pii_redactor.desktop" << DESKTOP
[Desktop Entry]
Name=PII Redactor
Comment=Local pseudonymization tool for PDF documents
Exec=pii_redactor
Icon=pii_redactor
Type=Application
Categories=Office;Utility;
DESKTOP

# Copy icon
if [ -f "resources/icons/app.png" ]; then
    cp "resources/icons/app.png" \
       "${APPDIR}/usr/share/icons/hicolor/256x256/apps/pii_redactor.png"
    cp "resources/icons/app.png" "${APPDIR}/pii_redactor.png"
fi

cp "${APPDIR}/usr/share/applications/pii_redactor.desktop" "${APPDIR}/"

# ── Pack with appimagetool ────────────────────────────────────────────────
echo "→ Packing AppImage …"
ARCH=x86_64 "$APPIMAGETOOL" "$APPDIR" "$OUTPUT"

echo ""
echo "✅  AppImage created: ${OUTPUT}"
echo "    Users run it with:  chmod +x ${OUTPUT##*/} && ./${OUTPUT##*/}"
