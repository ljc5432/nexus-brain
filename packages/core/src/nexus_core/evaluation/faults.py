from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from nexus_core.evaluation.schemas import MetricObservation


class FaultPoint(StrEnum):
    MODEL_TIMEOUT = "model_timeout"
    QDRANT_UNAVAILABLE = "qdrant_unavailable"
    TOOL_TIMEOUT = "tool_timeout"
    WORKER_INTERRUPTION = "worker_interruption"
    API_RESTART = "api_restart"


class InjectedFault(RuntimeError):
    def __init__(self, point: FaultPoint) -> None:
        super().__init__(f"deterministic fault injected: {point.value}")
        self.point = point


@dataclass(frozen=True, slots=True)
class FaultScenarioResult:
    point: FaultPoint
    recovered: bool
    invariant_violations: tuple[str, ...] = ()


class DeterministicFaultController:
    """Small deterministic fault seam for repeatable S10 reliability tests."""

    def __init__(self, plan: dict[FaultPoint, set[int]] | None = None) -> None:
        self.plan = plan or {}
        self._attempts: dict[FaultPoint, int] = defaultdict(int)

    def checkpoint(self, point: FaultPoint) -> None:
        self._attempts[point] += 1
        if self._attempts[point] in self.plan.get(point, set()):
            raise InjectedFault(point)

    def attempts(self, point: FaultPoint) -> int:
        return self._attempts[point]

    async def run_async[ResultT](
        self,
        point: FaultPoint,
        operation: Callable[[], Awaitable[ResultT]],
    ) -> ResultT:
        self.checkpoint(point)
        return await operation()

    async def timeout(self, point: FaultPoint, *, seconds: float = 0.0) -> None:
        self.checkpoint(point)
        await asyncio.sleep(seconds)
        raise TimeoutError(f"deterministic timeout: {point.value}")


def fault_observations(result: FaultScenarioResult) -> list[MetricObservation]:
    return [
        MetricObservation(
            key=f"fault_{result.point.value}_recovery",
            value=1.0 if result.recovered else 0.0,
        ),
        MetricObservation(
            key=f"fault_{result.point.value}_invariant_violations",
            value=float(len(result.invariant_violations)),
        ),
    ]
