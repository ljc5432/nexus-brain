from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from nexus_agent_runtime.research_graph import ResearchProcessor
from nexus_agent_runtime.research_graph.runtime import ResearchGraphRuntime
from nexus_agent_runtime.research_graph.state import ResearchState
from nexus_core.errors import ApiError
from nexus_core.model_gateway.credentials import MemoryCredentialStore
from nexus_core.model_gateway.runtime import ModelGatewayRuntime
from nexus_core.research.schemas import ResearchRunCreate, ResearchScopeOutput
from nexus_core.research.service import ResearchService
from nexus_core.storage import StorageRuntime
from nexus_core.storage.models import ResearchRunModel, ResearchStepModel
from sqlalchemy import select
from test_research_planning_worker import _seed


def _scope() -> ResearchScopeOutput:
    return ResearchScopeOutput(
        goal="评估跨域冷启动异常检测的两周试点,交付可执行比较计划和条件性决策。",
        constraints=[
            "只使用给定资料;没有业务实测,不得将论文排名或构造输入写成已实现收益。",
            "单张24GB GPU,最多两周;运营每天最多复核100个告警。",
        ],
        success_criteria=[
            "区分源域预训练、目标重训或微调、正常推理上下文,解释无现成权重时的可行性。",
            "比较传播、残差、伪正常与伪异常锚点和统计距离计分,不将训练free误作计算free。",
            "给出首选和条件性替代,处理30个正常参考及属性维度不一致,明确不支持的承诺。",
            "设计按整域留出的对照、正常参考污染与伪锚点失真压力;目标测试标签不得用于选参。",
            "定义端到端耗时、峰值内存、Top100复核分母、漂移及停止降级条件,给出两周阶段。",
        ],
        given_facts=[
            "3个新业务域每天各导入一张静态属性图,每图20万节点、200万条边。",
            "各域最多确认30个正常样本,没有可靠异常训练标签和现成预训练权重。",
            "各域属性维度不完全一致,可离线预处理,尚无本域基准结果。",
            "规模、预算和期限均为构造需求,不能声称已有业务效果。",
        ],
        assumptions=[
            "正常参考的代表性及污染程度需要通过留出和敏感性实验验证。",
            "伪锚点的亲和排序可能受异常占比和多模式正常分布影响。",
        ],
        unknowns=[
            "可用源域数据、预训练权重获取及许可尚需核实。",
            "端到端资源、复核收益、跨天阈值稳定性尚未测量。",
        ],
    )


def test_v2_complex_scope_reaches_real_graph_decomposition_without_truncated_fallback(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        storage = StorageRuntime(tmp_path / "scope.db")
        storage.initialize()
        _seed(storage)
        expected = _scope()
        content = expected.model_dump_json()
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            system = body["messages"][0]["content"]
            if "research_scope" in system:
                calls.append("scope")
                # Simulate a provider with a valid six-field scope longer than the old
                # 900-token allowance; do not silently return a full body below its cap.
                full = body["max_tokens"] >= 1600
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {"content": content if full else content[:450]},
                                "finish_reason": "stop" if full else "length",
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 100,
                            "completion_tokens": 1600 if full else body["max_tokens"],
                        },
                    },
                )
            calls.append("decompose")
            prompt = body["messages"][-1]["content"]
            scoped = json.loads(prompt.split("Validated scope JSON:\n")[1].split("\n\n")[0])
            assert ResearchScopeOutput.model_validate(scoped) == expected
            output = {
                "sub_questions": [
                    {
                        "question": "ARC与FreeGAD如何支持各项约束?",
                        "purpose": "提取候选机制、假设及资源证据,供工程计划使用。",
                        "retrieval_query": "ARC FreeGAD pretraining context anchor resource",
                        "criterion_ids": [item["criterion_id"] for item in expected.criteria],
                        "expected_output": "有来源的机制与边界,以及逐项证据缺口。",
                    }
                ]
            }
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(output)}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 100},
                },
            )

        runtime = ModelGatewayRuntime(
            credential_store=MemoryCredentialStore(),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        with storage.session() as session:
            run_id = (
                ResearchService(session)
                .create_run(
                    ResearchRunCreate(
                        workspace_id="workspace-a",
                        conversation_id="conversation-a",
                        query="研究ARC与FreeGAD的跨域冷启动试点,保留给定事实、假设和未知。",
                        generation_model_id="structured-model",
                        contract_version=2,
                    )
                )
                .id
            )
        processor = ResearchProcessor(
            storage=storage,
            model_runtime=runtime,
            vector_index=None,
            checkpoint_path=tmp_path / "scope-checkpoint.db",
        )
        try:
            await processor.start()
            assert await processor.run_once(worker_id="scope-limit-test")
            assert calls == ["scope", "decompose"]
            with storage.session() as session:
                run = session.get(ResearchRunModel, run_id)
                assert run is not None and run.current_step == "planning.ready"
                assert ResearchScopeOutput.model_validate_json(run.scope_json or "{}") == expected
                steps = list(session.scalars(select(ResearchStepModel)))
                assert all(
                    not json.loads(step.metadata_json or "{}").get("fallback") for step in steps
                )
            # The same persisted scope survives graph reconstruction and a legacy checkpoint
            # projection; state fields cannot replace the richer V2 artifact.
            graph = ResearchGraphRuntime(
                storage=storage,
                model_runtime=runtime,
                vector_index=None,
                checkpoint_path=tmp_path / "unused.db",
            )
            restored = graph._scope_from_state(
                run_id,
                ResearchState(goal="Stale checkpoint", success_criteria=["Old criterion"]),
            )
            assert restored == expected
        finally:
            await processor.close()
            await runtime.close()
            storage.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("contract_version", [1, 2])
def test_scope_state_compatibility_requires_durable_v2_artifact(
    tmp_path: Path, contract_version: int
) -> None:
    storage = StorageRuntime(tmp_path / "state.db")
    storage.initialize()
    _seed(storage)
    runtime = ModelGatewayRuntime(credential_store=MemoryCredentialStore())
    with storage.session() as session:
        run_id = (
            ResearchService(session)
            .create_run(
                ResearchRunCreate(
                    workspace_id="workspace-a",
                    conversation_id="conversation-a",
                    query="Scope restoration compatibility",
                    generation_model_id="structured-model",
                    contract_version=contract_version,
                )
            )
            .id
        )
    graph = ResearchGraphRuntime(
        storage=storage,
        model_runtime=runtime,
        vector_index=None,
        checkpoint_path=tmp_path / "unused.db",
    )
    state = ResearchState(goal="Legacy goal", success_criteria=["Legacy criterion"])
    try:
        if contract_version == 1:
            assert graph._scope_from_state(run_id, state).goal == "Legacy goal"
        else:
            with pytest.raises(ApiError) as caught:
                graph._scope_from_state(run_id, state)
            assert caught.value.code == "RESEARCH_SCOPE_MISSING"
    finally:
        asyncio.run(runtime.close())
        storage.close()
