param(
    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 65535)]
    [int]$Port
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw ".venv missing. Run scripts\bootstrap.cmd first." }

$env:PYTHONPATH = "$Root\apps\api\src;$Root\apps\worker\src;$Root\packages\core\src;$Root\packages\agent_runtime\src"
$env:NEXUS_WORKER_PORT = "$Port"
& $Python -m nexus_worker.server
