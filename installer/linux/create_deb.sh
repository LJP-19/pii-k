#!/usr/bin/env bash
# installer/linux/create_deb.sh
# ===============================
# Creates a Debian .deb package from the PyInstaller one-folder output.
#
# The .deb installs the application to /opt/pii-redactor/ and creates:
#   - A .desktop launcher so it appears in the applications menu
#   - A /usr/local/bin/pii-redactor symlink for terminal use
#   - A system-wide icon at /usr/share/pixmaps/
#
# This is the correct format for ChromeOS (Crostini) and any Debian/Ubuntu
# system.  Users double-click the .deb in the file manager or run:
#   sudo dpkg -i PII_Redactor_1.0.0_amd64.deb
#
# No Terminal usage is required on ChromeOS after Linux is enabled.
# Files Manager shows .deb files with an "Install with Linux" option.
#
# Prerequisites:
#   dpkg-deb (part of dpkg, standard on any Debian/Ubuntu build machine)
#
# Usage (run from project root after pyinstaller build):
#   bash installer/linux/create_deb.sh
#
# Output:
#   build/dist/PII_Redactor_1.0.0_amd64.deb

set -euo pipefail

APP_NAME="PII_Redactor"
APP_DISPLAY_NAME="PII Redactor"
APP_VERSION="1.0.0"
APP_ARCH="amd64"
MAINTAINER="PII Redactor <support@piiredactor.local>"
DESCRIPTION="Local pseudonymization tool for PDF documents.
 Detects and replaces personally identifiable information in PDF files
 using NLP and OCR. All processing is 100% local — no data is ever
 transmitted outside the user's machine."

PYINSTALLER_DIST="build/dist/${APP_NAME}"
DEB_ROOT="build/${APP_NAME}_deb"
INSTALL_DIR="${DEB_ROOT}/opt/pii-redactor"
OUTPUT="build/dist/${APP_NAME}_${APP_VERSION}_${APP_ARCH}.deb"

# ── Verify PyInstaller output exists ──────────────────────────────────────
if [ ! -d "$PYINSTALLER_DIST" ]; then
    echo "ERROR: ${PYINSTALLER_DIST} not found."
    echo "       Run:  pyinstaller build/pii_redactor.spec  first."
    exit 1
fi

# ── Clean and create DEB staging directory ────────────────────────────────
echo "→ Building DEB staging tree …"
rm -rf "$DEB_ROOT"
mkdir -p "${INSTALL_DIR}"
mkdir -p "${DEB_ROOT}/DEBIAN"
mkdir -p "${DEB_ROOT}/usr/local/bin"
mkdir -p "${DEB_ROOT}/usr/share/applications"
mkdir -p "${DEB_ROOT}/usr/share/pixmaps"

# ── Copy PyInstaller bundle ────────────────────────────────────────────────
cp -r "${PYINSTALLER_DIST}/." "${INSTALL_DIR}/"
chmod +x "${INSTALL_DIR}/pii_redactor"

# ── Symlink for terminal access ────────────────────────────────────────────
ln -sf "/opt/pii-redactor/pii_redactor" \
       "${DEB_ROOT}/usr/local/bin/pii-redactor"

# ── Icon ───────────────────────────────────────────────────────────────────
if [ -f "resources/icons/app.png" ]; then
    cp "resources/icons/app.png" \
       "${DEB_ROOT}/usr/share/pixmaps/pii-redactor.png"
fi

# ── .desktop file (appears in GNOME/KDE/Crostini app launcher) ─────────────
cat > "${DEB_ROOT}/usr/share/applications/pii-redactor.desktop" << DESKTOP
[Desktop Entry]
Name=${APP_DISPLAY_NAME}
Comment=Local pseudonymization tool for PDF documents
Exec=/opt/pii-redactor/pii_redactor
Icon=pii-redactor
Type=Application
Categories=Office;Utility;
StartupNotify=true
NoDisplay=false
DESKTOP

# ── DEBIAN/control ─────────────────────────────────────────────────────────
# Installed-Size is the approximate uncompressed size in KB
INSTALLED_KB=$(du -sk "${INSTALL_DIR}" | awk '{print $1}')

cat > "${DEB_ROOT}/DEBIAN/control" << CONTROL
Package: pii-redactor
Version: ${APP_VERSION}
Architecture: ${APP_ARCH}
Maintainer: ${MAINTAINER}
Installed-Size: ${INSTALLED_KB}
Depends: libgl1, libglib2.0-0, libxcb1, libxcb-xinerama0, libxcb-cursor0, libxkbcommon-x11-0
Section: office
Priority: optional
Homepage: https://github.com/your-org/pii-redactor
Description: ${DESCRIPTION}
CONTROL

# ── DEBIAN/postinst ────────────────────────────────────────────────────────
cat > "${DEB_ROOT}/DEBIAN/postinst" << 'POSTINST'
#!/bin/sh
set -e
# Update the desktop database so the launcher appears immediately
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications || true
fi
# Ensure the binary is executable
chmod +x /opt/pii-redactor/pii_redactor || true
exit 0
POSTINST
chmod 0755 "${DEB_ROOT}/DEBIAN/postinst"

# ── DEBIAN/prerm ───────────────────────────────────────────────────────────
cat > "${DEB_ROOT}/DEBIAN/prerm" << 'PRERM'
#!/bin/sh
set -e
exit 0
PRERM
chmod 0755 "${DEB_ROOT}/DEBIAN/prerm"

# ── Fix permissions ────────────────────────────────────────────────────────
find "${DEB_ROOT}" -type d -exec chmod 0755 {} \;
find "${DEB_ROOT}" -type f ! -path "${DEB_ROOT}/DEBIAN/*" \
    -exec chmod 0644 {} \;
chmod 0755 "${INSTALL_DIR}/pii_redactor"

# ── Build the .deb ─────────────────────────────────────────────────────────
echo "→ Building .deb …"
dpkg-deb --build --root-owner-group "$DEB_ROOT" "$OUTPUT"

echo ""
echo "✅  DEB created: ${OUTPUT}"
echo ""
echo "Installation:"
echo "  Debian/Ubuntu:  sudo dpkg -i ${OUTPUT##*/}"
echo "  ChromeOS:       Open file manager, right-click → Install with Linux"
echo ""
echo "Uninstallation:   sudo dpkg -r pii-redactor"

# ── Cleanup staging ────────────────────────────────────────────────────────
rm -rf "$DEB_ROOT"
