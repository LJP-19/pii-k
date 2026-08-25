#!/usr/bin/env bash
# run.sh — Development launcher
# ==============================
# Sets up a venv (once), installs dependencies, and starts the application.
# Run from the project root:  bash run.sh
#
# Environment:
#   VENV_DIR   Override venv directory (default: .venv)
#   SKIP_DEPS  Set to 1 to skip pip install (faster re-runs)

set -euo pipefail
cd "$(dirname "$0")"

VENV_DIR="${VENV_DIR:-.venv}"
PYTHON="${VENV_DIR}/bin/python"
PIP="${VENV_DIR}/bin/pip"

# ── 1. Create venv if needed ──────────────────────────────────────────────
if [ ! -d "$VENV_DIR" ]; then
    echo "Creating virtual environment at ${VENV_DIR}…"
    python3 -m venv "$VENV_DIR"
fi

# ── 2. Install / update dependencies ─────────────────────────────────────
if [ "${SKIP_DEPS:-0}" != "1" ]; then
    echo "Installing dependencies…"
    "$PIP" install --upgrade pip --quiet
    "$PIP" install -r requirements.txt --quiet
fi

# ── 3. Download spaCy model if not present ────────────────────────────────
if ! "$PYTHON" -c "import spacy; spacy.util.get_package_path('en_core_web_lg')" \
        2>/dev/null; then
    echo "Downloading spaCy model en_core_web_lg (one-time, ~560 MB)…"
    "$PYTHON" -m spacy download en_core_web_lg
fi

# ── 4. Clear bytecode cache to avoid stale .pyc surprises ────────────────
find . -name "__pycache__" -type d \
    \( -path "./.venv" -prune -o -print \) \
    -exec rm -rf {} + 2>/dev/null || true

# ── 5. Launch ─────────────────────────────────────────────────────────────
echo "Launching PII Redactor…"
exec "$PYTHON" main.py "$@"
