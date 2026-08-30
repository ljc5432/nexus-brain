$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot
try {
    Write-Host "==> G10 Action evaluation contract tests"
    python -m pytest `
        tests/unit/test_action_reliability.py `
        tests/unit/test_evaluation_release_adapters.py `
        -q
    if ($LASTEXITCODE -ne 0) {
        throw "G10 Action evaluation contract tests failed with exit code $LASTEXITCODE"
    }

    Write-Host "==> G10 Action dataset contract"
    @'
import json
from pathlib import Path

root = Path.cwd()
action_path = root / "evals" / "datasets" / "action_golden_v1_1.json"
g10_path = root / "evals" / "datasets" / "g10_release_candidate_v1_1.json"

action = json.loads(action_path.read_text(encoding="utf-8"))
g10 = json.loads(g10_path.read_text(encoding="utf-8"))

assert action["version"] == "action-golden-v1.1"
reject_case = next(item for item in action["cases"] if item["case_id"] == "03_reject_replan")
assert not reject_case.get("require_approved_side_effect", False)
assert g10["dataset_id"] == "g10-release-candidate"
assert g10["version"] == "1.0.1"
for case in g10["cases"]:
    if case["adapter"] == "action_golden":
        assert case["input"]["expectation_dataset"] == "action_golden_v1_1.json"

print("Action evaluation datasets PASS")
'@ | python -
    if ($LASTEXITCODE -ne 0) {
        throw "G10 Action dataset contract check failed with exit code $LASTEXITCODE"
    }

    Write-Host "G10 ACTION EVALUATION CONTRACT CHECKS PASS"
}
finally {
    Pop-Location
}
