# S11 RC2 clean-install correction

`1.0.0-rc.1` reached the installable NSIS stage but failed final product validation.

## Blocker 1: frozen Windows credential backend

The Python runtime used `keyring`, but PyInstaller did not explicitly collect keyring's dynamically
discovered Windows backend. RC2 collects `keyring`, `keyring.backends.Windows`, and `win32ctypes`.

The frozen runtime now exposes:

```powershell
nexus-runtime.exe credential-smoke
```

It performs a disposable set/get/delete round-trip through Windows Credential Manager. B2, staged
product verification, and clean-machine G11 all require this smoke to pass.

## Blocker 2: development data contaminated production AppData

Development and packaged Tauri builds previously shared:

```text
%APPDATA%\com.nexusbrain.desktop
```

RC2 changes debug/development Desktop builds to:

```text
%APPDATA%\com.nexusbrain.desktop-dev
```

Packaged builds keep the stable production namespace:

```text
%APPDATA%\com.nexusbrain.desktop
```

No historical user data is deleted automatically.

For same-account clean-install testing, close Nexus Brain and run:

```powershell
.\scripts\prepare_s11_pristine_appdata.ps1 -PreserveAsDev
```

When the `-dev` directory already exists, the script creates a timestamped backup instead.

## G11 correction

The clean-machine gate now rejects any non-empty production AppData before launch and verifies the
installed runtime's credential-store round-trip. The previous RC1 clean-machine evidence is invalid
and must not be used for closure.

Build and validate `1.0.0-rc.2` as a new exact artifact.
