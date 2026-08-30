from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from nexus_core.action import (
    ToolContract,
    ToolExecutionService,
    ToolIdempotencyMode,
    ToolInvocationContext,
    ToolRegistry,
    ToolRisk,
)
from nexus_core.errors import ApiError
from nexus_core.paths import AppPaths
from nexus_core.storage import StorageRuntime
from pydantic import BaseModel, Field


class InputModel(BaseModel):
    value: int = Field(ge=1)


class OutputModel(BaseModel):
    value: int


class EchoTool:
    async def invoke(self, payload: BaseModel, context: ToolInvocationContext) -> BaseModel:
        del context
        args = InputModel.model_validate(payload.model_dump(mode="python"))
        return OutputModel(value=args.value)


def _contract(*, risk: ToolRisk = ToolRisk.READ) -> ToolContract:
    return ToolContract(
        name="test.echo",
        description="Echo one validated value.",
        input_model=InputModel,
        output_model=OutputModel,
        risk=risk,
        permissions=frozenset({"test:run"}),
        timeout_seconds=5,
        idempotency=ToolIdempotencyMode.READ_ONLY,
        handler=EchoTool(),
    )


def test_registry_is_authoritative_and_exports_json_schemas() -> None:
    registry = ToolRegistry()
    registry.register(_contract())

    descriptor = registry.list_descriptors()[0]
    assert descriptor.name == "test.echo"
    assert descriptor.risk == ToolRisk.READ
    assert descriptor.input_schema["properties"]["value"]["minimum"] == 1
    assert "value" in descriptor.output_schema["properties"]

    with pytest.raises(ValueError):
        registry.register(_contract())

    with pytest.raises(ApiError) as exc_info:
        registry.require("shell.exec")
    assert exc_info.value.code == "TOOL_NOT_REGISTERED"


def test_registered_input_is_strictly_validated_before_execution(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    try:
        registry = ToolRegistry()
        registry.register(_contract())
        with storage.session() as session:
            context = ToolInvocationContext(
                session=session,
                workspace_id="workspace-a",
                app_paths=tmp_path_paths(tmp_path),
                granted_permissions=frozenset({"test:run"}),
            )
            service = ToolExecutionService(registry)
            with pytest.raises(ApiError) as exc_info:
                asyncio.run(service.execute("test.echo", {"value": 0}, context))
            assert exc_info.value.code == "TOOL_ARGUMENTS_INVALID"

            with pytest.raises(ApiError) as exc_info:
                asyncio.run(service.execute("test.echo", {"value": 1, "unexpected": 2}, context))
            assert exc_info.value.code == "TOOL_ARGUMENTS_INVALID"
            assert exc_info.value.details == {
                "tool_name": "test.echo",
                "unknown_fields": ["unexpected"],
            }
    finally:
        storage.close()


def tmp_path_paths(tmp_path: Path) -> AppPaths:
    return AppPaths.resolve(tmp_path / "appdata")
