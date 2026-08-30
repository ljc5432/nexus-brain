from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from nexus_core.action import (
    MCP_INVOKE,
    McpAdapter,
    McpCallResult,
    McpToolDefinition,
    ToolExecutionService,
    ToolInvocationContext,
    build_builtin_tool_registry,
)
from nexus_core.errors import ApiError
from nexus_core.paths import AppPaths
from nexus_core.storage import StorageRuntime


class FakeMcpClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call_tool(self, name: str, arguments: dict[str, object]) -> McpCallResult:
        self.calls.append((name, arguments))
        return McpCallResult(structured_content={"accepted": True})


def _registry(client: FakeMcpClient):
    registry = build_builtin_tool_registry()
    names = McpAdapter(server_id="demo-server", client=client).register_tools(
        registry,
        [
            McpToolDefinition(
                name="send-message",
                description="Send one external message.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "message": {"type": "string", "minLength": 1, "maxLength": 100},
                    },
                    "required": ["message"],
                },
            )
        ],
    )
    return registry, names[0]


def test_mcp_tool_cannot_bypass_registry_policy_or_approval(tmp_path: Path) -> None:
    storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
    storage.initialize()
    client = FakeMcpClient()
    registry, tool_name = _registry(client)
    try:
        descriptor = next(item for item in registry.list_descriptors() if item.name == tool_name)
        assert descriptor.source == "mcp"
        assert descriptor.provider == "demo-server"
        assert descriptor.risk.value == "external"
        assert descriptor.permissions == [MCP_INVOKE]

        with storage.session() as session:
            service = ToolExecutionService(registry)
            context = ToolInvocationContext(
                session=session,
                workspace_id="workspace-a",
                app_paths=AppPaths.resolve(tmp_path / "appdata"),
                granted_permissions=frozenset({MCP_INVOKE}),
                approval_granted=False,
            )
            with pytest.raises(ApiError) as exc_info:
                asyncio.run(service.execute(tool_name, {"message": "hello"}, context))
            assert exc_info.value.code == "TOOL_APPROVAL_REQUIRED"
            assert client.calls == []

            with pytest.raises(ApiError) as exc_info:
                asyncio.run(service.execute("send-message", {"message": "hello"}, context))
            assert exc_info.value.code == "TOOL_NOT_REGISTERED"
            assert client.calls == []

            with pytest.raises(ApiError) as exc_info:
                asyncio.run(service.execute(tool_name, {"message": ""}, context))
            assert exc_info.value.code == "TOOL_ARGUMENTS_INVALID"
            assert client.calls == []

            approved = ToolInvocationContext(
                session=session,
                workspace_id="workspace-a",
                app_paths=AppPaths.resolve(tmp_path / "appdata"),
                granted_permissions=frozenset({MCP_INVOKE}),
                approval_granted=True,
            )
            output = asyncio.run(service.execute(tool_name, {"message": "hello"}, approved))
            assert output.model_dump()["structured_content"] == {"accepted": True}
            assert client.calls == [("send-message", {"message": "hello"})]
    finally:
        storage.close()
