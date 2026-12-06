Unicode true
!include LogicLib.nsh
!include x64.nsh
Name "AgentTogether"
OutFile "${OUTPUT}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\AgentTogether"
SetCompressor /SOLID lzma
Icon "${ICONFILE}"
ShowInstDetails show
ShowUninstDetails show
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles
!define ARP "Software\Microsoft\Windows\CurrentVersion\Uninstall\AgentTogetherDesktop"
Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK "需要 64 位 Windows。"
    Abort
  ${EndIf}
FunctionEnd
Section "Install"
  SetShellVarContext current
  CreateDirectory "$INSTDIR"
  ClearErrors
  FileOpen $0 "$INSTDIR\AgentTogether.exe" a
  IfErrors locked
  FileClose $0
  SetOutPath "$INSTDIR"
  File /r "${PAYLOAD}\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortCut "$SMPROGRAMS\AgentTogether.lnk" "$INSTDIR\AgentTogether.exe"
  WriteRegStr HKCU "${ARP}" "DisplayName" "AgentTogether"
  WriteRegStr HKCU "${ARP}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${ARP}" "DisplayIcon" "$INSTDIR\AgentTogether.exe"
  WriteRegStr HKCU "${ARP}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegDWORD HKCU "${ARP}" "NoModify" 1
  WriteRegDWORD HKCU "${ARP}" "NoRepair" 1
  Goto done
  locked:
    MessageBox MB_OK "请先从系统托盘退出 AgentTogether，再重新安装。"
    Abort
  done:
SectionEnd
Section "Uninstall"
  SetShellVarContext current
  ClearErrors
  Delete "$INSTDIR\AgentTogether.exe"
  IfErrors 0 +3
    MessageBox MB_OK "请先从系统托盘退出 AgentTogether，再重试。"
    Abort
  !include "${MANIFEST}"
  Delete "$SMPROGRAMS\AgentTogether.lnk"
  DeleteRegKey HKCU "${ARP}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
