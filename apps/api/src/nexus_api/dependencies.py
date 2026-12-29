from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from nexus_core.action import ActionService, ToolRegistry, build_builtin_tool_registry
from nexus_core.assistant.service import AssistantService
from nexus_core.config import Settings
from nexus_core.errors import ApiError
from nexus_core.evaluation import EvaluationService
from nexus_core.knowledge.service import KnowledgeService
from nexus_core.knowledge.vector_index import QdrantVectorIndex
from nexus_core.memory.service import MemoryService
from nexus_core.model_gateway import ModelGatewayRuntime, ModelService
from nexus_core.observability import DiagnosticsService
from nexus_core.research.service import ResearchService
from nexus_core.retrieval.service import ModelGatewayQueryEmbedder, RetrievalService
from nexus_core.runtime_auth import require_runtime_token
from nexus_core.storage import StorageRuntime
from nexus_core.workspace.service import WorkspaceService
from sqlalchemy.orm import Session


def get_storage(request: Request) -> StorageRuntime:
    storage = getattr(request.app.state, "storage", None)
    if not isinstance(storage, StorageRuntime):
        raise RuntimeError("storage runtime is not initialized")
    return storage


def get_model_runtime(request: Request) -> ModelGatewayRuntime:
    runtime = getattr(request.app.state, "model_runtime", None)
    if not isinstance(runtime, ModelGatewayRuntime):
        raise RuntimeError("model gateway runtime is not initialized")
    return runtime


def require_product_runtime_token(
    request: Request,
    supplied_token: Annotated[str | None, Header(alias="X-Nexus-Runtime-Token")] = None,
) -> None:
    """Protect product APIs when they run under the Tauri-managed desktop session.

    API-only developer mode can still run without a runtime token. The packaged desktop always
    injects one, and the Rust bridge attaches it without revealing it to Vue.
    """

    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("application settings are not initialized")
    if settings.runtime_token is not None:
        try:
            require_runtime_token(settings, supplied_token)
        except HTTPException as error:
            raise ApiError(
                code="RUNTIME_AUTH_FAILED",
                message="The desktop runtime token is missing or invalid.",
                status_code=401,
            ) from error


def get_diagnostics_service(request: Request) -> DiagnosticsService:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("application settings are not initialized")
    paths = settings.app_paths()
    return DiagnosticsService(
        logs_dir=paths.logs_dir,
        diagnostics_dir=paths.diagnostics_dir,
    )


def get_session(storage: Annotated[StorageRuntime, Depends(get_storage)]) -> Iterator[Session]:
    # A short-lived Session is created per HTTP request. Services own commit/rollback boundaries;
    # this dependency only owns open/close lifecycle.
    with storage.session() as session:
        yield session


def get_workspace_service(
    session: Annotated[Session, Depends(get_session)],
) -> WorkspaceService:
    return WorkspaceService(session)


def get_knowledge_service(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
) -> KnowledgeService:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("application settings are not initialized")
    paths = settings.app_paths()
    return KnowledgeService(
        session,
        files_root=paths.files_dir,
        max_upload_bytes=settings.max_upload_bytes,
        max_backlog=settings.ingestion_max_backlog,
    )


def get_model_service(
    session: Annotated[Session, Depends(get_session)],
    runtime: Annotated[ModelGatewayRuntime, Depends(get_model_runtime)],
) -> ModelService:
    return ModelService(session, runtime)


def get_memory_service(
    session: Annotated[Session, Depends(get_session)],
    models: Annotated[ModelService, Depends(get_model_service)],
) -> MemoryService:
    return MemoryService(session, models=models)


def get_retrieval_service(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    runtime: Annotated[ModelGatewayRuntime, Depends(get_model_runtime)],
) -> RetrievalService:
    vector_index = getattr(request.app.state, "vector_index", None)
    if vector_index is not None and not isinstance(vector_index, QdrantVectorIndex):
        raise RuntimeError("retrieval vector index is not initialized correctly")
    return RetrievalService(
        session,
        embedder=ModelGatewayQueryEmbedder(session, runtime),
        vector_index=vector_index,
    )


def get_research_service(
    session: Annotated[Session, Depends(get_session)],
) -> ResearchService:
    return ResearchService(session)


def get_action_registry(request: Request) -> ToolRegistry:
    registry = getattr(request.app.state, "action_registry", None)
    if registry is None:
        registry = build_builtin_tool_registry()
        request.app.state.action_registry = registry
    if not isinstance(registry, ToolRegistry):
        raise RuntimeError("action tool registry is not initialized correctly")
    return registry


def get_action_service(
    session: Annotated[Session, Depends(get_session)],
    registry: Annotated[ToolRegistry, Depends(get_action_registry)],
) -> ActionService:
    return ActionService(session, registry=registry)


def get_evaluation_service(
    storage: Annotated[StorageRuntime, Depends(get_storage)],
    runtime: Annotated[ModelGatewayRuntime, Depends(get_model_runtime)],
) -> EvaluationService:
    return EvaluationService(
        storage=storage,
        model_runtime=runtime,
        repository_root=Path.cwd(),
    )


def get_assistant_service(
    session: Annotated[Session, Depends(get_session)],
    retrieval: Annotated[RetrievalService, Depends(get_retrieval_service)],
    models: Annotated[ModelService, Depends(get_model_service)],
    memory: Annotated[MemoryService, Depends(get_memory_service)],
) -> AssistantService:
    return AssistantService(session, retrieval=retrieval, models=models, memory=memory)


StorageDependency = Annotated[StorageRuntime, Depends(get_storage)]
WorkspaceServiceDependency = Annotated[WorkspaceService, Depends(get_workspace_service)]
ModelServiceDependency = Annotated[ModelService, Depends(get_model_service)]
KnowledgeServiceDependency = Annotated[KnowledgeService, Depends(get_knowledge_service)]
RetrievalServiceDependency = Annotated[RetrievalService, Depends(get_retrieval_service)]
MemoryServiceDependency = Annotated[MemoryService, Depends(get_memory_service)]
AssistantServiceDependency = Annotated[AssistantService, Depends(get_assistant_service)]
ResearchServiceDependency = Annotated[ResearchService, Depends(get_research_service)]
ActionRegistryDependency = Annotated[ToolRegistry, Depends(get_action_registry)]
ActionServiceDependency = Annotated[ActionService, Depends(get_action_service)]
EvaluationServiceDependency = Annotated[EvaluationService, Depends(get_evaluation_service)]

DiagnosticsServiceDependency = Annotated[DiagnosticsService, Depends(get_diagnostics_service)]
