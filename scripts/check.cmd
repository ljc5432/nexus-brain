@echo off
setlocal
cd /d "%~dp0.."

set "PY=.venv\Scripts\python.exe"

if not exist "%PY%" (
    echo ERROR: .venv does not exist. Run scripts\bootstrap.cmd first.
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
call :step "web typecheck" pnpm web:typecheck || exit /b 1
call :step "web build" pnpm web:build || exit /b 1
call :step "desktop cargo check" pnpm desktop:check || exit /b 1

echo.
echo ==========================
echo G0 FOUNDATION PASS
echo ==========================
exit /b 0

:step
echo.
echo ==^> %~1
shift
%*
exit /b %errorlevel%
