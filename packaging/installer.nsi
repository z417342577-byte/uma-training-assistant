Unicode True
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

!ifndef APP_VERSION
  !define APP_VERSION "0.1.0"
!endif
!ifndef MANIFEST_URL
  !define MANIFEST_URL "https://example.invalid/release-manifest.json"
!endif

Name "赛马娘育成助手 ${APP_VERSION}"
OutFile "..\release\UmaTrainingAssistant-Setup-${APP_VERSION}-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\UmaTrainingAssistant"
InstallDirRegKey HKCU "Software\UmaTrainingAssistant" "InstallDir"
RequestExecutionLevel user
BrandingText "赛马娘育成助手 · 本地桌面应用"

!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Section "安装引导程序" SecInstall
  SetOutPath "$INSTDIR"
  File "..\dist\bootstrap\uma-bootstrap.exe"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\UmaTrainingAssistant" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\UmaTrainingAssistant" "Version" "${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant" "DisplayName" "赛马娘育成助手"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant" "Publisher" "Uma Training Assistant"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant" "NoRepair" 1
  CreateDirectory "$SMPROGRAMS\赛马娘育成助手"
  CreateShortcut "$SMPROGRAMS\赛马娘育成助手\赛马娘育成助手.lnk" "$INSTDIR\uma-bootstrap.exe" "--manifest ${MANIFEST_URL} --install-root \"$INSTDIR\"" "" 0 SW_SHOWNORMAL "" "启动赛马娘育成助手"
  CreateShortcut "$DESKTOP\赛马娘育成助手.lnk" "$INSTDIR\uma-bootstrap.exe" "--manifest ${MANIFEST_URL} --install-root \"$INSTDIR\"" "" 0 SW_SHOWNORMAL "" "启动赛马娘育成助手"
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\赛马娘育成助手.lnk"
  RMDir /r "$SMPROGRAMS\赛马娘育成助手"
  Delete "$INSTDIR\uma-bootstrap.exe"
  Delete "$INSTDIR\Uninstall.exe"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UmaTrainingAssistant"
  DeleteRegKey HKCU "Software\UmaTrainingAssistant"
  RMDir "$INSTDIR"
SectionEnd
