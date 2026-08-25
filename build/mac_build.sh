#!/usr/bin/env bash
# build/mac_build.sh
# ==================
# Builds PII_Redactor_1.0.0.dmg on macOS.
#
# USAGE
#   cd /path/to/pii_redactor
#   bash build/mac_build.sh
#
# REQUIREMENTS
#   macOS 12 or later
#   Internet connection (first run only)
#   Homebrew  — installed automatically if missing
#   Python 3.12 — installed automatically via pyenv

set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT_ROOT="$(pwd)"

APP_NAME="PII Redactor"
APP_VERSION="1.0.0"
PYENV_ROOT="${HOME}/.pyenv"
PYTHON_VERSION="3.12.10"
VENV_DIR="${PROJECT_ROOT}/.venv-build"
LOG="${PROJECT_ROOT}/build_mac.log"

# Truncate log
: > "$LOG"
echo "Build started: $(date)" >> "$LOG"

echo "=========================================="
echo "  PII Redactor -- macOS Build  v${APP_VERSION}"
echo "=========================================="
echo ""

# ── Guard: macOS only ────────────────────────────────────────────────────
if [[ "$(uname)" != "Darwin" ]]; then
    echo "ERROR: This script must run on macOS."
    exit 1
fi

# ── Step 1: Homebrew ─────────────────────────────────────────────────────
echo "Step 1/9  Homebrew..."

# Add Homebrew to PATH first (covers both Apple Silicon and Intel)
# Must be done before checking if brew exists
if [[ -f /opt/homebrew/bin/brew ]]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
elif [[ -f /usr/local/bin/brew ]]; then
    eval "$(/usr/local/bin/brew shellenv)"
fi

if ! command -v brew >/dev/null 2>&1; then
    echo "  Installing Homebrew (may ask for your Mac password)..."
    NONINTERACTIVE=1 /bin/bash -c \
        "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" \
        >> "$LOG" 2>&1

    # Re-add to PATH after install
    if [[ -f /opt/homebrew/bin/brew ]]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
    elif [[ -f /usr/local/bin/brew ]]; then
        eval "$(/usr/local/bin/brew shellenv)"
    fi

    # Permanently add to shell profile so future sessions work
    SHELL_PROFILE=""
    if [[ -f "${HOME}/.zprofile" ]]; then
        SHELL_PROFILE="${HOME}/.zprofile"
    elif [[ -f "${HOME}/.bash_profile" ]]; then
        SHELL_PROFILE="${HOME}/.bash_profile"
    else
        SHELL_PROFILE="${HOME}/.zprofile"
        touch "$SHELL_PROFILE"
    fi

    if [[ -f /opt/homebrew/bin/brew ]]; then
        echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> "$SHELL_PROFILE"
    elif [[ -f /usr/local/bin/brew ]]; then
        echo 'eval "$(/usr/local/bin/brew shellenv)"' >> "$SHELL_PROFILE"
    fi
    echo "  Homebrew installed and added to your shell profile."
fi

echo "  Homebrew: $(brew --version | head -1)"

# ── Step 2: Tesseract + create-dmg ───────────────────────────────────────
echo "Step 2/9  Tesseract and create-dmg..."
for dep in tesseract create-dmg; do
    if ! brew list "$dep" &>/dev/null; then
        echo "  Installing ${dep}..."
        brew install "$dep" >> "$LOG" 2>&1
    else
        echo "  ${dep}: already installed"
    fi
done

TESS_BIN="$(brew --prefix)/bin/tesseract"
echo "  Tesseract: $("$TESS_BIN" --version 2>&1 | head -1)"

# ── Step 3: Python 3.12 via pyenv ────────────────────────────────────────
# We always use Python 3.12 via pyenv regardless of what is already
# installed on the system. This guarantees compatibility with all our
# packages and avoids issues with Python 3.13+ or system Python.
echo "Step 3/9  Python 3.12 via pyenv..."

if ! command -v pyenv >/dev/null 2>&1; then
    echo "  Installing pyenv..."
    brew install pyenv >> "$LOG" 2>&1
fi

export PYENV_ROOT="${HOME}/.pyenv"
export PATH="${PYENV_ROOT}/bin:${PATH}"
eval "$(pyenv init -)"

if ! pyenv versions --bare 2>/dev/null | grep -q "^${PYTHON_VERSION}$"; then
    echo "  Installing Python ${PYTHON_VERSION} (takes a few minutes)..."
    pyenv install "$PYTHON_VERSION" >> "$LOG" 2>&1
else
    echo "  Python ${PYTHON_VERSION}: already installed"
fi

PYTHON3="${PYENV_ROOT}/versions/${PYTHON_VERSION}/bin/python3"
if [[ ! -x "$PYTHON3" ]]; then
    echo "ERROR: Python ${PYTHON_VERSION} not found at ${PYTHON3}"
    exit 1
fi
echo "  Python: $("$PYTHON3" --version)"

# ── Step 4: Virtual environment ───────────────────────────────────────────
echo "Step 4/9  Virtual environment..."
if [[ -d "$VENV_DIR" ]]; then
    rm -rf "$VENV_DIR"
fi
"$PYTHON3" -m venv "$VENV_DIR" >> "$LOG" 2>&1
"${VENV_DIR}/bin/pip" install --upgrade pip --quiet >> "$LOG" 2>&1
echo "  venv created at ${VENV_DIR}"

# ── Step 4b: Xcode command line tools (needed for any C extensions) ───────
echo "Step 4b   Xcode command line tools..."
if ! xcode-select -p >/dev/null 2>&1; then
    echo "  Installing Xcode command line tools..."
    xcode-select --install >> "$LOG" 2>&1 || true
    # Wait for installation
    until xcode-select -p >/dev/null 2>&1; do
        sleep 5
    done
fi
echo "  Xcode tools: $(xcode-select -p)"

# ── Step 5: Python packages ───────────────────────────────────────────────
echo "Step 5/9  Python packages (~300 MB)..."

# Install packages individually so a single failure is easier to diagnose
PACKAGES=(
    "PyMuPDF>=1.23.0"
    "spacy>=3.8.0,<3.9.0"
    "click>=8.0.0"
    "Faker>=24.0.0"
    "usaddress>=0.5.10"
    "pytesseract>=0.3.10"
    "Pillow>=10.0.0"
    "PySide6>=6.8.0"
    "pyinstaller>=6.3.0"
)

for package in "${PACKAGES[@]}"; do
    echo "  Installing ${package}..."
    "${VENV_DIR}/bin/pip" install "$package" --quiet >> "$LOG" 2>&1 || {
        echo "  ERROR: Failed to install ${package}"
        echo "  See build_mac.log for details."
        exit 1
    }
done
echo "  All packages installed."

# ── Step 6: spaCy model ──────────────────────────────────────────────────
echo "Step 6/9  spaCy language model (~560 MB)..."
SPACY_MODEL_URL="https://github.com/explosion/spacy-models/releases/download/en_core_web_lg-3.8.0/en_core_web_lg-3.8.0-py3-none-any.whl"
if ! "${VENV_DIR}/bin/python" \
        -c "import spacy.util; spacy.util.get_package_path('en_core_web_lg')" \
        >> "$LOG" 2>&1; then
    echo "  Downloading model..."
    "${VENV_DIR}/bin/pip" install "$SPACY_MODEL_URL" \
        --quiet >> "$LOG" 2>&1
else
    echo "  Model already installed."
fi

# ── Step 7: PyInstaller ───────────────────────────────────────────────────
echo "Step 7/9  Building app bundle (2-5 minutes)..."
rm -rf "${PROJECT_ROOT}/build/dist" "${PROJECT_ROOT}/build/build_work"
mkdir -p "${PROJECT_ROOT}/build/dist"

export TESSERACT_BUILD_PATH="$TESS_BIN"

"${VENV_DIR}/bin/pyinstaller" \
    build/pii_redactor.spec \
    --distpath  build/dist \
    --workpath  build/build_work \
    --noconfirm \
    --clean >> "$LOG" 2>&1

APP_BUNDLE="${PROJECT_ROOT}/build/dist/${APP_NAME}.app"
if [[ ! -d "$APP_BUNDLE" ]]; then
    echo "ERROR: App bundle not produced. See build_mac.log."
    exit 1
fi
echo "  Bundle created."

# ── Step 8: Code sign (optional) ─────────────────────────────────────────
if [[ -n "${CODESIGN_ID:-}" ]]; then
    echo "Step 8/9  Code signing..."
    codesign --deep --force --verify \
        --options runtime \
        --entitlements "installer/macos/entitlements.plist" \
        --sign "$CODESIGN_ID" \
        "$APP_BUNDLE" >> "$LOG" 2>&1
    echo "  Signed."
else
    echo "Step 8/9  Code signing skipped (CODESIGN_ID not set)."
fi

# ── Step 9: DMG ───────────────────────────────────────────────────────────
echo "Step 9/9  Building DMG..."
DMG_OUTPUT="${PROJECT_ROOT}/build/dist/PII_Redactor_${APP_VERSION}.dmg"

CREATE_DMG_ARGS=(
    --volname        "${APP_NAME} ${APP_VERSION}"
    --volicon        "${PROJECT_ROOT}/resources/icons/app.icns"
    --window-pos     200 150
    --window-size    540 380
    --icon-size      128
    --icon           "${APP_NAME}.app" 140 190
    --hide-extension "${APP_NAME}.app"
    --app-drop-link  400 190
    --no-internet-enable
)

[[ -f "${PROJECT_ROOT}/installer/macos/dmg_background.png" ]] && \
    CREATE_DMG_ARGS+=(--background "${PROJECT_ROOT}/installer/macos/dmg_background.png")

create-dmg "${CREATE_DMG_ARGS[@]}" "$DMG_OUTPUT" "$APP_BUNDLE" >> "$LOG" 2>&1
echo "  DMG created."

# ── Notarise (optional) ───────────────────────────────────────────────────
if [[ -n "${NOTARIZE_APPLE_ID:-}" ]]; then
    echo "  Notarising..."
    xcrun notarytool submit "$DMG_OUTPUT" \
        --apple-id "$NOTARIZE_APPLE_ID" \
        --team-id  "$NOTARIZE_TEAM_ID" \
        --password "@keychain:AC_PASSWORD" \
        --wait >> "$LOG" 2>&1
    xcrun stapler staple "$DMG_OUTPUT" >> "$LOG" 2>&1
    echo "  Notarised and stapled."
fi

# ── Done ─────────────────────────────────────────────────────────────────
DMG_SIZE="$(du -sh "$DMG_OUTPUT" | cut -f1)"
echo ""
echo "=========================================="
echo "  Build complete!"
echo "=========================================="
echo ""
echo "  DMG: ${DMG_OUTPUT}"
echo "  Size: ${DMG_SIZE}"
echo ""
echo "Share PII_Redactor_${APP_VERSION}.dmg with Mac users."
echo "They double-click it, drag to Applications, done."
