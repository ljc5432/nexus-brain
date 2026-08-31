# S11 NSIS short-path runtime staging

The PyInstaller runtime intentionally preserves package metadata and license material, including
deep third-party license trees shipped by Torch. On Windows, `makensis` can fail to open deeply
nested source files when the absolute bundling source path approaches traditional path limits.

S11 does **not** solve this by deleting license files.

`build_s11_product_rc.ps1` instead:

1. keeps the canonical runtime under `build/s11/runtime/`;
2. copies the complete runtime to a temporary short path such as `D:\nbrt\runtime`;
3. temporarily maps that absolute source to Tauri `$RESOURCE/runtime/`;
4. runs the NSIS build;
5. restores the tracked `tauri.conf.json` byte-for-byte;
6. removes the temporary short-path copy.

The installed resource layout therefore remains unchanged:

```text
$RESOURCE/runtime/
├─ python/
└─ qdrant/
```

This workaround exists only for the Windows NSIS build input path and does not alter runtime
contents or licensing files.
