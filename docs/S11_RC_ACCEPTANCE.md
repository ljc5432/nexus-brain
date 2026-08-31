# S11 Packaging / V1 RC Acceptance

Run the consolidated build:

```powershell
.\scripts\check_s11_product_closure.ps1 -UpgradeDataDir "$env:APPDATA\com.nexusbrain.desktop"
```

This builds the packaged Python runtime, stages Qdrant, verifies API/Worker/Qdrant on a fresh data directory, builds the NSIS installer, performs a non-destructive SQLite backup/migration test of existing AppData, and writes release evidence under `build/s11/artifacts/`.

## Clean-machine G11

Install the generated NSIS package on a clean Windows user/VM. Copy `scripts/check_s11_clean_machine.ps1` to that machine and run:

```powershell
.\check_s11_clean_machine.ps1 -AppExe "<installed Nexus Brain.exe>" -EvidencePath ".\clean-machine.json"
```

Bring `clean-machine.json` back and finalize:

```powershell
.\scripts\check_s11_product_closure.ps1 -UpgradeDataDir "$env:APPDATA\com.nexusbrain.desktop" -CleanMachineEvidence ".\clean-machine.json" -RequireFinalEvidence
```

Only `S11 PRODUCT CLOSURE / G11 RC PASS` closes S11 as an RC. Stable `v1.0.0` is still forbidden until `RETRIEVAL-G10-DEBT-01` is fixed, Strict G10 passes, and final G11 is rerun against the exact release artifact.
