@echo off
setlocal
cd /d "%~dp0.."

if "%~1"=="" (
    echo Usage: scripts\dev-api.cmd PORT
    exit /b 2
)

set "PY=.venv\Scripts\python.exe"
set "PYTHONPATH=%CD%\apps\api\src;%CD%\packages\core\src;%CD%\packages\agent_runtime\src"

if not exist "%PY%" (
    echo ERROR: .venv does not exist. Run scripts\bootstrap.cmd first.
    exit /b 1
)

"%PY%" -m uvicorn nexus_api.main:app --reload --host 127.0.0.1 --port %~1
