# G11 exact-artifact evidence binding

Clean-machine evidence must refer to the exact NSIS installer that is later declared in the release
manifest. S11 therefore records the installer's SHA-256 in `clean-machine.json` and rejects final
evidence if that digest differs from the installer under `build/s11/artifacts/`.

After clean-machine validation, **do not rebuild the installer**. Finalize the existing artifact:

```powershell
.\scripts\check_s11_product_closure.ps1 `
  -CleanMachineEvidence ".\clean-machine.json" `
  -FinalizeExistingArtifact `
  -RequireFinalEvidence
```

If upgrade evidence does not already exist, add `-UpgradeDataDir` to the same command. That check is
non-destructive and operates on a SQLite backup; it does not rebuild the installer.

This preserves the release chain:

```text
installer SHA-256
  == product-build evidence
  == clean-machine evidence
  == release-manifest SHA-256
```
