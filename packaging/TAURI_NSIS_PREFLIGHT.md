# S11 Tauri / NSIS network preflight

The Tauri NSIS bundler uses a local tool cache under `%LOCALAPPDATA%\tauri\NSIS`.
On restricted or unstable networks the bundler's own one-shot GitHub download can time out.

`prepare_s11_tauri_nsis.ps1` prewarms the exact toolchain expected by the current Tauri bundler:

- NSIS 3.11
- `nsis_tauri_utils.dll` v0.5.3

Both downloads are verified against the hashes pinned by Tauri before being copied into the cache.
The script retries downloads and can fall back to `curl.exe`.

The product build invokes the repository-local `@tauri-apps/cli` executable directly instead of
routing through `pnpm exec`, which removes an extra command-resolution failure layer.

Run manually when diagnosing the toolchain:

```powershell
.\scripts\prepare_s11_tauri_nsis.ps1
```

Then resume the existing packaged runtime without rebuilding B1/B2:

```powershell
.\scripts\build_s11_product_rc.ps1 -SkipFoundation
```
