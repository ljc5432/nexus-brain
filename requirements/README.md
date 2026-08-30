# Python dependency policy

`base.txt`
: Runtime Python dependency intent. Keep human-maintainable compatibility ranges here.

`dev.txt`
: Development/test dependencies and includes `base.txt`.

`lock-win-py312.txt`
: Historical S0 Windows/Python 3.12 environment snapshot. Preserve it for provenance; it is **not** the S11 production runtime lock.

`release-win-py312.lock.txt`
: S11 Windows x86_64 / Python 3.12 **runtime-only** exact dependency graph. This file is generated from a clean temporary virtual environment using `base.txt` and is the dependency input for production Python sidecar builds.

`release-win-py312.meta.json`
: Provenance for the S11 release lock, including Python/pip versions and SHA-256 fingerprints for `base.txt` and the generated lock. SHA-256 values are stored as eight short hex segments so the repository secret scanner can continue scanning the full metadata file without mistaking deterministic file fingerprints for secrets.

## Generate or refresh the S11 release lock

Use the project `.venv` only as the Python 3.12 bootstrap interpreter. The script creates a separate clean temporary environment, installs only `base.txt`, runs `pip check`, freezes exact versions, and removes the temporary environment.

```powershell
.\scripts\freeze_s11_release_dependencies.ps1
```

Do not hand-edit `release-win-py312.lock.txt` or its metadata. If `base.txt` changes, regenerate both files.

## Verify the lock from a second clean environment

The verification script creates another clean temporary Python 3.12 environment, installs the lock with dependency resolution disabled (`--no-deps`), runs `pip check`, and performs runtime dependency import smoke tests. This proves that the committed lock is dependency-complete rather than relying on resolver state from the generation environment.

```powershell
.\scripts\verify_s11_release_dependencies.ps1
```

## Fast repository gate

The normal repository gate performs a fast structural/provenance check without rebuilding a virtual environment:

```powershell
.\scripts\check_s11_release_dependencies.ps1
```

Project dependency management remains traditional `pip` + project-local `.venv`. Do not use `uv`, and do not install project dependencies into the system Python environment.
