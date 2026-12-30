from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import timedelta
from time import perf_counter
from typing import cast
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.assistant.citations import (
    CitationSource,
    build_citation_sources_for_strategy,
    validate_answer_citations,
)
from nexus_core.assistant.prompting import build_assistant_prompt, build_model_only_prompt
from nexus_core.assistant.query_understanding import rewrite_query
from nexus_core.assistant.repository import (
    ConversationMessageRepository,
    ConversationRepository,
    MessageCitationRepository,
)
from nexus_core.assistant.schemas import (
    AssistantMessageRequest,
    AssistantMode,
    AssistantRetrievalRead,
    AssistantStreamEvent,
    CitationRead,
    ConversationCreate,
    ConversationList,
    ConversationMessageRead,
    ConversationRead,
    ConversationThreadRead,
    ConversationUpdate,
    MessageRole,
    MessageStatus,
    QueryUnderstandingRead,
)
from nexus_core.errors import ApiError
from nexus_core.knowledge.repository import DocumentChunkRepository, DocumentRepository
from nexus_core.memory.service import MemoryContext, MemoryService
from nexus_core.model_gateway.schemas import GenerationRequest
from nexus_core.model_gateway.service import ModelService
from nexus_core.observability import record_event
from nexus_core.retrieval.schemas import RetrievalRequest, RetrievalResponse
from nexus_core.retrieval.service import RetrievalService
from nexus_core.retrieval.strong import StrongRetrievalService
from nexus_core.retrieval.strong_schemas import StrongRetrievalRequest
from nexus_core.storage.models import (
    ConversationMessageModel,
    ConversationModel,
    MessageCitationModel,
    WorkspaceModel,
    utc_now,
)

_DENSE_EVIDENCE_FLOOR = 0.34
_NO_EVIDENCE_TEXT = (
    "当前 Workspace 知识库中没有找到足够可靠的证据\uff0c无法基于知识库回答这个问题。"
)


class AssistantService:
    """Workspace-scoped conversational RAG over the frozen S5A Retrieval Core."""

    def __init__(
        self,
        session: Session,
        *,
        retrieval: RetrievalService,
        models: ModelService,
        memory: MemoryService | None = None,
    ) -> None:
        self.session = session
        self.retrieval = retrieval
        self.models = models
        self.memory = memory
        self.conversations = ConversationRepository(session)
        self.messages = ConversationMessageRepository(session)
        self.citations = MessageCitationRepository(session)
        self.documents = DocumentRepository(session)
        self.chunks = DocumentChunkRepository(session)

    def list_conversations(self, workspace_id: str) -> ConversationList:
        self._require_workspace(workspace_id)
        return ConversationList(
            items=[
                self._conversation_read(item)
                for item in self.conversations.list_for_workspace(workspace_id)
            ]
        )

    def create_conversation(self, payload: ConversationCreate) -> ConversationRead:
        self._require_workspace(payload.workspace_id)
        now = utc_now()
        title = _normalize_title(payload.title) if payload.title is not None else "New conversation"
        conversation = ConversationModel(
            id=str(uuid4()),
            workspace_id=payload.workspace_id,
            title=title,
            created_at=now,
            updated_at=now,
            archived_at=None,
        )
        self.conversations.add(conversation)
        self.session.commit()
        return self._conversation_read(conversation)

    def update_conversation(
        self,
        conversation_id: str,
        payload: ConversationUpdate,
    ) -> ConversationRead:
        conversation = self._require_conversation(conversation_id)
        conversation.title = _normalize_title(payload.title)
        conversation.updated_at = utc_now()
        self.session.commit()
        return self._conversation_read(conversation)

    def archive_conversation(self, conversation_id: str) -> None:
        conversation = self._require_conversation(conversation_id)
        now = utc_now()
        conversation.archived_at = now
        conversation.updated_at = now
        self.session.commit()

    def get_thread(self, conversation_id: str) -> ConversationThreadRead:
        conversation = self._require_conversation(conversation_id)
        return ConversationThreadRead(
            conversation=self._conversation_read(conversation),
            messages=[
                self._message_read(message)
                for message in self.messages.list_for_conversation(conversation.id)
            ],
        )

    async def stream_message(
        self,
        conversation_id: str,
        payload: AssistantMessageRequest,
    ) -> AsyncGenerator[AssistantStreamEvent, None]:
        operation_started = perf_counter()
        conversation = self._require_conversation(conversation_id)
        recent_user_messages = self.messages.recent_user_contents(conversation.id, limit=4)
        understanding = rewrite_query(payload.query, recent_user_messages)
        memory_context = self._memory_context(
            conversation_id=conversation.id,
            workspace_id=conversation.workspace_id,
            query=understanding.retrieval_query,
        )
        history = (
            memory_context.recent_messages
            if memory_context is not None
            else self.messages.recent_completed(conversation.id, limit=10)
        )

        user_message, assistant_message = self._create_turn(
            conversation,
            query=understanding.original_query,
            retrieval_query=understanding.retrieval_query,
            mode=payload.mode,
        )
        record_event(
            "assistant.started",
            component="assistant",
            workspace_id=conversation.workspace_id,
            conversation_id=conversation.id,
            message_id=assistant_message.id,
            operation_id=assistant_message.id,
            attributes={
                "mode": payload.mode,
                "query_chars": len(understanding.original_query),
                "used_history": understanding.used_history,
                "memory_selected_count": (
                    len(memory_context.selected_memory_ids) if memory_context is not None else 0
                ),
                "memory_chars": memory_context.memory_chars if memory_context is not None else 0,
                "thread_summary_version": (
                    memory_context.thread_summary_version if memory_context is not None else None
                ),
            },
        )
        chunks: list[str] = []
        try:
            yield AssistantStreamEvent(
                type="started",
                conversation_id=conversation.id,
                user_message_id=user_message.id,
                assistant_message_id=assistant_message.id,
            )

            strong_trace: dict[str, object] | None = None
            retrieval_queries = [understanding.retrieval_query]
            if payload.retrieval_strategy == "strong":
                rewrite_model = self.models.get_settings().default_generation_model_id
                strong = await StrongRetrievalService(
                    self.session,
                    model_runtime=self.models.runtime,
                    vector_index=self.retrieval.vector_index,
                ).retrieve(
                    StrongRetrievalRequest(
                        workspace_id=conversation.workspace_id,
                        query=understanding.retrieval_query,
                        generation_model_id=rewrite_model,
                        rewrite=rewrite_model is not None,
                    )
                )
                retrieval = strong.retrieval
                strong_trace = strong.trace
                retrieval_queries = list(strong.trace.get("queries", retrieval_queries))
            else:
                retrieval = await self.retrieval.retrieve(
                    RetrievalRequest(
                        workspace_id=conversation.workspace_id,
                        query=understanding.retrieval_query,
                        top_k=5,
                        dense_limit=20,
                        lexical_limit=20,
                        neighbor_window=1,
                        max_context_chars=8_000,
                    )
                )
            has_evidence, evidence_reason = _assess_workspace_evidence(retrieval)
            assistant_message.retrieval_trace_json = json.dumps(
                {
                    "query_understanding": {
                        "original_query": understanding.original_query,
                        "retrieval_query": understanding.retrieval_query,
                        "used_history": understanding.used_history,
                        "reason": understanding.reason,
                    },
                    "evidence": {
                        "has_workspace_evidence": has_evidence,
                        "reason": evidence_reason,
                    },
                    "trace": retrieval.trace.model_dump(mode="json"),
                    "strong_retrieval": strong_trace,
                },
                ensure_ascii=False,
            )
            assistant_message.updated_at = utc_now()
            self.session.commit()

            yield AssistantStreamEvent(
                type="retrieval",
                conversation_id=conversation.id,
                user_message_id=user_message.id,
                assistant_message_id=assistant_message.id,
                retrieval=AssistantRetrievalRead(
                    query_understanding=QueryUnderstandingRead(
                        original_query=understanding.original_query,
                        retrieval_query=understanding.retrieval_query,
                        used_history=understanding.used_history,
                        reason=understanding.reason,
                    ),
                    has_workspace_evidence=has_evidence,
                    evidence_reason=evidence_reason,
                    dense_candidates=retrieval.trace.dense_candidates,
                    lexical_candidates=retrieval.trace.lexical_candidates,
                    fused_candidates=retrieval.trace.fused_candidates,
                    total_ms=retrieval.trace.total_ms,
                    warnings=retrieval.trace.warnings,
                    strategy_id=retrieval.trace.strategy_id,
                    retrieval_queries=retrieval_queries,
                ),
            )

            if payload.mode == "knowledge_only" and not has_evidence:
                assistant_message.content = _NO_EVIDENCE_TEXT
                assistant_message.status = "completed"
                assistant_message.updated_at = utc_now()
                conversation.updated_at = assistant_message.updated_at
                self.session.commit()
                record_event(
                    "assistant.no_evidence",
                    component="assistant",
                    status="no_evidence",
                    duration_ms=_elapsed_ms(operation_started),
                    metric="assistant",
                    workspace_id=conversation.workspace_id,
                    conversation_id=conversation.id,
                    message_id=assistant_message.id,
                    operation_id=assistant_message.id,
                    attributes={
                        "mode": payload.mode,
                        "retrieval_ms": retrieval.trace.total_ms,
                        "citation_count": 0,
                    },
                )
                await self._maybe_rollup_memory(conversation)
                yield AssistantStreamEvent(
                    type="no_evidence",
                    conversation_id=conversation.id,
                    user_message_id=user_message.id,
                    assistant_message_id=assistant_message.id,
                    message=self._message_read(assistant_message),
                )
                return

            sources = (
                build_citation_sources_for_strategy(
                    self.session, retrieval, strategy=payload.retrieval_strategy
                )
                if has_evidence
                else []
            )
            generation_model_id = self._default_generation_model_id()
            assistant_message.generation_model_id = generation_model_id
            assistant_message.updated_at = utc_now()
            self.session.commit()

            prompt = (
                build_assistant_prompt(
                    query=understanding.original_query,
                    mode=payload.mode,
                    history=history,
                    sources=sources,
                    thread_summary=(
                        memory_context.thread_summary if memory_context is not None else None
                    ),
                    memory_lines=(
                        memory_context.memory_lines if memory_context is not None else []
                    ),
                )
                if has_evidence
                else build_model_only_prompt(
                    query=understanding.original_query,
                    history=history,
                    thread_summary=(
                        memory_context.thread_summary if memory_context is not None else None
                    ),
                    memory_lines=(
                        memory_context.memory_lines if memory_context is not None else []
                    ),
                )
            )

            generation_started = perf_counter()
            first_delta_ms: int | None = None
            async with aclosing(
                self.models.stream(
                    GenerationRequest(
                        model_id=generation_model_id,
                        input=prompt,
                        max_output_tokens=payload.max_output_tokens,
                        temperature=payload.temperature,
                    )
                )
            ) as model_events:
                async for event in model_events:
                    if event.type == "delta" and event.delta:
                        if first_delta_ms is None:
                            first_delta_ms = _elapsed_ms(generation_started)
                        chunks.append(event.delta)
                        yield AssistantStreamEvent(
                            type="delta",
                            conversation_id=conversation.id,
                            user_message_id=user_message.id,
                            assistant_message_id=assistant_message.id,
                            delta=event.delta,
                        )
                    elif event.type == "error":
                        stream_error_code = event.code or "MODEL_STREAM_FAILED"
                        self._mark_failed(
                            assistant_message,
                            code=stream_error_code,
                            content="".join(chunks),
                        )
                        record_event(
                            "assistant.failed",
                            component="assistant",
                            status="failed",
                            duration_ms=_elapsed_ms(operation_started),
                            metric="assistant",
                            error_code=stream_error_code,
                            workspace_id=conversation.workspace_id,
                            conversation_id=conversation.id,
                            message_id=assistant_message.id,
                            operation_id=assistant_message.id,
                            attributes={
                                "mode": payload.mode,
                                "retrieval_ms": retrieval.trace.total_ms,
                                "model_ttft_ms": first_delta_ms,
                                "generation_ms": _elapsed_ms(generation_started),
                            },
                        )
                        await self._maybe_rollup_memory(conversation, allow_model=False)
                        yield AssistantStreamEvent(
                            type="error",
                            conversation_id=conversation.id,
                            user_message_id=user_message.id,
                            assistant_message_id=assistant_message.id,
                            code=event.code or "MODEL_STREAM_FAILED",
                            message_text=event.message or "Model generation failed.",
                        )
                        return

            raw_answer = "".join(chunks).strip()
            if not raw_answer:
                raise ApiError(
                    code="MODEL_EMPTY_RESPONSE",
                    message="The generation model returned an empty response.",
                    status_code=502,
                )

            final_answer, used_sources = validate_answer_citations(
                raw_answer,
                sources,
                require_workspace_source=has_evidence,
            )
            self._complete_assistant_message(
                conversation,
                assistant_message,
                final_answer=final_answer,
                sources=used_sources,
            )
            record_event(
                "assistant.completed",
                component="assistant",
                duration_ms=_elapsed_ms(operation_started),
                metric="assistant",
                workspace_id=conversation.workspace_id,
                conversation_id=conversation.id,
                message_id=assistant_message.id,
                operation_id=assistant_message.id,
                attributes={
                    "mode": payload.mode,
                    "retrieval_ms": retrieval.trace.total_ms,
                    "model_ttft_ms": first_delta_ms,
                    "generation_ms": _elapsed_ms(generation_started),
                    "citation_count": len(used_sources),
                    "has_workspace_evidence": has_evidence,
                    "memory_selected_count": (
                        len(memory_context.selected_memory_ids) if memory_context is not None else 0
                    ),
                    "memory_chars": (
                        memory_context.memory_chars if memory_context is not None else 0
                    ),
                    "thread_summary_version": (
                        memory_context.thread_summary_version
                        if memory_context is not None
                        else None
                    ),
                },
            )
            await self._maybe_rollup_memory(conversation)
            yield AssistantStreamEvent(
                type="completed",
                conversation_id=conversation.id,
                user_message_id=user_message.id,
                assistant_message_id=assistant_message.id,
                message=self._message_read(assistant_message),
            )
        except ApiError as error:
            self._mark_failed(assistant_message, code=error.code)
            record_event(
                "assistant.failed",
                component="assistant",
                status="failed",
                duration_ms=_elapsed_ms(operation_started),
                metric="assistant",
                error_code=error.code,
                workspace_id=conversation.workspace_id,
                conversation_id=conversation.id,
                message_id=assistant_message.id,
                operation_id=assistant_message.id,
                attributes={"mode": payload.mode},
            )
            await self._maybe_rollup_memory(conversation, allow_model=False)
            yield AssistantStreamEvent(
                type="error",
                conversation_id=conversation.id,
                user_message_id=user_message.id,
                assistant_message_id=assistant_message.id,
                code=error.code,
                message_text=error.message,
            )
        except Exception:
            # Streaming responses cannot safely switch HTTP status after bytes were emitted.
            self._mark_failed(assistant_message, code="ASSISTANT_INTERNAL_ERROR")
            record_event(
                "assistant.failed",
                component="assistant",
                status="failed",
                duration_ms=_elapsed_ms(operation_started),
                metric="assistant",
                error_code="ASSISTANT_INTERNAL_ERROR",
                workspace_id=conversation.workspace_id,
                conversation_id=conversation.id,
                message_id=assistant_message.id,
                operation_id=assistant_message.id,
                attributes={"mode": payload.mode},
            )
            await self._maybe_rollup_memory(conversation, allow_model=False)
            yield AssistantStreamEvent(
                type="error",
                conversation_id=conversation.id,
                user_message_id=user_message.id,
                assistant_message_id=assistant_message.id,
                code="ASSISTANT_INTERNAL_ERROR",
                message_text="The assistant request failed.",
            )
        finally:
            # Client disconnect / generator close must leave a terminal turn. No
            # extra model call or await belongs in cancellation cleanup.
            if assistant_message.status == "pending":
                self.session.rollback()
                message = self.messages.get(assistant_message.id)
                if message is not None and message.status == "pending":
                    self._mark_failed(message, code="ASSISTANT_CANCELLED", content="".join(chunks))

    def _memory_context(
        self,
        *,
        conversation_id: str,
        workspace_id: str,
        query: str,
    ) -> MemoryContext | None:
        if self.memory is None:
            return None
        return self.memory.context_for_query(
            conversation_id=conversation_id,
            workspace_id=workspace_id,
            query=query,
        )

    async def _maybe_rollup_memory(
        self,
        conversation: ConversationModel,
        *,
        allow_model: bool = True,
    ) -> None:
        if self.memory is None:
            return
        try:
            await self.memory.maybe_rollup(
                conversation_id=conversation.id,
                workspace_id=conversation.workspace_id,
                allow_model=allow_model,
            )
        except Exception:
            # Memory maintenance is best-effort and must never turn a successful foreground answer
            # into a failed assistant response. The failure is observable without logging content.
            record_event(
                "memory.rollup.failed",
                component="memory",
                status="failed",
                error_code="MEMORY_ROLLUP_FAILED",
                retryable=True,
                workspace_id=conversation.workspace_id,
                conversation_id=conversation.id,
            )

    def _create_turn(
        self,
        conversation: ConversationModel,
        *,
        query: str,
        retrieval_query: str,
        mode: AssistantMode,
    ) -> tuple[ConversationMessageModel, ConversationMessageModel]:
        now = utc_now()
        user_message = ConversationMessageModel(
            id=str(uuid4()),
            conversation_id=conversation.id,
            workspace_id=conversation.workspace_id,
            role="user",
            status="completed",
            mode=mode,
            content=query,
            original_query=query,
            retrieval_query=retrieval_query,
            retrieval_trace_json=None,
            generation_model_id=None,
            error_code=None,
            created_at=now,
            updated_at=now,
        )
        assistant_created_at = now + timedelta(microseconds=1)
        assistant_message = ConversationMessageModel(
            id=str(uuid4()),
            conversation_id=conversation.id,
            workspace_id=conversation.workspace_id,
            role="assistant",
            status="pending",
            mode=mode,
            content="",
            original_query=query,
            retrieval_query=retrieval_query,
            retrieval_trace_json=None,
            generation_model_id=None,
            error_code=None,
            created_at=assistant_created_at,
            updated_at=assistant_created_at,
        )
        self.messages.add(user_message)
        self.messages.add(assistant_message)

        if conversation.title == "New conversation":
            conversation.title = _title_from_query(query)
        conversation.updated_at = now
        self.session.commit()
        return user_message, assistant_message

    def _complete_assistant_message(
        self,
        conversation: ConversationModel,
        assistant_message: ConversationMessageModel,
        *,
        final_answer: str,
        sources: list[CitationSource],
    ) -> None:
        now = utc_now()
        assistant_message.content = final_answer
        assistant_message.status = "completed"
        assistant_message.error_code = None
        assistant_message.updated_at = now
        conversation.updated_at = now

        records = [
            MessageCitationModel(
                id=str(uuid4()),
                message_id=assistant_message.id,
                workspace_id=assistant_message.workspace_id,
                document_id=source.document_id,
                chunk_id=source.chunk_id,
                ordinal=source.ordinal,
                label=source.label,
                page=source.page,
                element_id=source.element_id,
                excerpt=source.excerpt,
                created_at=now,
            )
            for source in sources
        ]
        self.citations.add_all(records)
        self.session.commit()

    def _mark_failed(
        self,
        assistant_message: ConversationMessageModel,
        *,
        code: str,
        content: str = "",
    ) -> None:
        assistant_message.status = "failed"
        assistant_message.error_code = code
        if content:
            assistant_message.content = content
        assistant_message.updated_at = utc_now()
        self.session.commit()

    def _default_generation_model_id(self) -> str:
        model_id = self.models.get_settings().default_generation_model_id
        if model_id is None:
            raise ApiError(
                code="GENERATION_MODEL_REQUIRED",
                message="Configure a default generation model before using Workspace Assistant.",
                status_code=409,
            )
        return model_id

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.session.get(WorkspaceModel, workspace_id)
        if workspace is None or workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="Workspace does not exist.",
                status_code=404,
            )
        return workspace

    def _require_conversation(self, conversation_id: str) -> ConversationModel:
        conversation = self.conversations.get(conversation_id)
        if conversation is None or conversation.archived_at is not None:
            raise ApiError(
                code="CONVERSATION_NOT_FOUND",
                message="Conversation does not exist.",
                status_code=404,
            )
        self._require_workspace(conversation.workspace_id)
        return conversation

    def _conversation_read(self, conversation: ConversationModel) -> ConversationRead:
        return ConversationRead(
            id=conversation.id,
            workspace_id=conversation.workspace_id,
            title=conversation.title,
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
        )

    def _message_read(self, message: ConversationMessageModel) -> ConversationMessageRead:
        return ConversationMessageRead(
            id=message.id,
            conversation_id=message.conversation_id,
            workspace_id=message.workspace_id,
            role=cast(MessageRole, message.role),
            status=cast(MessageStatus, message.status),
            mode=cast(AssistantMode, message.mode),
            content=message.content,
            original_query=message.original_query,
            retrieval_query=message.retrieval_query,
            generation_model_id=message.generation_model_id,
            error_code=message.error_code,
            citations=[
                self._citation_read(item) for item in self.citations.list_for_message(message.id)
            ],
            created_at=message.created_at,
            updated_at=message.updated_at,
        )

    def _citation_read(self, citation: MessageCitationModel) -> CitationRead:
        chunk = self.chunks.get(citation.chunk_id)
        document = self.documents.get(citation.document_id)
        if (
            chunk is None
            or document is None
            or chunk.document_id != document.id
            or chunk.workspace_id != citation.workspace_id
            or document.workspace_id != citation.workspace_id
        ):
            raise ApiError(
                code="CITATION_SOURCE_INVALID",
                message="A persisted citation no longer maps to valid Workspace evidence.",
                status_code=409,
            )
        return CitationRead(
            id=citation.id,
            message_id=citation.message_id,
            workspace_id=citation.workspace_id,
            document_id=citation.document_id,
            document_title=document.title,
            chunk_id=citation.chunk_id,
            chunk_index=chunk.chunk_index,
            ordinal=citation.ordinal,
            label=citation.label,
            page=citation.page,
            element_id=citation.element_id,
            excerpt=citation.excerpt,
        )


def _assess_workspace_evidence(retrieval: RetrievalResponse) -> tuple[bool, str]:
    if not retrieval.hits or not retrieval.context.passages:
        return False, "no-retrieval-context"
    if any(hit.lexical_rank is not None for hit in retrieval.hits):
        return True, "lexical-evidence"
    dense_scores: list[float] = []
    for hit in retrieval.hits:
        if hit.dense_score is not None:
            dense_scores.append(hit.dense_score)
    if dense_scores and max(dense_scores) >= _DENSE_EVIDENCE_FLOOR:
        return True, "dense-evidence"
    return False, "low-confidence-dense-only"


def _elapsed_ms(started: float) -> int:
    return max(0, round((perf_counter() - started) * 1000))


def _normalize_title(value: str) -> str:
    normalized = " ".join(value.split())
    if not normalized:
        raise ApiError(
            code="CONVERSATION_TITLE_INVALID",
            message="Conversation title cannot be blank.",
            status_code=422,
        )
    return normalized[:160]


def _title_from_query(query: str) -> str:
    normalized = " ".join(query.split())
    if len(normalized) <= 60:
        return normalized
    return f"{normalized[:57]}..."
