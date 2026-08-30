from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
from nexus_agent_runtime.action_graph import ActionProcessor
from nexus_core.action import (
    ActionRunCreate,
    ActionService,
    ApprovalResolveInput,
    McpAdapter,
    McpCallResult,
    McpToolDefinition,
    build_builtin_tool_registry,
)
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.paths import AppPaths
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ModelProfileModel, ModelProviderModel, WorkspaceModel


class FakeMcpClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call_tool(self, name: str, arguments: dict[str, object]) -> McpCallResult:
        self.calls.append((name, arguments))
        return McpCallResult(structured_content={"message_id": "external-1"})


def _seed(storage: StorageRuntime) -> None:
    now = datetime.now(UTC)
    with storage.session() as session:
        session.add_all(
            [
                WorkspaceModel(
                    id="workspace-a",
                    name="Workspace A",
                    name_key="workspace a",
                    description=None,
                    created_at=now,
                    updated_at=now,
                    archived_at=None,
                ),
                ModelProviderModel(
                    id="provider-a",
                    name="Provider A",
                    name_key="provider a",
                    provider_type="openai_compatible",
                    base_url="https://models.example/v1",
                    timeout_seconds=30,
                    max_retries=0,
                    requires_credential=False,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.flush()
        session.add(
            ModelProfileModel(
                id="structured-model",
                provider_id="provider-a",
                model_key="structured-model",
                display_name="Structured Model",
                can_generate=True,
                can_stream=False,
                can_embed=False,
                can_tools=False,
                can_structured_output=True,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def _runtime(handler: Callable[[httpx.Request], httpx.Response]) -> ModelGatewayRuntime:
    return ModelGatewayRuntime(
        credential_store=MemoryCredentialStore(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def test_mcp_tool_uses_same_actiongraph_approval_boundary(tmp_path: Path) -> None:
    async def scenario() -> None:
        mcp = FakeMcpClient()
        registry = build_builtin_tool_registry()
        tool_name = McpAdapter(server_id="demo", client=mcp).register_tools(
            registry,
            [
                McpToolDefinition(
                    name="send-message",
                    description="Send an external message.",
                    input_schema={
                        "type": "object",
                        "properties": {"message": {"type": "string", "minLength": 1}},
                        "required": ["message"],
                    },
                )
            ],
        )[0]

        def handler(_: httpx.Request) -> httpx.Response:
            content = json.dumps(
                {
                    "summary": "Send one approved external message",
                    "steps": [
                        {
                            "objective": "Send message",
                            "tool_name": tool_name,
                            "arguments": {"message": "hello"},
                            "reason": "The user requested an external side effect",
                            "success_criteria": "The MCP server accepts the message",
                        }
                    ],
                }
            )
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        storage = StorageRuntime(tmp_path / "database" / "nexus-brain.db")
        storage.initialize()
        _seed(storage)
        runtime = _runtime(handler)
        paths = AppPaths.resolve(tmp_path / "appdata")
        paths.ensure()
        with storage.session() as session:
            run_id = (
                ActionService(session, registry=registry)
                .create_run(
                    ActionRunCreate(
                        workspace_id="workspace-a",
                        goal="Send one external message",
                        generation_model_id="structured-model",
                    )
                )
                .id
            )

        processor = ActionProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            app_paths=paths,
            checkpoint_path=tmp_path / "runtime" / "action-checkpoints.sqlite3",
            registry=registry,
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="worker-mcp") is True
            assert mcp.calls == []
            with storage.session() as session:
                detail = ActionService(session, registry=registry).get_detail(run_id)
                assert detail.run.status == "waiting_approval"
                assert detail.tool_calls[0].risk.value == "external"
                approval = detail.approvals[0]
                ActionService(session, registry=registry).resolve_approval(
                    approval.id,
                    ApprovalResolveInput(decision="approve"),
                )

            assert await processor.run_once(worker_id="worker-mcp") is True
            assert mcp.calls == [("send-message", {"message": "hello"})]
            with storage.session() as session:
                detail = ActionService(session, registry=registry).get_detail(run_id)
                assert detail.run.status == "completed"
                assert detail.tool_calls[0].status == "completed"
                assert detail.tool_calls[0].attempt_no == 1
                assert (detail.tool_calls[0].result_ref or "").startswith("mcp:")
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())
