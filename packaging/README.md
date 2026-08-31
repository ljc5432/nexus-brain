# S11 Production Packaging

`build/s11/runtime/` contains a shared PyInstaller API/Worker runtime plus Qdrant 1.19.0. Tauri maps that directory into `$RESOURCE/runtime/` and builds a Windows NSIS installer. Development remains `.venv + PYTHONPATH + vendor/qdrant`; packaged mode requires no project Python, Node, or Docker.

Main command:

```powershell
.\scripts\check_s11_product_closure.ps1 -UpgradeDataDir "$env:APPDATA\com.nexusbrain.desktop"
```

Final clean-machine evidence is required before G11 RC can be marked PASS.
