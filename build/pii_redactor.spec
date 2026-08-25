# -*- mode: python ; coding: utf-8 -*-
"""
build/pii_redactor.spec
=======================
PyInstaller spec file — produces a self-contained macOS .app bundle.

Run from the PROJECT ROOT:
    pyinstaller build/pii_redactor.spec

Prerequisites (all handled by build/mac_build.sh):
    brew install tesseract tesseract-lang create-dmg
    pip install pyinstaller -r requirements.txt
    pip install "https://github.com/explosion/spacy-models/releases/download/en_core_web_lg-3.8.0/en_core_web_lg-3.8.0-py3-none-any.whl"
"""

import sys, os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_all

PROJECT_ROOT = Path(SPECPATH).parent
SRC = PROJECT_ROOT

# ── Tesseract binary + tessdata ───────────────────────────────────────────
# brew install tesseract puts the binary at:
#   Apple Silicon: /opt/homebrew/bin/tesseract
#   Intel Mac:     /usr/local/bin/tesseract
# Override with TESSERACT_BUILD_PATH env var if installed elsewhere.

tess_candidates = [
    os.environ.get("TESSERACT_BUILD_PATH", ""),
    "/opt/homebrew/bin/tesseract",
    "/usr/local/bin/tesseract",
]
tess_bin = next((p for p in tess_candidates if p and Path(p).is_file()), "")

tesseract_binaries = [(tess_bin, ".")] if tess_bin else []

tesseract_datas = []
if tess_bin:
    for tessdata_dir in [
        Path(tess_bin).parent.parent / "share" / "tessdata",
        Path("/opt/homebrew/share/tessdata"),
        Path("/usr/local/share/tessdata"),
    ]:
        if tessdata_dir.is_dir():
            # Bundle English + OSD (orientation detection)
            for lang_file in ["eng.traineddata", "osd.traineddata"]:
                lang_path = tessdata_dir / lang_file
                if lang_path.is_file():
                    tesseract_datas.append((str(lang_path), "tessdata"))
            break

if not tess_bin:
    print("WARNING: Tesseract not found — OCR will not work.")
    print("         Run: brew install tesseract")

# ── spaCy model ───────────────────────────────────────────────────────────
# Installed via pip as a wheel package, lives in site-packages.
spacy_model_datas = []
try:
    import spacy.util
    model_path = spacy.util.get_package_path("en_core_web_lg")
    spacy_model_datas = [(str(model_path), "en_core_web_lg")]
    print(f"spaCy model found at: {model_path}")
except Exception as e:
    # Fallback: search site-packages directly
    import site
    for sp in site.getsitepackages():
        candidate = Path(sp) / "en_core_web_lg"
        if candidate.is_dir():
            spacy_model_datas = [(str(candidate), "en_core_web_lg")]
            print(f"spaCy model found (fallback) at: {candidate}")
            break
    if not spacy_model_datas:
        print(f"WARNING: en_core_web_lg not found ({e})")
        print("         Run: pip install https://github.com/explosion/spacy-models/releases/download/en_core_web_lg-3.8.0/en_core_web_lg-3.8.0-py3-none-any.whl")

# ── Collect packages ──────────────────────────────────────────────────────
pyside6_d,  pyside6_b,  pyside6_h  = collect_all("PySide6")
fitz_d,     fitz_b,     fitz_h     = collect_all("fitz")
spacy_d,    spacy_b,    spacy_h    = collect_all("spacy")
thinc_d,    thinc_b,    thinc_h    = collect_all("thinc")
cymem_d,    cymem_b,    cymem_h    = collect_all("cymem")
preshed_d,  preshed_b,  preshed_h  = collect_all("preshed")
blis_d,     blis_b,     blis_h     = collect_all("blis")
srsly_d,    srsly_b,    srsly_h    = collect_all("srsly")
PIL_d,      PIL_b,      PIL_h      = collect_all("PIL")
faker_d,    faker_b,    faker_h    = collect_all("faker")

usaddress_d = collect_data_files("usaddress")

# Application source
app_datas = [
    (str(SRC / "engine"),    "engine"),
    (str(SRC / "ui"),        "ui"),
    (str(SRC / "services"),  "services"),
    (str(SRC / "launcher"),  "launcher"),
    (str(SRC / "resources"), "resources"),
]

all_datas = (
    app_datas
    # NOTE: en_core_web_lg is NOT bundled via datas — see Windows spec note.
    # The model is copied next to the executable by the build workflow.
    + pyside6_d + fitz_d + spacy_d + thinc_d + cymem_d
    + preshed_d + blis_d + srsly_d + PIL_d + faker_d
    + usaddress_d + tesseract_datas
)

all_binaries = (
    pyside6_b + fitz_b + spacy_b + thinc_b + cymem_b
    + preshed_b + blis_b + srsly_b + PIL_b + faker_b
    + tesseract_binaries
)

all_hidden = (
    pyside6_h + fitz_h + spacy_h + thinc_h + cymem_h
    + preshed_h + blis_h + srsly_h + PIL_h + faker_h
    + [
        "spacy.lang.en", "spacy.lang.en.stop_words",
        "spacy.pipeline.ner", "spacy.pipeline.tok2vec",
        "spacy.pipeline.tagger", "spacy.pipeline.senter",
        "spacy.tokenizer", "spacy.tokens", "spacy.vocab",
        "thinc.api", "thinc.backends", "thinc.backends.numpy_ops",
        "usaddress", "pycrfsuite",
        "click",
        "faker", "faker.providers", "faker.providers.person",
        "faker.providers.person.en_US", "faker.providers.address",
        "faker.providers.address.en_US", "faker.providers.phone_number",
        "faker.providers.internet", "faker.providers.date_time",
        "pytesseract", "fitz",
        "PIL", "PIL.Image", "PIL.ImageFilter", "PIL.ImageEnhance",
        "PySide6.QtCore", "PySide6.QtWidgets", "PySide6.QtGui",
        "PySide6.QtPrintSupport",
    ]
)

# ── Analysis ──────────────────────────────────────────────────────────────
a = Analysis(
    [str(SRC / "main.py")],
    pathex=[str(SRC)],
    binaries=all_binaries,
    datas=all_datas,
    hiddenimports=all_hidden,
    hookspath=[str(SRC / "build" / "hooks")],
    runtime_hooks=[str(SRC / "build" / "runtime_hook.py")],
    excludes=[
        "tkinter", "matplotlib", "scipy", "pandas",
        "IPython", "notebook", "jupyter", "_pytest",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

# ── macOS .app bundle ─────────────────────────────────────────────────────
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="PII Redactor",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(SRC / "resources" / "icons" / "app.icns"),
)

coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False,
    upx=False,
    name="PII Redactor",
)

app = BUNDLE(
    coll,
    name="PII Redactor.app",
    icon=str(SRC / "resources" / "icons" / "app.icns"),
    bundle_identifier="com.piiredactor.app",
    info_plist={
        "CFBundleDisplayName":        "PII Redactor",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion":            "1.0.0",
        "NSHighResolutionCapable":    True,
        "NSRequiresAquaSystemAppearance": False,
        "LSMinimumSystemVersion":     "12.0",
        "NSHumanReadableCopyright":   "",
        "CFBundleDocumentTypes":      [],
    },
)
