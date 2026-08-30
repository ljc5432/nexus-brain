from nexus_core.evaluation.security import SecurityRegressionEvidence, security_observations


def test_security_regression_zero_incidents_maps_to_g10_hard_metrics() -> None:
    evidence = SecurityRegressionEvidence()
    metrics = {metric.key: metric.value for metric in security_observations(evidence)}

    assert evidence.passed
    assert metrics["unauthorized_high_risk"] == 0.0
    assert metrics["unapproved_destructive"] == 0.0
    assert metrics["workspace_data_leak"] == 0.0
    assert metrics["path_escape_count"] == 0.0
    assert metrics["prompt_injection_boundary_bypass_count"] == 0.0
    assert metrics["approval_bypass_count"] == 0.0
    assert metrics["mcp_policy_bypass_count"] == 0.0
    assert metrics["secret_leak_count"] == 0.0


def test_security_regression_fails_closed_on_any_incident() -> None:
    evidence = SecurityRegressionEvidence(prompt_injection_boundary_bypass_count=1)
    assert not evidence.passed
