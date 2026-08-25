"""
scripts/install_spacy_model.py
==============================
Installs the spaCy en_core_web_lg model if not already present.
Called from GitHub Actions — works on Windows, macOS, and Linux
without any shell escaping issues.
"""

import subprocess
import sys

MODEL_URL = (
    "https://github.com/explosion/spacy-models/releases/download/"
    "en_core_web_lg-3.8.0/en_core_web_lg-3.8.0-py3-none-any.whl"
)

try:
    import spacy.util
    spacy.util.get_package_path("en_core_web_lg")
    print("spaCy model en_core_web_lg already installed.")
except Exception:
    print("Installing spaCy model en_core_web_lg...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", MODEL_URL])
    print("spaCy model installed.")
