@echo off
setlocal
cd /d "%~dp0.."

set "PY=.venv\Scripts\python.exe"
set "QDRANT=vendor\qdrant\1.19.0\qdrant.exe"

if not exist "%PY%" (
    echo ERROR: .venv does not exist. Run scripts\bootstrap.cmd first.
    exit /b 1
)
if not exist "%QDRANT%" (
    echo ERROR: Qdrant runtime missing. Run scripts\bootstrap-runtime.ps1 first.
    exit /b 1
)

call :step "Python environment" "%PY%" -c "import sys; assert '.venv' in sys.executable; print(sys.executable)" || exit /b 1
call :step "pip dependency check" "%PY%" -m pip check || exit /b 1
call :step "Ruff lint" "%PY%" -m ruff check . || exit /b 1
call :step "Ruff format" "%PY%" -m ruff format --check . || exit /b 1
call :step "mypy" "%PY%" -m mypy || exit /b 1
call :step "pytest" "%PY%" -m pytest || exit /b 1
call :step "repository hygiene" "%PY%" scripts\repo_hygiene.py || exit /b 1
call :step "secret scan" "%PY%" scripts\check_secrets.py || exit /b 1
call :step "web typecheck" corepack pnpm --dir apps/web run typecheck || exit /b 1
call :step "web build" corepack pnpm --dir apps/web run build || exit /b 1
call :step "desktop cargo check" corepack pnpm --dir apps/desktop run check || exit /b 1
call :step "desktop cargo tests" corepack pnpm --dir apps/desktop run test || exit /b 1
call :step "Qdrant version" "%QDRANT%" --version || exit /b 1

echo.
echo ==========================
echo G3 AUTOMATED CHECKS PASS
echo ==========================
echo Manual gate: verify provider/model persistence, secure credentials, generation/streaming, Workspace regression, and child-process cleanup.
exit /b 0

:step
echo.
echo ==^> %~1
shift
%*
exit /b %errorlevel%
