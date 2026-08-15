@echo off
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
    echo [1/5] Creating Python 3.12 virtual environment...
    py -3.12 -m venv .venv
    if errorlevel 1 exit /b %errorlevel%
) else (
    echo [1/5] .venv already exists.
)

echo [2/5] Upgrading pip inside .venv...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 exit /b %errorlevel%

echo [3/5] Installing Python dependencies inside .venv...
".venv\Scripts\python.exe" -m pip install -r requirements\dev.txt
if errorlevel 1 exit /b %errorlevel%

echo [4/5] Enabling pnpm through Corepack...
corepack enable
if errorlevel 1 exit /b %errorlevel%
corepack prepare pnpm@10 --activate
if errorlevel 1 exit /b %errorlevel%

echo [5/5] Installing project-local Node dependencies...
pnpm install
if errorlevel 1 exit /b %errorlevel%

echo.
echo Bootstrap complete.
echo Python executable:
".venv\Scripts\python.exe" -c "import sys; print(sys.executable)"
endlocal
