; installer/windows/installer.nsi
; =================================
; NSIS installer for PII Redactor on Windows.
; Produces: PII_Redactor_Setup_1.0.0.exe
;
; Input: build\dist\PII_Redactor\  (PyInstaller one-folder output)
;
; Silent install:   PII_Redactor_Setup_1.0.0.exe /S
; Silent uninstall: "%PROGRAMFILES%\PII Redactor\Uninstall.exe" /S

!define APP_NAME    "PII Redactor"
!define APP_VERSION "1.0.0"
!define APP_DIR     "PII_Redactor"
!define APP_EXE     "PII_Redactor.exe"
!define APP_GUID    "{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}"
!define PUBLISHER   "PII Redactor"
!define INSTALL_DIR "PIIRedactor"

!include "MUI2.nsh"
!include "LogicLib.nsh"

Name        "${APP_NAME} ${APP_VERSION}"
OutFile     "PII_Redactor_Setup_${APP_VERSION}.exe"
InstallDir  "$PROGRAMFILES64\${INSTALL_DIR}"
InstallDirRegKey HKLM "Software\${APP_NAME}" "InstallPath"
RequestExecutionLevel admin
SetCompressor /SOLID lzma

; ── MUI Pages ──────────────────────────────────────────────────────────────
!define MUI_WELCOMEPAGE_TEXT "This will install ${APP_NAME} ${APP_VERSION} on your computer.$\r$\n$\r$\nAll processing is 100% local. No data ever leaves your machine.$\r$\n$\r$\nClick Next to continue."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY

!define MUI_FINISHPAGE_RUN          "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT     "Launch ${APP_NAME} now"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; ── Installer ──────────────────────────────────────────────────────────────
Section "Main" SecMain
    SectionIn RO

    SetOutPath "$INSTDIR"

    ; Copy all PyInstaller bundle files recursively
    File /r "..\..\build\dist\${APP_DIR}\*"

    ; Explicitly ensure spaCy model directory is fully copied
    ; en_core_web_lg must be a direct child of $INSTDIR so models.py finds it
    SetOutPath "$INSTDIR\en_core_web_lg"
    File /r "..\..\build\dist\${APP_DIR}\en_core_web_lg\*"
    SetOutPath "$INSTDIR"

    ; Start Menu
    CreateDirectory "$SMPROGRAMS\${APP_NAME}"
    CreateShortcut  "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" \
                    "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
    CreateShortcut  "$SMPROGRAMS\${APP_NAME}\Uninstall.lnk" \
                    "$INSTDIR\Uninstall.exe"

    ; Desktop shortcut
    CreateShortcut "$DESKTOP\${APP_NAME}.lnk" \
                   "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0

    ; Registry
    WriteRegStr   HKLM "Software\${APP_NAME}" "InstallPath" "$INSTDIR"
    WriteRegStr   HKLM "Software\${APP_NAME}" "Version"     "${APP_VERSION}"
    WriteRegStr   HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "DisplayName"      "${APP_NAME}"
    WriteRegStr   HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "DisplayVersion"   "${APP_VERSION}"
    WriteRegStr   HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "Publisher"        "${PUBLISHER}"
    WriteRegStr   HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "UninstallString"  "$INSTDIR\Uninstall.exe"
    WriteRegStr   HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "InstallLocation"  "$INSTDIR"
    WriteRegStr   HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "DisplayIcon"      "$INSTDIR\${APP_EXE}"
    WriteRegDWORD HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "NoModify" 1
    WriteRegDWORD HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}" \
        "NoRepair"  1

    WriteUninstaller "$INSTDIR\Uninstall.exe"
SectionEnd

; ── Uninstaller ────────────────────────────────────────────────────────────
Section "Uninstall"
    RMDir /r "$INSTDIR"

    Delete "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk"
    Delete "$SMPROGRAMS\${APP_NAME}\Uninstall.lnk"
    RMDir  "$SMPROGRAMS\${APP_NAME}"
    Delete "$DESKTOP\${APP_NAME}.lnk"

    DeleteRegKey HKLM "Software\${APP_NAME}"
    DeleteRegKey HKLM \
        "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_GUID}"
SectionEnd
