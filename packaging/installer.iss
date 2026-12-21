; Inno Setup — installer per-utente, senza amministratore, dati preservati.
#define MyAppName "JARVIS"
#ifndef MyAppVersion
#error MyAppVersion deve essere passata da CI: ISCC /DMyAppVersion=0.1.<run_number> (o tag)
#endif
[Setup]
AppId={{8F3A2B10-4C5D-4E6F-9A1B-0123456789AB}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\JARVIS
PrivilegesRequired=lowest
OutputBaseFilename=JARVIS-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
[Tasks]
Name: "autostart"; Description: "Avvia JARVIS con Windows (background + tray)"; Flags: unchecked
Name: "desktopicon"; Description: "Icona sul desktop"; Flags: unchecked
[Files]
Source: "..\dist\JARVIS\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{autoprograms}\JARVIS"; Filename: "{app}\JARVIS.exe"
Name: "{autodesktop}\JARVIS"; Filename: "{app}\JARVIS.exe"; Tasks: desktopicon
[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "JARVIS"; ValueData: """{app}\JARVIS.exe"" --headless --tray"; Tasks: autostart; Flags: uninsdeletevalue
[Run]
Filename: "{app}\JARVIS.exe"; Description: "Avvia JARVIS ora"; Flags: nowait postinstall skipifsilent
; I dati (memoria/modelli) vivono fuori da {app} e NON vengono cancellati
; in aggiornamento/disinstallazione.
