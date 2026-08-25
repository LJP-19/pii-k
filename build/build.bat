@echo off
:: build\build.bat
:: ================
:: Windows build script for PII Redactor.
::
:: Requirements:
::   - Python 3.11+ from python.org (NOT Microsoft Store Python)
::   - Tesseract 5.x installed to default path
::     https://github.com/UB-Mannheim/tesseract/wiki
::   - NSIS 3.x  https://nsis.sourceforge.io
::
:: Usage (from project root in cmd.exe or PowerShell):
::   build\build.bat
::
:: Output:
::   build\dist\PII_Redactor.exe   (PyInstaller single-file)
::   build\dist\PII_Redactor_Setup_1.0.0.exe  (NSIS installer)

setlocal EnableDelayedExpansion

set APP_VERSION=1.0.0
set VENV_DIR=.venv
set PYTHON=%VENV_DIR%\Scripts\python.exe
set PIP=%VENV_DIR%\Scripts\pip.exe
set PYINSTALLER=%VENV_DIR%\Scripts\pyinstaller.exe
set MAKENSIS="C:\Program Files (x86)\NSIS\makensis.exe"

echo.
echo ==========================================
echo   PII Redactor  Build Script  v%APP_VERSION%
echo   Platform: Windows
echo ==========================================
echo.

:: ── 1. Virtual environment ────────────────────────────────────────────────
if not exist "%VENV_DIR%" (
    echo ^> Creating virtual environment ...
    python -m venv %VENV_DIR%
    if errorlevel 1 (
        echo ERROR: Failed to create venv. Is Python 3.11+ installed?
        exit /b 1
    )
)

echo ^> Installing dependencies ...
%PIP% install --upgrade pip --quiet
%PIP% install --upgrade pyinstaller -r requirements.txt --quiet
if errorlevel 1 (
    echo ERROR: pip install failed.
    exit /b 1
)

:: ── 2. spaCy model ────────────────────────────────────────────────────────
%PYTHON% -c "import spacy; spacy.util.get_package_path('en_core_web_lg')" >nul 2>&1
if errorlevel 1 (
    echo ^> Downloading spaCy model en_core_web_lg ...
    %PYTHON% -m spacy download en_core_web_lg
) else (
    echo ^> spaCy model already installed.
)

:: ── 3. Tesseract check ────────────────────────────────────────────────────
if "%TESSERACT_BUILD_PATH%"=="" (
    set TESSERACT_BUILD_PATH=C:\Program Files\Tesseract-OCR\tesseract.exe
)
if not exist "%TESSERACT_BUILD_PATH%" (
    echo.
    echo WARNING: Tesseract not found at %TESSERACT_BUILD_PATH%
    echo          OCR on scanned PDFs will not work in the built app.
    echo          Install from: https://github.com/UB-Mannheim/tesseract/wiki
    echo.
) else (
    echo ^> Tesseract found at: %TESSERACT_BUILD_PATH%
)

:: ── 4. Clean ──────────────────────────────────────────────────────────────
echo ^> Cleaning previous build ...
if exist "build\dist" rmdir /s /q "build\dist"
if exist "build\build_work" rmdir /s /q "build\build_work"
mkdir "build\dist"

:: ── 5. PyInstaller ────────────────────────────────────────────────────────
echo ^> Running PyInstaller ...
%PYINSTALLER% ^
    build\pii_redactor.spec ^
    --distpath  build\dist ^
    --workpath  build\build_work ^
    --noconfirm ^
    --clean
if errorlevel 1 (
    echo ERROR: PyInstaller failed.
    exit /b 1
)
echo ^> PyInstaller finished.

:: ── 6. NSIS installer ────────────────────────────────────────────────────
if exist %MAKENSIS% (
    echo ^> Building NSIS installer ...
    %MAKENSIS% installer\windows\installer.nsi
    if errorlevel 1 (
        echo WARNING: NSIS build failed. PyInstaller .exe is still usable.
    ) else (
        echo ^> Installer built: build\dist\PII_Redactor_Setup_%APP_VERSION%.exe
    )
) else (
    echo ^> NSIS not found — skipping installer.
    echo    Install NSIS from https://nsis.sourceforge.io to build the installer.
)

:: ── 7. Done ───────────────────────────────────────────────────────────────
echo.
echo ==========================================
echo   Build complete!
echo ==========================================
dir build\dist
