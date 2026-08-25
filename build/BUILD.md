# PII Redactor — Build & Packaging Guide

This document is the complete reference for building distributable installers
on all supported platforms.

---

## Output artifacts

| Platform | Primary artifact | Secondary |
|----------|-----------------|-----------|
| macOS    | `PII_Redactor_1.0.0.dmg` (drag-to-install) | — |
| Windows  | `PII_Redactor_Setup_1.0.0.exe` (NSIS one-click installer) | `PII_Redactor.exe` (standalone, no installer needed) |
| Linux / ChromeOS | `PII_Redactor_1.0.0_amd64.deb` (dpkg / GUI installer) | `PII_Redactor-1.0.0-x86_64.AppImage` (portable) |

All builds are **self-contained**.  The output artifact bundles:
- Python 3.11 runtime (PyInstaller)
- All Python packages
- spaCy `en_core_web_lg` NLP model (~760 MB)
- Tesseract 5.x OCR binary + `eng.traineddata`
- PySide6 Qt runtime

**The end user does not install Python, pip, spaCy, or Tesseract.**

### Why DEB for Linux (not AppImage only)?

ChromeOS (Crostini) integrates `.deb` files natively — the Files app shows
an "Install with Linux" button when you click a `.deb`.  No Terminal is
required.  AppImage requires `chmod +x` from a terminal before it will run,
which breaks the no-Terminal requirement.  Both formats are built by default;
the DEB is the primary distribution artifact for ChromeOS users.

### Why NSIS for Windows (not MSI)?

NSIS produces a standard `.exe` installer that most Windows users recognize.
It supports silent install (`/S`) for enterprise deployment, registers in
Add/Remove Programs, and creates Start Menu and optional Desktop shortcuts.
MSI would add complexity without meaningful benefit for this use case.

---

## Prerequisites (all platforms)

### Python
Use the official **python.org** installer — not Homebrew, Microsoft Store,
or a system Python.  Version: **Python 3.11.x**.

- macOS: `python-3.11.9-macos11.pkg`
- Windows: `python-3.11.9-amd64.exe` (check "Add to PATH")
- Linux: use pyenv or the python.org source tarball

### Tesseract OCR
Must be installed on the **build machine** so the spec can locate and bundle
the binary.  It does not need to be installed on the end user's machine.

**macOS:**
```bash
brew install tesseract
```

**Windows:**
Download from https://github.com/UB-Mannheim/tesseract/wiki
Default path: `C:\Program Files\Tesseract-OCR\tesseract.exe`

**Linux:**
```bash
sudo apt-get install tesseract-ocr tesseract-ocr-eng
```

---

## macOS Build

```bash
brew install create-dmg

cd /path/to/pii_redactor
bash build/build.sh
```

**Output:** `build/dist/PII_Redactor_1.0.0.dmg`

### Optional: code signing and notarisation
```bash
export CODESIGN_ID="Developer ID Application: Your Name (TEAMID)"
export NOTARIZE_APPLE_ID="you@example.com"
export NOTARIZE_TEAM_ID="TEAMID"
# Store password in Keychain as "AC_PASSWORD"
bash build/build.sh
```

Notarisation is required for Gatekeeper to allow the app on macOS 13+
without the user right-clicking → Open.

### Troubleshooting: macOS
| Symptom | Cause | Fix |
|---------|-------|-----|
| "damaged or can't be verified" | Missing notarisation | Right-click → Open, or notarise |
| spaCy model not found | Bundle path wrong | Verify `spacy_datas` in spec output |
| `tesseract: command not found` | Binary not bundled | Check spec `tesseract_binaries` output |
| Qt crash on M1 | Architecture mismatch | Build on the target architecture |

---

## Windows Build

Open **Command Prompt** (not PowerShell):

```cmd
cd C:\path\to\pii_redactor
build\build.bat
```

**Output:**
- `build\dist\PII_Redactor.exe` (standalone)
- `build\dist\PII_Redactor_Setup_1.0.0.exe` (NSIS installer)

Custom Tesseract path:
```cmd
set TESSERACT_BUILD_PATH=C:\MyApps\Tesseract\tesseract.exe
build\build.bat
```

### Troubleshooting: Windows
| Symptom | Cause | Fix |
|---------|-------|-----|
| `python not found` | Python not on PATH | Reinstall from python.org, check "Add to PATH" |
| `DLL load failed` | Missing VC++ runtime | Install VC++ Redistributable 2015–2022 |
| Antivirus quarantine | PyInstaller PE heuristic | Code-sign with trusted cert |
| `tesseract not found` | Binary missing from bundle | Install Tesseract before running build.bat |

---

## Linux / ChromeOS Build

```bash
sudo apt-get install tesseract-ocr tesseract-ocr-eng \
    dpkg-dev libgl1 libglib2.0-0 libxcb-xinerama0 \
    libxcb-cursor0 libxkbcommon-x11-0

cd /path/to/pii_redactor
bash build/build.sh
```

**Output (primary):** `build/dist/PII_Redactor_1.0.0_amd64.deb`

### DEB installation

**ChromeOS (Crostini):**
1. Copy the `.deb` to the Downloads folder
2. Open Files app → Linux files → double-click the `.deb`
3. Click "Install with Linux"
4. Open the launcher and find "PII Redactor"

No Terminal is required after this point.

**Debian/Ubuntu:**
```bash
sudo dpkg -i PII_Redactor_1.0.0_amd64.deb
# Install missing shared library dependencies if needed:
sudo apt-get install -f
```

**Uninstall:**
```bash
sudo dpkg -r pii-redactor
```

### AppImage (also built automatically if appimagetool is on PATH)

```bash
wget https://github.com/AppImage/appimagetool/releases/latest/download/appimagetool-x86_64.AppImage
chmod +x appimagetool-x86_64.AppImage
export APPIMAGETOOL=$(pwd)/appimagetool-x86_64.AppImage
bash build/build.sh
```

AppImage is useful for portable deployments or systems without dpkg.
**Note:** AppImage requires `chmod +x` from a terminal before first run,
which is why the DEB is preferred for ChromeOS.

### Troubleshooting: Linux / ChromeOS
| Symptom | Cause | Fix |
|---------|-------|-----|
| `xcb plugin not found` | Missing Qt XCB deps | `apt-get install libxcb-cursor0 libxkbcommon-x11-0` |
| `GLIBC_2.3x not found` | Build machine too new | Build on Ubuntu 20.04 (oldest supported LTS) |
| DEB install fails: missing deps | Shared libs not present | `sudo apt-get install -f` after dpkg -i |
| Blank window on ChromeOS | Missing GPU drivers | `export QT_QPA_PLATFORM=xcb` in launcher |

---

## Application Icons

Replace the placeholder icons before distributing:

```
resources/icons/app.icns   ← macOS (use iconutil)
resources/icons/app.ico    ← Windows (use ImageMagick)
resources/icons/app.png    ← Linux / ChromeOS (256×256 PNG)
```

See `resources/icons/ICONS_README.md` for exact creation commands.

---

## Version number

The version string lives in **one place**:

```python
# services/updater.py
VERSION = "1.0.0"
```

Also update these four locations when cutting a release:
- `build/version_info.txt` — Windows PE resource (4-tuple)
- `installer/windows/installer.nsi` — `!define APP_VERSION`
- `build/pii_redactor.spec` — `CFBundleShortVersionString`, `CFBundleVersion`
- `installer/linux/create_deb.sh` — `APP_VERSION`

A release script that updates all five automatically would be a good addition.

---

## Adding Automatic Updates (future)

The update seam is already in place (`services/updater.py`).

When ready to implement:

1. Serve a JSON manifest at a stable URL:
```json
{
    "version": "1.1.0",
    "platforms": {
        "darwin-arm64": { "url": "…", "sha256": "…" },
        "win32-x64":    { "url": "…", "sha256": "…" },
        "linux-x86_64": { "url": "…", "sha256": "…" }
    }
}
```

2. Set `UPDATE_MANIFEST_URL` in `services/updater.py`.
3. Implement `check_for_updates()` to fetch in a QThread, compare versions,
   and emit a signal for a non-blocking notification banner.
4. On confirmation, download to temp, verify SHA-256, replace bundle, relaunch.

No other file needs to change — the interface is already wired into the startup sequence.

---

## CI/CD

```yaml
# .github/workflows/release.yml
jobs:
  build-macos:
    runs-on: macos-latest
    steps:
      - uses: actions/checkout@v4
      - run: brew install create-dmg tesseract
      - run: bash build/build.sh
      - uses: actions/upload-artifact@v4
        with: { path: build/dist/*.dmg }

  build-windows:
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@v4
      - run: choco install nsis tesseract
      - run: build\build.bat
        shell: cmd
      - uses: actions/upload-artifact@v4
        with: { path: 'build\dist\*.exe' }

  build-linux:
    runs-on: ubuntu-20.04   # oldest LTS for maximum GLIBC compatibility
    steps:
      - uses: actions/checkout@v4
      - run: sudo apt-get install -y tesseract-ocr tesseract-ocr-eng
      - run: bash build/build.sh
      - uses: actions/upload-artifact@v4
        with: { path: build/dist/*.deb }
```
