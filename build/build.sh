#!/usr/bin/env bash
# build/build.sh
# ==============
# Master build script for PII Redactor.
#
# Detects the current platform and runs the appropriate build pipeline:
#   macOS  → PyInstaller .app → create-dmg → DMG
#   Linux  → PyInstaller folder → AppImage
#   Windows → run build\build.bat instead (see note below)
#
# Usage (from project root):
#   bash build/build.sh
#
# Environment variables:
#   CODESIGN_ID          macOS Developer ID (optional)
#   NOTARIZE_APPLE_ID    Apple ID for notarisation (optional)
#   NOTARIZE_TEAM_ID     Team ID for notarisation (optional)
#   TESSERACT_BUILD_PATH Override Tesseract binary path
#   VENV_DIR             Path to venv (default: .venv)
#   SKIP_VENV            Set to 1 to skip venv creation

set -euo pipefail
cd "$(dirname "$0")/.."    # always run from project root
PROJECT_ROOT="$(pwd)"

PLATFORM="$(uname -s)"
VENV_DIR="${VENV_DIR:-.venv}"
PYTHON="${VENV_DIR}/bin/python"
PIP="${VENV_DIR}/bin/pip"
PYINSTALLER="${VENV_DIR}/bin/pyinstaller"
APP_VERSION="1.0.0"

echo "╔══════════════════════════════════════════╗"
echo "║       PII Redactor  Build Script         ║"
echo "║       v${APP_VERSION}   Platform: ${PLATFORM}          ║"
echo "╚══════════════════════════════════════════╝"
echo ""

# ── 1. Python virtual environment ─────────────────────────────────────────
if [ "${SKIP_VENV:-0}" != "1" ]; then
    if [ ! -d "$VENV_DIR" ]; then
        echo "→ Creating virtual environment at ${VENV_DIR} …"
        python3 -m venv "$VENV_DIR"
    fi

    echo "→ Installing / upgrading dependencies …"
    "$PIP" install --upgrade pip --quiet
    "$PIP" install --upgrade \
        pyinstaller \
        -r requirements.txt \
        --quiet
else
    echo "→ Skipping venv (SKIP_VENV=1)"
fi

# ── 2. spaCy model ────────────────────────────────────────────────────────
if ! "$PYTHON" -c "import spacy; spacy.util.get_package_path('en_core_web_lg')" \
        2>/dev/null; then
    echo "→ Downloading spaCy model en_core_web_lg …"
    "$PYTHON" -m spacy download en_core_web_lg
else
    echo "→ spaCy model en_core_web_lg already installed."
fi

# ── 3. Verify Tesseract ───────────────────────────────────────────────────
TESS_BIN="${TESSERACT_BUILD_PATH:-}"
if [ -z "$TESS_BIN" ]; then
    TESS_BIN="$(which tesseract 2>/dev/null || true)"
fi

if [ -z "$TESS_BIN" ] || [ ! -f "$TESS_BIN" ]; then
    echo ""
    echo "⚠️  WARNING: Tesseract not found."
    echo "   OCR on scanned PDFs will not work in the built app."
    echo "   Install Tesseract and re-run, or set TESSERACT_BUILD_PATH."
    echo ""
else
    echo "→ Tesseract found at: ${TESS_BIN}"
    export TESSERACT_BUILD_PATH="$TESS_BIN"
fi

# ── 4. Clean previous build output ────────────────────────────────────────
echo "→ Cleaning previous build output …"
rm -rf build/dist build/build_work
mkdir -p build/dist

# ── 5. PyInstaller ────────────────────────────────────────────────────────
echo "→ Running PyInstaller …"
"$PYINSTALLER" \
    build/pii_redactor.spec \
    --distpath  build/dist \
    --workpath  build/build_work \
    --noconfirm \
    --clean

echo "→ PyInstaller finished."

# ── 6. Platform installer ─────────────────────────────────────────────────
if [[ "$PLATFORM" == "Darwin" ]]; then
    echo "→ Building macOS DMG …"
    bash installer/macos/create_dmg.sh

elif [[ "$PLATFORM" == "Linux" ]]; then
    echo "→ Building Linux .deb package (for Debian/Ubuntu/ChromeOS) …"
    bash installer/linux/create_deb.sh

    echo "→ Building Linux AppImage (portable) …"
    if command -v "${APPIMAGETOOL:-appimagetool-x86_64.AppImage}" &>/dev/null; then
        bash installer/linux/create_appimage.sh
    else
        echo "   Skipping AppImage — appimagetool not found."
        echo "   Set APPIMAGETOOL=/path/to/appimagetool to enable."
    fi

else
    echo ""
    echo "→ Windows installer: run  build\\build.bat  on a Windows machine."
    echo "   (Cannot cross-compile Windows .exe from ${PLATFORM})"
fi

# ── 7. Done ───────────────────────────────────────────────────────────────
echo ""
echo "╔══════════════════════════════════════════╗"
echo "║             Build complete!              ║"
echo "╚══════════════════════════════════════════╝"
ls -lh build/dist/
