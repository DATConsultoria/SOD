Unicode True
RequestExecutionLevel user
!include "MUI2.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"

!define PRODUCT "SOD Novo"
!define EXE "SOD Pedidos.exe"
!define PILOT_EXE "Fluxo Pedidos.exe"
!define SHORTCUT_ICON "sod-mark.ico"
!define DESKTOP_NAME "SOD Pedidos Novo"
!define LEGACY_PRODUCT "Nexo Pedidos"
!define DATA "$LOCALAPPDATA\SOD Pedidos Novo"
!define MENU "$SMPROGRAMS\${PRODUCT}"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SODPedidosNovo"
!define INSTALLER_VERSION "1.7.89"
!define MIN_FREE_MB 256

Name "${PRODUCT}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\${PRODUCT}"
InstallDirRegKey HKCU "${UNINSTALL_KEY}" "InstallLocation"
SetCompressor /SOLID zlib
VIProductVersion "${INSTALLER_VERSION}.0"
VIAddVersionKey "ProductName" "${PRODUCT}"
VIAddVersionKey "FileDescription" "Instalador do salesorderdesk"
VIAddVersionKey "FileVersion" "${INSTALLER_VERSION}"
VIAddVersionKey "ProductVersion" "${INSTALLER_VERSION}"

!define MUI_ICON "sod.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o salesorderdesk"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "PortugueseBR"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "O salesorderdesk precisa de uma versão de 64 bits do Windows."
    SetErrorLevel 1
    Abort
  ${EndIf}
FunctionEnd

Function CheckInstallSpace
  ${GetRoot} "$INSTDIR" $0
  System::Call 'kernel32::GetDiskFreeSpaceExW(w "$0\", *l .r1, p 0, p 0) i.r2'
  ${If} $2 == 0
    MessageBox MB_ICONSTOP "Não foi possível verificar o espaço no disco $0. Confira se a unidade está disponível e tente novamente." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  System::Int64Op $1 / 1048576
  Pop $1
  ${If} $1 < ${MIN_FREE_MB}
    MessageBox MB_ICONSTOP "O disco $0 tem $1 MB livres. Libere pelo menos ${MIN_FREE_MB} MB no disco e execute o instalador novamente." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
FunctionEnd

Function CheckWritableFile
  Pop $0
  ${If} ${FileExists} "$0"
    System::Call 'kernel32::CreateFileW(w r0, i 0x40000000, i 7, p 0, i 3, i 0x80, p 0) p.r1'
    ${If} $1 == -1
      MessageBox MB_ICONSTOP "O Windows não liberou a gravação de $0.$\r$\nFeche o painel do SOD e desconecte as janelas do Piloto. Depois execute o instalador novamente." /SD IDOK
      SetErrorLevel 1
      Abort
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r1)'
  ${EndIf}
FunctionEnd

Section "${PRODUCT}"
  SetShellVarContext current
  Call CheckInstallSpace
  Push "$INSTDIR\${EXE}"
  Call CheckWritableFile
  Push "$INSTDIR\${PILOT_EXE}"
  Call CheckWritableFile
  Push "$INSTDIR\Nexo-Robo\Nexo-Robo.exe"
  Call CheckWritableFile
  Push "$INSTDIR\Nexo-Robo\_internal\python312.dll"
  Call CheckWritableFile
  SetOutPath "$INSTDIR"
  File "${PAYLOAD}\${EXE}"
  File "${PAYLOAD}\${PILOT_EXE}"
  File /oname=${SHORTCUT_ICON} "sod.ico"
  File "${PAYLOAD}\Microsoft.Web.WebView2.Core.dll"
  File "${PAYLOAD}\Microsoft.Web.WebView2.WinForms.dll"
  File "${PAYLOAD}\WebView2Loader.dll"
  File "${PAYLOAD}\Guia-do-robo.txt"
  File "${PAYLOAD}\WebView2-LICENSE.txt"
  File "${PAYLOAD}\WebView2-NOTICE.txt"
  SetOutPath "$INSTDIR\Nexo-Robo"
  File /r "${PAYLOAD}\Nexo-Robo\*"
!ifdef BUNDLED_PANEL
  SetOutPath "$INSTDIR\PainelLocal"
  File /r "${PAYLOAD}\PainelLocal\*"
!endif

  SetOutPath "${DATA}\config"
  SetOverwrite off
  File "${PROFILE}"
  SetOverwrite on

  SetOutPath "$INSTDIR"
  ${IfNot} ${FileExists} "$INSTDIR\${EXE}"
    MessageBox MB_ICONSTOP "O executável do SOD Pedidos está indisponível após a instalação. Consulte a mensagem de proteção do Windows ou do antivírus." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  CreateDirectory "${MENU}"
  ClearErrors
  CreateShortCut "$DESKTOP\${DESKTOP_NAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${SHORTCUT_ICON}" 0
  ${IfNot} ${Errors}
    System::Call 'shell32::SHChangeNotify(i 0x2000, i 0x1005, w "$DESKTOP\${DESKTOP_NAME}.lnk", p 0)'
  ${EndIf}
  CreateDirectory "$SMSTARTUP"
  ClearErrors
  CreateShortCut "$SMSTARTUP\${PRODUCT}.lnk" "$INSTDIR\${EXE}" '--abrir-ao-entrar' "$INSTDIR\${SHORTCUT_ICON}" 0
  ${If} ${Errors}
    MessageBox MB_ICONEXCLAMATION "O Windows não permitiu configurar a abertura automática do salesorderdesk nesta conta."
  ${EndIf}
  CreateShortCut "${MENU}\${PRODUCT}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\${SHORTCUT_ICON}" 0
  Delete "${MENU}\Robô TOTVS.lnk"
  CreateShortCut "${MENU}\Piloto de Pedidos.lnk" "$INSTDIR\${PILOT_EXE}" '--robo' "$INSTDIR\${SHORTCUT_ICON}" 0
  CreateShortCut "${MENU}\Robô Br Brand.lnk" "$INSTDIR\${PILOT_EXE}" '--brbrand' "$INSTDIR\${SHORTCUT_ICON}" 0
  CreateShortCut "${MENU}\Guia do robô.lnk" "$INSTDIR\Guia-do-robo.txt"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${PRODUCT}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '$\"$INSTDIR\Desinstalar.exe$\"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\${SHORTCUT_ICON},0"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${INSTALLER_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  ${If} ${FileExists} "${DATA}\Br Brand\inicio-automatico.dat"
    ExecWait '"$INSTDIR\${PILOT_EXE}" --brbrand-remover-inicio' $0
    ${If} $0 != 0
      MessageBox MB_ICONEXCLAMATION "Desative o início automático do robô Br Brand antes de desinstalar."
      Abort
    ${EndIf}
  ${EndIf}
  ${If} ${FileExists} "${DATA}\config\inicio-automatico.dat"
    ExecWait '"$INSTDIR\${PILOT_EXE}" --robo-remover-inicio' $0
    ${If} $0 != 0
      MessageBox MB_ICONEXCLAMATION "Autorize a remoção do início automático do Piloto antes de desinstalar."
      Abort
    ${EndIf}
  ${EndIf}
  Delete "$DESKTOP\${DESKTOP_NAME}.lnk"
  Delete "$SMSTARTUP\${PRODUCT}.lnk"
  Delete "${MENU}\${PRODUCT}.lnk"
  Delete "${MENU}\Robô TOTVS.lnk"
  Delete "${MENU}\Piloto de Pedidos.lnk"
  Delete "${MENU}\Robô Br Brand.lnk"
  Delete "${MENU}\Guia do robô.lnk"
  RMDir "${MENU}"
  Delete "$INSTDIR\${EXE}"
  Delete "$INSTDIR\${PILOT_EXE}"
  Delete "$INSTDIR\${SHORTCUT_ICON}"
  Delete "$INSTDIR\Microsoft.Web.WebView2.Core.dll"
  Delete "$INSTDIR\Microsoft.Web.WebView2.WinForms.dll"
  Delete "$INSTDIR\WebView2Loader.dll"
  Delete "$INSTDIR\Guia-do-robo.txt"
  Delete "$INSTDIR\WebView2-LICENSE.txt"
  Delete "$INSTDIR\WebView2-NOTICE.txt"
  RMDir /r "$INSTDIR\Nexo-Robo"
  RMDir /r "$INSTDIR\PainelLocal"
  Delete "$INSTDIR\Desinstalar.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
SectionEnd
