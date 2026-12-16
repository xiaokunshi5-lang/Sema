; Sema Windows NSIS hooks.
; - Tauri config covers the maintenance page. The preinstall hook also checks
;   the installed version, because silent installs bypass that page.
; - Install/uninstall refuse while Sidecar is alive; no process-name killing.
; - Sema user data is not deleted by this hook. The Tauri uninstall checkbox
;   removes the Tauri bundle directories, including the WebView2 profile.
;   The custom English label describes that scope. A native-handle-anchored deletion flow is future work.

!include LogicLib.nsh

Var SemaSidecarProbe
Var SemaInstalledVersion

!macro SemaAbortIfSidecarRunning Phase
  nsis_tauri_utils::FindProcessCurrentUser "sema-sidecar.exe"
  Pop $SemaSidecarProbe
  ${If} $SemaSidecarProbe != 0
    ; Upgrade compatibility: an older HARRY sidecar must also block installation.
    nsis_tauri_utils::FindProcessCurrentUser "harry-sidecar.exe"
    Pop $SemaSidecarProbe
  ${EndIf}
  ${If} $SemaSidecarProbe = 0
    IfSilent SemaSidecarSilent_${Phase} 0
    MessageBox MB_OK|MB_ICONSTOP "Sema Sidecar (or a legacy HARRY sidecar) is still running. Exit the application and retry. The installer will not terminate processes."
    Abort
    SemaSidecarSilent_${Phase}:
      SetErrorLevel 2
      Abort
  ${EndIf}
!macroend

!macro SemaRejectDowngrade
  ReadRegStr $SemaInstalledVersion SHCTX "${UNINSTKEY}" "DisplayVersion"
  ${If} $SemaInstalledVersion != ""
    nsis_tauri_utils::SemverCompare "${VERSION}" "$SemaInstalledVersion"
    Pop $SemaInstalledVersion
    ${If} $SemaInstalledVersion = -1
      IfSilent SemaDowngradeSilent 0
      MessageBox MB_OK|MB_ICONSTOP "A newer Sema version is already installed."
      Abort
      SemaDowngradeSilent:
        SetErrorLevel 3
        Abort
    ${EndIf}
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro SemaRejectDowngrade
  !insertmacro SemaAbortIfSidecarRunning PreInstall
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ${IfNot} ${FileExists} "$INSTDIR\sema-sidecar.exe"
    IfSilent SemaPostInstallMissingSilent 0
    MessageBox MB_OK|MB_ICONSTOP "Installation incomplete: sema-sidecar.exe was not found. Download the installer again."
    Abort
    SemaPostInstallMissingSilent:
      SetErrorLevel 2
      Abort
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro SemaAbortIfSidecarRunning PreUninstall
!macroend
