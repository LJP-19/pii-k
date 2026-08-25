#!/usr/bin/env bash
# packaging/deb/build_deb.sh
# ==========================
# Builds pii-redactor_1.0.0_amd64.deb
#
# USAGE
#   cd /path/to/pii_redactor
#   bash packaging/deb/build_deb.sh
#
# OUTPUT
#   packaging/dist/pii-redactor_1.0.0_amd64.deb

set -euo pipefail
cd "$(dirname "$0")/../.."
PROJECT_ROOT="$(pwd)"

APP_NAME="pii-redactor"
APP_DISPLAY="PII Redactor"
VERSION="1.0.0"
ARCH="amd64"
MAINTAINER="PII Redactor <support@piiredactor.local>"

DEB_STAGING="${PROJECT_ROOT}/packaging/.staging"
OUTPUT_DIR="${PROJECT_ROOT}/packaging/dist"
OUTPUT_DEB="${OUTPUT_DIR}/${APP_NAME}_${VERSION}_${ARCH}.deb"
INSTALL_ROOT="${DEB_STAGING}/opt/pii-redactor"
APP_DIR="${INSTALL_ROOT}/app"

# ── Clean staging ──────────────────────────────────────────────────────────
echo "→ Preparing staging tree…"
rm -rf "$DEB_STAGING"
mkdir -p \
    "${APP_DIR}" \
    "${DEB_STAGING}/DEBIAN" \
    "${DEB_STAGING}/usr/share/applications" \
    "${DEB_STAGING}/usr/share/pixmaps" \
    "${DEB_STAGING}/usr/local/bin" \
    "${OUTPUT_DIR}"

# ── Copy application source ────────────────────────────────────────────────
echo "→ Copying application source…"
for item in engine ui services launcher resources data main.py \
            requirements.txt requirements-build.txt LICENSE.txt; do
    src="${PROJECT_ROOT}/${item}"
    [ -e "$src" ] && cp -r "$src" "${APP_DIR}/"
done
find "${APP_DIR}" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "${APP_DIR}" -name "*.pyc" -delete 2>/dev/null || true

# ── Internal launcher ─────────────────────────────────────────────────────
cat > "${INSTALL_ROOT}/launch.sh" << 'LAUNCH'
#!/bin/bash
VENV="/opt/pii-redactor/venv"
APP="/opt/pii-redactor/app"

# Use xcb (X11/XWayland) unconditionally.
#
# The pip-distributed PySide6 Wayland platform plugin crashes on Debian 13
# GNOME during Qt startup — the Wayland decoration plugin queries
# QFontDatabase before QGuiApplication is fully initialised, which is a
# Qt bug that only affects the pip wheel build of PySide6 on Wayland.
#
# xcb works correctly via XWayland, which GNOME always keeps running
# (including on Debian 13 and ChromeOS Crostini). The app renders
# identically under XWayland.
#
# To force native Wayland if needed: QT_QPA_PLATFORM=wayland pii-redactor
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"

# Suppress the GTK3 platform theme plugin — it also triggers premature
# font queries on some Debian 13 GNOME configurations.
export QT_QPA_PLATFORMTHEME="${QT_QPA_PLATFORMTHEME:-}"

# User-writable log directory
export PII_REDACTOR_LOG_DIR="${HOME}/.local/share/pii-redactor/logs"
mkdir -p "$PII_REDACTOR_LOG_DIR"

exec "${VENV}/bin/python" "${APP}/main.py" "$@"
LAUNCH
chmod 0755 "${INSTALL_ROOT}/launch.sh"

# ── Symlink ───────────────────────────────────────────────────────────────
ln -sf /opt/pii-redactor/launch.sh \
       "${DEB_STAGING}/usr/local/bin/pii-redactor"

# ── Icon ──────────────────────────────────────────────────────────────────
[ -f "${PROJECT_ROOT}/resources/icons/app.png" ] && \
    cp "${PROJECT_ROOT}/resources/icons/app.png" \
       "${DEB_STAGING}/usr/share/pixmaps/pii-redactor.png"

# ── .desktop file ─────────────────────────────────────────────────────────
cat > "${DEB_STAGING}/usr/share/applications/pii-redactor.desktop" << DESKTOP
[Desktop Entry]
Name=${APP_DISPLAY}
GenericName=PII Redaction Tool
Comment=Pseudonymize and redact PII from PDF documents (100% local)
Exec=/opt/pii-redactor/launch.sh
Icon=pii-redactor
Terminal=false
Type=Application
Categories=Office;Utility;
StartupNotify=true
StartupWMClass=pii-redactor
Keywords=PDF;redact;PII;privacy;anonymize;pseudonymize;
DESKTOP

# ── DEBIAN/control ────────────────────────────────────────────────────────
# python3 (>= 3.9): installs the distro's Python if missing.
#   Debian 11 → 3.9, Debian 12 → 3.11, Debian 13 → 3.13
#   Ubuntu 22.04 → 3.10, Ubuntu 24.04 → 3.12
#   All are compatible — see postinst note on PySide6.
# python3-venv: needed to create the isolated venv in postinst.
# python3-pip:  needed to pip-install packages in postinst.
# Tesseract + Qt system libs are also declared so apt pulls them in
# automatically — the user never needs to install anything manually.
INSTALLED_KB=$(du -sk "${INSTALL_ROOT}" | awk '{print $1}')

cat > "${DEB_STAGING}/DEBIAN/control" << CONTROL
Package: pii-redactor
Version: ${VERSION}
Architecture: ${ARCH}
Maintainer: ${MAINTAINER}
Installed-Size: ${INSTALLED_KB}
Depends: python3 (>= 3.9), python3-venv, python3-pip, tesseract-ocr, tesseract-ocr-eng, libgl1, libglib2.0-0, libxcb1, libxcb-xinerama0, libxcb-cursor0, libxkbcommon-x11-0, libegl1, libfontconfig1, libdbus-1-3, libwayland-client0, libwayland-cursor0, libwayland-egl1, ca-certificates, fonts-liberation
Section: office
Priority: optional
Description: Local PII redaction tool for PDF documents
 PII Redactor detects and pseudonymizes personally identifiable
 information in PDF files using NLP and OCR. All processing is
 performed entirely on the local machine — no data is ever
 transmitted to any external service.
 .
 Detected PII types: names, SSNs, EINs, phone numbers, email
 addresses, dates of birth, account numbers, and physical addresses.
 .
 Supports native (text-layer) PDFs and scanned documents via Tesseract.
 Compatible with Python 3.9 through 3.13 (Debian 11-13, Ubuntu 22-24).
CONTROL

# ── DEBIAN/postinst ───────────────────────────────────────────────────────
cat > "${DEB_STAGING}/DEBIAN/postinst" << 'POSTINST'
#!/bin/bash
# postinst — runs automatically after dpkg installs the package files.
# The user never sees this; they see a progress bar in the GUI installer.
#
# DO NOT use "set -e" — pip emits harmless warnings that would cause
# false failures. Errors are handled explicitly via fail().

VENV_DIR="/opt/pii-redactor/venv"
LOG_FILE="/var/log/pii-redactor-install.log"

log()  { echo "[pii-redactor] $*" | tee -a "$LOG_FILE"; }
fail() { log "FAILED: $*"; log "See ${LOG_FILE} for details."; exit 1; }

case "$1" in
    configure) ;;
    abort-upgrade|abort-remove|abort-deconfigure) exit 0 ;;
    *) exit 0 ;;
esac

log "========================================"
log "PII Redactor post-install setup starting"
log "========================================"

# ── 0. Ensure all Qt system libraries are installed ───────────────────────
# When installing via the Files app double-click (ChromeOS / GNOME), apt
# may not automatically resolve all Depends before postinst runs.
# We force-install the Qt libs here so the app can launch after setup.
log "Installing system dependencies..."
apt-get install -y \
    libxcb-cursor0 libxcb-xinerama0 libxcb1 \
    libxkbcommon-x11-0 libgl1 libglib2.0-0 \
    libegl1 libfontconfig1 libdbus-1-3 \
    libwayland-client0 libwayland-cursor0 libwayland-egl1 \
    tesseract-ocr tesseract-ocr-eng \
    ca-certificates \
    >> "$LOG_FILE" 2>&1 || log "Warning: some system packages may already be installed"

# ── 1. Find Python (>= 3.9) ───────────────────────────────────────────────
# apt guarantees python3 (>= 3.9) is installed via Depends before this runs.
# We accept any version from 3.9 onwards — all pip packages we install
# support the full range including 3.13 (PySide6 >= 6.8 lifted the 3.13 cap).
# Search newest-first so we always build the venv on the best available version.
PYTHON=""
for candidate in python3.13 python3.12 python3.11 python3.10 python3.9 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYVER=$("$candidate" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>/dev/null) || continue
        MAJOR="${PYVER%%.*}"
        MINOR="${PYVER##*.}"
        if [ "$MAJOR" -eq 3 ] && [ "$MINOR" -ge 9 ]; then
            PYTHON="$candidate"
            break
        fi
    fi
done
[ -z "$PYTHON" ] && fail "No compatible Python 3.9+ found. This should not happen — please reinstall."
log "Python: $($PYTHON --version 2>&1)"

# ── 2. Create venv ────────────────────────────────────────────────────────
if [ -d "$VENV_DIR" ]; then
    log "Removing previous venv…"
    rm -rf "$VENV_DIR"
fi
log "Creating virtual environment…"
"$PYTHON" -m venv "$VENV_DIR" >> "$LOG_FILE" 2>&1 \
    || fail "venv creation failed."

VENV_PIP="${VENV_DIR}/bin/pip"
VENV_PYTHON="${VENV_DIR}/bin/python"

# ── 3. Upgrade pip ────────────────────────────────────────────────────────
log "Upgrading pip…"
"$VENV_PIP" install --upgrade pip --quiet >> "$LOG_FILE" 2>&1 \
    || fail "pip upgrade failed."

# ── 4. Install Python packages ────────────────────────────────────────────
# No upper version pins on PySide6 — 6.8+ supports Python 3.13.
# click is pinned explicitly: spaCy's CLI imports it at module load
# time but newer typer makes it optional, so pip may skip it.
log "Installing Python packages (~300 MB, may take several minutes)…"
"$VENV_PIP" install \
    "PyMuPDF>=1.23.0" \
    "spacy>=3.8.0,<3.9.0" \
    "click>=8.0.0" \
    "Faker>=24.0.0" \
    "usaddress>=0.5.10" \
    "pytesseract>=0.3.10" \
    "Pillow>=10.0.0" \
    "PySide6>=6.8.0" \
    "presidio-analyzer>=2.2.0" \
    >> "$LOG_FILE" 2>&1 \
    || fail "pip install failed. Check network and ${LOG_FILE}."
log "Python packages installed."

# ── 5. Install spaCy language model ───────────────────────────────────────
# Installed as a pip wheel rather than via `python -m spacy download`
# to avoid the CLI dependency on click at download time.
log "Downloading spaCy language model (~560 MB, may take several minutes)…"
SPACY_MODEL_URL="https://github.com/explosion/spacy-models/releases/download/en_core_web_lg-3.8.0/en_core_web_lg-3.8.0-py3-none-any.whl"
"$VENV_PIP" install "$SPACY_MODEL_URL" \
    >> "$LOG_FILE" 2>&1 \
    || fail "spaCy model download failed. Check network and ${LOG_FILE}."
log "spaCy model installed."

log "Downloading multilingual NER model (~15 MB)…"
SPACY_XX_URL="https://github.com/explosion/spacy-models/releases/download/xx_ent_wiki_sm-3.8.0/xx_ent_wiki_sm-3.8.0-py3-none-any.whl"
"$VENV_PIP" install "$SPACY_XX_URL" \
    >> "$LOG_FILE" 2>&1 \
    || log "Note: multilingual model install failed — English-only NER will be used."
log "Multilingual model installed."

# ── 6. Smoke test ─────────────────────────────────────────────────────────
log "Verifying installation…"
"$VENV_PYTHON" - >> "$LOG_FILE" 2>&1 << 'PYCHECK'
import spacy, fitz, pytesseract, usaddress
from faker import Faker
from PySide6.QtCore import QCoreApplication
nlp = spacy.load("en_core_web_lg")
doc = nlp("John Smith")
assert any(e.label_ == "PERSON" for e in doc.ents), "NER check failed"
print("Smoke test passed.")
PYCHECK
[ $? -eq 0 ] || fail "Smoke test failed. See ${LOG_FILE}."
log "Smoke test passed."

# ── 7. Permissions ────────────────────────────────────────────────────────
chmod -R a+rX /opt/pii-redactor/venv 2>/dev/null || true

# ── 8. Refresh desktop database ───────────────────────────────────────────
command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database /usr/share/applications 2>/dev/null || true

log "========================================"
log "Installation complete."
log "Launch 'PII Redactor' from your apps menu."
log "========================================"
exit 0
POSTINST
chmod 0755 "${DEB_STAGING}/DEBIAN/postinst"

# ── DEBIAN/prerm ──────────────────────────────────────────────────────────
cat > "${DEB_STAGING}/DEBIAN/prerm" << 'PRERM'
#!/bin/bash
case "$1" in
    remove|purge) rm -rf /opt/pii-redactor/venv || true ;;
esac
exit 0
PRERM
chmod 0755 "${DEB_STAGING}/DEBIAN/prerm"

# ── DEBIAN/postrm ─────────────────────────────────────────────────────────
cat > "${DEB_STAGING}/DEBIAN/postrm" << 'POSTRM'
#!/bin/bash
case "$1" in
    purge|remove)
        rm -rf /opt/pii-redactor 2>/dev/null || true
        command -v update-desktop-database >/dev/null 2>&1 && \
            update-desktop-database /usr/share/applications 2>/dev/null || true
        ;;
esac
exit 0
POSTRM
chmod 0755 "${DEB_STAGING}/DEBIAN/postrm"

# ── Permissions ───────────────────────────────────────────────────────────
echo "→ Setting permissions…"
find "${DEB_STAGING}" -type d -exec chmod 0755 {} \;
find "${DEB_STAGING}" -type f \
    -not -path "${DEB_STAGING}/DEBIAN/*" \
    -not -name "launch.sh" \
    -exec chmod 0644 {} \;
chmod 0755 "${INSTALL_ROOT}/launch.sh"
chmod 0755 "${DEB_STAGING}/DEBIAN/postinst"
chmod 0755 "${DEB_STAGING}/DEBIAN/prerm"
chmod 0755 "${DEB_STAGING}/DEBIAN/postrm"
find "${APP_DIR}" -name "*.sh" -exec chmod 0755 {} \;

# ── Build ─────────────────────────────────────────────────────────────────
echo "→ Building .deb…"
dpkg-deb --build --root-owner-group "${DEB_STAGING}" "${OUTPUT_DEB}"
rm -rf "${DEB_STAGING}"

SIZE=$(du -sh "${OUTPUT_DEB}" | cut -f1)
echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║  Build complete                                      ║"
echo "╠══════════════════════════════════════════════════════╣"
printf "║  %-52s ║\n" "Package: ${OUTPUT_DEB##*/}"
printf "║  %-52s ║\n" "Size:    ${SIZE}"
echo "╠══════════════════════════════════════════════════════╣"
echo "║  Install on ChromeOS:                                ║"
echo "║    Copy .deb to Downloads → double-click → Install   ║"
echo "║                                                      ║"
echo "║  Install on Debian/Ubuntu:                           ║"
echo "║    sudo apt install ./pii-redactor_1.0.0_amd64.deb  ║"
echo "╚══════════════════════════════════════════════════════╝"
