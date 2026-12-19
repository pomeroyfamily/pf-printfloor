; PrintFloor for Windows: one installer, nothing else to install first.
;   makensis /DVERSION=0.22.0 /DSRC=<folder with PrintFloor\ and PrintFloorService.exe> /DOUT=<setup.exe> installer.nsi
; Installs to Program Files, runs PrintFloor as a Windows service (starts with the PC), opens it to the home
; network in Windows Firewall, and adds PrintFloor to the Start menu and desktop. Running a newer installer updates
; it in place. Printers and settings live in %ProgramData%\PrintFloor and are kept on update and uninstall.
Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!define APP "PrintFloor"
!define SVC "PrintFloorService.exe"
!define URL "http://localhost:8765"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP}"

Name "${APP}"
OutFile "${OUT}"
InstallDir "$PROGRAMFILES64\${APP}"
RequestExecutionLevel admin
SetCompressor /SOLID lzma
BrandingText "${APP} ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileDescription" "${APP} installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "MIT License"

!define MUI_ICON "printfloor.ico"
!define MUI_UNICON "printfloor.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "This installs PrintFloor ${VERSION}, your 3D printer dashboard.$\r$\n$\r$\nIt runs in the background and starts with the computer, so it's always there for your phone and other computers at home.$\r$\n$\r$\nIf PrintFloor is already installed, this updates it. Your printers and settings are kept."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open PrintFloor now"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenDashboard
!define MUI_FINISHPAGE_TEXT "PrintFloor is running.$\r$\n$\r$\nOn this computer: the PrintFloor icon on the desktop or in the Start menu.$\r$\nFrom a phone on the same Wi-Fi: http://<this computer's name>:8765$\r$\n$\r$\nIf phones can't reach it, set this computer's network to Private in Windows Settings."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "PrintFloor needs 64-bit Windows 10 or 11."
    Abort
  ${EndIf}
  SetRegView 64
FunctionEnd

; PrintFloor.exe can still be running for a moment after the service says it stopped (seen after an offered update):
; wait until its files can be removed, and end it after about 10 seconds
!macro WaitForPrintFloorToExit
  StrCpy $R9 0
  ${Do}
    Delete "$INSTDIR\PrintFloor\PrintFloor.exe"
    ${IfNot} ${FileExists} "$INSTDIR\PrintFloor\PrintFloor.exe"
      ${Break}
    ${EndIf}
    IntOp $R9 $R9 + 1
    ${If} $R9 = 20
      nsExec::ExecToLog 'taskkill /F /IM PrintFloor.exe'
      Pop $0
    ${EndIf}
    ${If} $R9 > 40
      ${Break}
    ${EndIf}
    Sleep 500
  ${Loop}
!macroend

Function OpenDashboard
  ExecShell "open" "${URL}"
FunctionEnd

Section "PrintFloor" SecMain
  SetShellVarContext all
  SetOutPath "$INSTDIR"
  ; an update: stop the running PrintFloor so its files can be replaced
  ${If} ${FileExists} "$INSTDIR\${SVC}"
    DetailPrint "Stopping PrintFloor..."
    nsExec::ExecToLog '"$INSTDIR\${SVC}" stop'
    Pop $0
    !insertmacro WaitForPrintFloorToExit
    RMDir /r "$INSTDIR\PrintFloor"
  ${EndIf}

  File "${SRC}\${SVC}"
  File "PrintFloorService.xml"
  File "printfloor.ico"
  File /r "${SRC}\PrintFloor"
  CreateDirectory "$APPDATA\PrintFloor"

  ; the service: add it (a no-op error if it's already there), then pick up a changed PrintFloorService.xml
  DetailPrint "Adding the PrintFloor service..."
  nsExec::ExecToLog '"$INSTDIR\${SVC}" install'
  Pop $0
  nsExec::ExecToLog '"$INSTDIR\${SVC}" refresh'
  Pop $0
  DetailPrint "Starting PrintFloor..."
  nsExec::ExecToLog '"$INSTDIR\${SVC}" start'
  Pop $0

  ; Windows Firewall: let phones and other computers on the home network in (and printer discovery replies)
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="${APP}"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall add rule name="${APP}" dir=in action=allow program="$INSTDIR\PrintFloor\PrintFloor.exe" enable=yes profile=private,domain'
  Pop $0

  ; shortcuts open the dashboard in the browser
  WriteINIStr "$INSTDIR\PrintFloor.url" "InternetShortcut" "URL" "${URL}"
  WriteINIStr "$INSTDIR\PrintFloor.url" "InternetShortcut" "IconFile" "$INSTDIR\printfloor.ico"
  WriteINIStr "$INSTDIR\PrintFloor.url" "InternetShortcut" "IconIndex" "0"
  CopyFiles /SILENT "$INSTDIR\PrintFloor.url" "$SMPROGRAMS\PrintFloor.url"
  CopyFiles /SILENT "$INSTDIR\PrintFloor.url" "$DESKTOP\PrintFloor.url"

  WriteUninstaller "$INSTDIR\Uninstall PrintFloor.exe"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayName" "${APP}"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINST_KEY}" "Publisher" "PrintFloor"
  WriteRegStr HKLM "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\printfloor.ico"
  WriteRegStr HKLM "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall PrintFloor.exe"'
  WriteRegStr HKLM "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall PrintFloor.exe" /S'
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Function un.onInit
  SetRegView 64
FunctionEnd

Section "Uninstall"
  SetShellVarContext all
  nsExec::ExecToLog '"$INSTDIR\${SVC}" stop'
  Pop $0
  nsExec::ExecToLog '"$INSTDIR\${SVC}" uninstall'
  Pop $0
  !insertmacro WaitForPrintFloorToExit
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="${APP}"'
  Pop $0
  ; offered updates (app/updates.py): the one-time task that ran an update, and the downloaded installers
  nsExec::ExecToLog 'schtasks /Delete /TN "PrintFloor update" /F'
  Pop $0
  RMDir /r "$APPDATA\PrintFloor\updates"
  Delete "$SMPROGRAMS\PrintFloor.url"
  Delete "$DESKTOP\PrintFloor.url"
  RMDir /r "$INSTDIR\PrintFloor"
  Delete "$INSTDIR\${SVC}"
  Delete "$INSTDIR\PrintFloorService.xml"
  Delete "$INSTDIR\printfloor.ico"
  Delete "$INSTDIR\PrintFloor.url"
  Delete "$INSTDIR\Uninstall PrintFloor.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKLM "${UNINST_KEY}"
  ; printers and settings stay unless asked (the default answer, also when silent, keeps them)
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Also delete your printers and settings?$\r$\n$\r$\nChoose No to keep them for next time." /SD IDNO IDNO keep
    RMDir /r "$APPDATA\PrintFloor"
  keep:
SectionEnd
