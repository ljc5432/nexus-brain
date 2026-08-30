import asyncio

import pytest
from nexus_core.evaluation.faults import (
    DeterministicFaultController,
    FaultPoint,
    FaultScenarioResult,
    InjectedFault,
    fault_observations,
)


def test_fault_controller_injects_only_planned_attempt() -> None:
    controller = DeterministicFaultController({FaultPoint.WORKER_INTERRUPTION: {1}})

    with pytest.raises(InjectedFault):
        controller.checkpoint(FaultPoint.WORKER_INTERRUPTION)

    controller.checkpoint(FaultPoint.WORKER_INTERRUPTION)
    assert controller.attempts(FaultPoint.WORKER_INTERRUPTION) == 2


def test_fault_controller_wraps_async_operation_after_recovery() -> None:
    controller = DeterministicFaultController({FaultPoint.MODEL_TIMEOUT: {1}})

    async def operation() -> str:
        return "ok"

    with pytest.raises(InjectedFault):
        asyncio.run(controller.run_async(FaultPoint.MODEL_TIMEOUT, operation))
    assert asyncio.run(controller.run_async(FaultPoint.MODEL_TIMEOUT, operation)) == "ok"

    values = {
        metric.key: metric.value
        for metric in fault_observations(
            FaultScenarioResult(point=FaultPoint.MODEL_TIMEOUT, recovered=True)
        )
    }
    assert values["fault_model_timeout_recovery"] == 1.0
    assert values["fault_model_timeout_invariant_violations"] == 0.0
