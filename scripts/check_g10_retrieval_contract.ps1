$ErrorActionPreference = "Stop"

function Invoke-Step {
    param(
        [string]$Name,
        [scriptblock]$Command
    )
    Write-Host "`n==> $Name" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
}

Invoke-Step "Retrieval metric and ranking contract" {
    python -m pytest `
      tests/unit/test_retrieval_core.py `
      tests/unit/test_evaluation_metrics.py `
      tests/unit/test_evaluation_release_adapters.py `
      tests/integration/test_retrieval_api.py `
      tests/integration/test_research_retrieval.py `
      -q
}

Write-Host "`nG10 RETRIEVAL CONTRACT CHECKS PASS" -ForegroundColor Green
