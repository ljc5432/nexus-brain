param([string]$SourceDataDir="$env:APPDATA\com.nexusbrain.desktop")
$ErrorActionPreference="Stop";$Root=(Resolve-Path (Join-Path $PSScriptRoot "..")).Path;$Python=Join-Path $Root ".venv\Scripts\python.exe";$Runtime=Join-Path $Root "build\s11\runtime\python\nexus-runtime.exe"
if(-not(Test-Path $Python)){throw ".venv does not exist."};if(-not(Test-Path $Runtime)){throw "Packaged runtime is missing."};Set-Location $Root;& $Python scripts\verify_s11_upgrade_snapshot.py --source-data-dir $SourceDataDir --runtime-exe $Runtime;if($LASTEXITCODE-ne0){throw "S11 upgrade snapshot verification failed"}
