# S11 Packaging Foundation

Nexus-Brain uses one **PyInstaller onedir** Python runtime for both API and Worker. The executable
`nexus-runtime.exe` accepts `api` or `worker` as its first argument. Sharing one onedir avoids
shipping the heavy document/ML dependency graph twice.

Development remains unchanged: Desktop launches the project `.venv` with repository `PYTHONPATH`.
Release builds switch `RuntimeSupervisor` to packaged mode and launch the frozen executable with
`NEXUS_PROFILE=prod`. Packaged mode never requires system Python or Node.

Build and verify the standalone Python runtime:

```powershell
.\scripts\build_s11_python_runtime.ps1
.\scripts\verify_s11_python_runtime.ps1
```

The next S11 packaging batch stages Qdrant beside `build/s11/runtime/python`, bundles the whole
runtime directory as a Tauri resource, produces the Windows NSIS installer, and executes installed
fresh/upgrade G11 smoke tests.
