@echo off
:: setup_github.bat
:: ================
:: Run this once on Windows to push the project to GitHub.
:: After that, GitHub Actions builds the Mac DMG and Linux DEB automatically.
::
:: Requirements:
::   Git for Windows -- https://git-scm.com/download/win
::
:: Usage:
::   1. Fill in the four lines below
::   2. Double-click this file

:: ── FILL IN THESE FOUR LINES ─────────────────────────────────────────────
set GITHUB_USERNAME=LJP-19
set REPO_NAME=pii-k
set GIT_NAME=LJP-19
set GIT_EMAIL=lanzpascual219@gmail.com
:: ─────────────────────────────────────────────────────────────────────────

echo.
echo ==========================================
echo   PII Redactor -- GitHub Setup
echo ==========================================
echo.

where git >nul 2>&1
if errorlevel 1 (
    echo ERROR: Git is not installed.
    echo Install from: https://git-scm.com/download/win
    pause
    exit /b 1
)
echo Git found: OK

cd /d "%~dp0"

if not exist "main.py" (
    echo ERROR: main.py not found.
    echo Make sure this file is inside the pii_redactor folder.
    pause
    exit /b 1
)

echo Project folder: %CD%
echo GitHub username: %GITHUB_USERNAME%
echo.

:: Configure git identity
git config --global user.name "%GIT_NAME%"
git config --global user.email "%GIT_EMAIL%"
echo Git identity: %GIT_NAME% ^<%GIT_EMAIL%^>
echo.

:: Initialise git if needed
if not exist ".git" (
    echo Initialising Git repository...
    git init
    git branch -M main
)

:: Stage all files
echo Adding files...
git add .

:: Try to commit -- ignore error if nothing to commit
git commit -m "Update" 2>nul
if errorlevel 1 (
    echo Nothing new to commit.
)

:: Set remote
git remote remove origin 2>nul
git remote add origin https://github.com/%GITHUB_USERNAME%/%REPO_NAME%.git

:: Pull remote changes first to avoid rejection
echo Syncing with GitHub...
git fetch origin 2>nul
git rebase origin/main 2>nul

:: Push
echo.
echo Pushing to GitHub...
echo (A browser or login prompt may appear -- sign in with your GitHub account)
echo.
git push -u origin main

if errorlevel 1 (
    echo.
    echo Push failed. Try these steps:
    echo   1. Make sure the repository exists at:
    echo      https://github.com/%GITHUB_USERNAME%/%REPO_NAME%
    echo   2. If it does not exist, go to https://github.com/new
    echo      Name: %REPO_NAME%, set Private, do NOT add README
    echo   3. Run this file again
    echo.
    pause
    exit /b 1
)

echo.
echo ==========================================
echo   Done! Build is running on GitHub.
echo ==========================================
echo.
echo To get your installers:
echo   1. Go to https://github.com/%GITHUB_USERNAME%/%REPO_NAME%/actions
echo   2. Wait ~20 minutes for the build to finish
echo   3. Click the latest run
echo   4. Scroll down to Artifacts
echo   5. Download PII-Redactor-macOS (DMG) or PII-Redactor-Linux (DEB)
echo.
pause
