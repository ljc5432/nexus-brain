from __future__ import annotations

import json
import re
from dataclasses import dataclass
from time import perf_counter
from typing import cast
from uuid import uuid4

from sqlalchemy.orm import Session

from nexus_core.errors import ApiError
from nexus_core.memory.prompting import build_rollup_prompt
from nexus_core.memory.repository import (
    MemoryCandidateRepository,
    MemoryConversationRepository,
    MemoryRepository,
    ThreadSummaryRepository,
)
from nexus_core.memory.schemas import (
    MemoryCandidateConfirm,
    MemoryCandidateRead,
    MemoryCandidateReject,
    MemoryCandidateStatus,
    MemoryOverviewRead,
    MemoryRead,
    MemoryScopeType,
    MemoryType,
    MemoryUpdate,
    RollupCandidate,
    RollupOutput,
    ThreadSummaryRead,
)
from nexus_core.model_gateway.schemas import GenerationRequest
from nexus_core.model_gateway.service import ModelService
from nexus_core.observability import record_event
from nexus_core.storage.models import (
    ConversationMessageModel,
    ConversationModel,
    MemoryCandidateModel,
    MemoryModel,
    ThreadSummaryModel,
    WorkspaceModel,
    utc_now,
)

ROLLUP_TURN_INTERVAL = 5
MAX_RECENT_MESSAGES = ROLLUP_TURN_INTERVAL * 2
MAX_MEMORY_ITEMS = 6
MAX_MEMORY_CHARS = 1800
MAX_THREAD_SUMMARY_CHARS = 3000
_MIN_CANDIDATE_CONFIDENCE = 0.75


@dataclass(frozen=True, slots=True)
class MemoryContext:
    thread_summary: str | None
    thread_summary_version: int | None
    recent_messages: list[ConversationMessageModel]
    memory_lines: list[str]
    selected_memory_ids: list[str]
    memory_chars: int


class MemoryService:
    """Local-first adaptive memory with explicit confirmation and five-turn rollups.

    Long-term memory is intentionally not Workspace evidence. Only confirmed memories are eligible
    for prompt injection; candidates remain inert until the user accepts them in Memory UI.
    """

    def __init__(self, session: Session, *, models: ModelService) -> None:
        self.session = session
        self.models = models
        self.summaries = ThreadSummaryRepository(session)
        self.candidates = MemoryCandidateRepository(session)
        self.memories = MemoryRepository(session)
        self.conversation_messages = MemoryConversationRepository(session)

    def overview(self, workspace_id: str) -> MemoryOverviewRead:
        self._require_workspace(workspace_id)
        return MemoryOverviewRead(
            workspace_id=workspace_id,
            rollup_turn_interval=ROLLUP_TURN_INTERVAL,
            memories=[
                self._memory_read(item) for item in self.memories.list_visible_active(workspace_id)
            ],
            pending_candidates=[
                self._candidate_read(item)
                for item in self.candidates.list_pending_for_workspace(workspace_id)
            ],
            recent_thread_summaries=[
                self._summary_read(item)
                for item in self.summaries.list_for_workspace(workspace_id, limit=10)
            ],
        )

    def context_for_query(
        self,
        *,
        conversation_id: str,
        workspace_id: str,
        query: str,
    ) -> MemoryContext:
        self._require_workspace(workspace_id)
        conversation = self.session.get(ConversationModel, conversation_id)
        if conversation is None or conversation.workspace_id != workspace_id:
            raise ApiError(
                code="CONVERSATION_NOT_FOUND",
                message="Conversation does not exist in the current Workspace.",
                status_code=404,
            )

        summary = self.summaries.get_for_conversation(conversation_id)
        recent = self._recent_after_summary(conversation_id, summary)

        started = perf_counter()
        visible = self.memories.list_visible_active(workspace_id)
        ranked = sorted(
            ((self._memory_score(query, item), item) for item in visible),
            key=lambda pair: (-pair[0], pair[1].updated_at, pair[1].id),
        )
        selected: list[MemoryModel] = []
        memory_lines: list[str] = []
        total_chars = 0
        for score, memory in ranked:
            if score < 0.08:
                continue
            line = self._memory_prompt_line(memory)
            if len(selected) >= MAX_MEMORY_ITEMS or total_chars + len(line) > MAX_MEMORY_CHARS:
                continue
            selected.append(memory)
            memory_lines.append(line)
            total_chars += len(line)

        if selected:
            now = utc_now()
            for memory in selected:
                memory.last_used_at = now
            self.session.commit()

        record_event(
            "memory.retrieval.completed",
            component="memory",
            duration_ms=_elapsed_ms(started),
            metric="memory.retrieval",
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            attributes={
                "visible_count": len(visible),
                "selected_count": len(selected),
                "memory_chars": total_chars,
                "thread_summary_present": summary is not None,
                "thread_summary_version": summary.version if summary is not None else None,
                "recent_message_count": len(recent),
            },
        )
        return MemoryContext(
            thread_summary=(
                summary.summary[:MAX_THREAD_SUMMARY_CHARS] if summary is not None else None
            ),
            thread_summary_version=(summary.version if summary is not None else None),
            recent_messages=recent,
            memory_lines=memory_lines,
            selected_memory_ids=[item.id for item in selected],
            memory_chars=total_chars,
        )

    async def maybe_rollup(
        self,
        *,
        conversation_id: str,
        workspace_id: str,
        allow_model: bool = True,
    ) -> None:
        """Catch up every complete five-user-turn window.

        The boundary is based on completed USER messages rather than successful assistant replies.
        This guarantees that a provider disconnect on turn five cannot permanently block summary
        progress. The previous summary is always merged into the next window.
        """

        conversation = self.session.get(ConversationModel, conversation_id)
        if (
            conversation is None
            or conversation.workspace_id != workspace_id
            or conversation.archived_at is not None
        ):
            return

        # Normally there is only one pending window. The loop intentionally catches up if a prior
        # maintenance call was skipped or the client disconnected after a terminal event.
        for _ in range(8):
            summary = self.summaries.get_for_conversation(conversation_id)
            after_created_at = None
            if summary is not None:
                covered = self.conversation_messages.get_message(summary.covered_until_message_id)
                if covered is not None:
                    after_created_at = covered.created_at

            unsummarized = self.conversation_messages.completed_messages(
                conversation_id,
                after_created_at=after_created_at,
            )
            user_positions = [
                index for index, message in enumerate(unsummarized) if message.role == "user"
            ]
            if len(user_positions) < ROLLUP_TURN_INTERVAL:
                return

            fifth_user_index = user_positions[ROLLUP_TURN_INTERVAL - 1]
            if len(user_positions) > ROLLUP_TURN_INTERVAL:
                next_user_index = user_positions[ROLLUP_TURN_INTERVAL]
                end_index = next_user_index - 1
            else:
                end_index = len(unsummarized) - 1
            end_index = max(end_index, fifth_user_index)
            window = unsummarized[: end_index + 1]
            if not window:
                return

            await self._rollup_window(
                conversation_id=conversation_id,
                workspace_id=workspace_id,
                summary=summary,
                window=window,
                allow_model=allow_model,
            )

    async def _rollup_window(
        self,
        *,
        conversation_id: str,
        workspace_id: str,
        summary: ThreadSummaryModel | None,
        window: list[ConversationMessageModel],
        allow_model: bool,
    ) -> None:
        started = perf_counter()
        previous_summary = summary.summary if summary is not None else None
        output: RollupOutput
        used_model = False
        model_id = self.models.get_settings().default_generation_model_id
        if allow_model and model_id is not None:
            try:
                generation = await self.models.generate(
                    GenerationRequest(
                        model_id=model_id,
                        input=build_rollup_prompt(
                            previous_summary=previous_summary,
                            messages=window,
                        ),
                        max_output_tokens=1200,
                        temperature=0.0,
                    )
                )
                output = _parse_rollup_output(generation.text)
                used_model = True
            except Exception:
                output = RollupOutput(
                    summary=_fallback_summary(previous_summary, window),
                    candidates=_fallback_candidates(window),
                )
                record_event(
                    "memory.rollup.model_fallback",
                    component="memory",
                    status="degraded",
                    error_code="MEMORY_ROLLUP_MODEL_FALLBACK",
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    attributes={
                        "turn_interval": ROLLUP_TURN_INTERVAL,
                        "fallback_candidate_count": len(output.candidates),
                    },
                )
        else:
            output = RollupOutput(
                summary=_fallback_summary(previous_summary, window),
                candidates=_fallback_candidates(window),
            )

        # A conservative USER-only extractor supplements model proposals so obvious explicit
        # preferences/goals/decisions cannot be lost merely because the rollup model omitted them.
        # Every proposal remains pending and inert until the user explicitly confirms it.
        fallback_candidates = _fallback_candidates(window)
        proposed_candidates = _merge_rollup_candidates(output.candidates, fallback_candidates)

        now = utc_now()
        covered_until = window[-1]
        previous_turns = summary.covered_turn_count if summary is not None else 0
        if summary is None:
            summary = ThreadSummaryModel(
                id=str(uuid4()),
                conversation_id=conversation_id,
                workspace_id=workspace_id,
                summary=output.summary[:MAX_THREAD_SUMMARY_CHARS],
                covered_until_message_id=covered_until.id,
                covered_turn_count=previous_turns + ROLLUP_TURN_INTERVAL,
                version=1,
                created_at=now,
                updated_at=now,
            )
            self.summaries.add(summary)
        else:
            summary.summary = output.summary[:MAX_THREAD_SUMMARY_CHARS]
            summary.covered_until_message_id = covered_until.id
            summary.covered_turn_count = previous_turns + ROLLUP_TURN_INTERVAL
            summary.version += 1
            summary.updated_at = now

        created_candidates = 0
        for proposed in proposed_candidates:
            if proposed.confidence < _MIN_CANDIDATE_CONFIDENCE:
                continue
            normalized = _normalize_memory(proposed.content)
            if not normalized:
                continue
            scope_id = workspace_id if proposed.scope_type == "workspace" else None
            if (
                self.candidates.pending_duplicate(
                    workspace_id=workspace_id,
                    normalized_content=normalized,
                    scope_type=proposed.scope_type,
                    scope_id=scope_id,
                )
                is not None
            ):
                continue
            if (
                self.memories.active_duplicate(
                    workspace_id=workspace_id,
                    normalized_content=normalized,
                    scope_type=proposed.scope_type,
                    scope_id=scope_id,
                )
                is not None
            ):
                continue
            self.candidates.add(
                MemoryCandidateModel(
                    id=str(uuid4()),
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    source_message_id=covered_until.id,
                    memory_type=proposed.memory_type,
                    scope_type=proposed.scope_type,
                    scope_id=scope_id,
                    content=" ".join(proposed.content.split()),
                    normalized_content=normalized,
                    confidence=proposed.confidence,
                    reason=" ".join(proposed.reason.split()),
                    status="pending",
                    confirmed_memory_id=None,
                    created_at=now,
                    reviewed_at=None,
                )
            )
            created_candidates += 1

        self.session.commit()
        record_event(
            "thread_summary.updated",
            component="memory",
            duration_ms=_elapsed_ms(started),
            metric="memory.rollup",
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            attributes={
                "turn_interval": ROLLUP_TURN_INTERVAL,
                "covered_turn_count": summary.covered_turn_count,
                "summary_version": summary.version,
                "candidate_count": created_candidates,
                "model_used": used_model,
                "fallback_candidate_count": len(fallback_candidates),
            },
        )

    def confirm_candidate(
        self,
        candidate_id: str,
        payload: MemoryCandidateConfirm,
    ) -> MemoryRead:
        candidate = self._require_pending_candidate(candidate_id, payload.workspace_id)
        now = utc_now()
        content = " ".join((payload.content or candidate.content).split())
        memory_type = payload.memory_type or cast(MemoryType, candidate.memory_type)
        scope_type = payload.scope_type or cast(MemoryScopeType, candidate.scope_type)
        scope_id = payload.workspace_id if scope_type == "workspace" else None
        normalized = _normalize_memory(content)
        duplicate = self.memories.active_duplicate(
            workspace_id=payload.workspace_id,
            normalized_content=normalized,
            scope_type=scope_type,
            scope_id=scope_id,
        )
        if duplicate is None:
            duplicate = MemoryModel(
                id=str(uuid4()),
                memory_type=memory_type,
                scope_type=scope_type,
                scope_id=scope_id,
                content=content,
                normalized_content=normalized,
                source_conversation_id=candidate.conversation_id,
                source_message_id=candidate.source_message_id,
                confidence=1.0,
                confirmed_at=now,
                created_at=now,
                updated_at=now,
                last_used_at=None,
                supersedes_id=None,
                superseded_by=None,
                deleted_at=None,
            )
            self.memories.add(duplicate)
            # Flush the new memory before the candidate FK points at it. SQLite enforces the FK
            # immediately and SQLAlchemy has no relationship edge here to infer ordering.
            self.session.flush()

        candidate.status = "confirmed"
        candidate.confirmed_memory_id = duplicate.id
        candidate.reviewed_at = now
        self.session.commit()
        record_event(
            "memory.candidate.confirmed",
            component="memory",
            workspace_id=payload.workspace_id,
            conversation_id=candidate.conversation_id,
            attributes={"memory_type": memory_type, "scope_type": scope_type},
        )
        return self._memory_read(duplicate)

    def reject_candidate(
        self,
        candidate_id: str,
        payload: MemoryCandidateReject,
    ) -> None:
        candidate = self._require_pending_candidate(candidate_id, payload.workspace_id)
        candidate.status = "rejected"
        candidate.reviewed_at = utc_now()
        self.session.commit()
        record_event(
            "memory.candidate.rejected",
            component="memory",
            workspace_id=payload.workspace_id,
            conversation_id=candidate.conversation_id,
        )

    def update_memory(self, memory_id: str, payload: MemoryUpdate) -> MemoryRead:
        current = self._require_visible_memory(memory_id, payload.workspace_id)
        now = utc_now()
        content = " ".join((payload.content or current.content).split())
        memory_type = payload.memory_type or cast(MemoryType, current.memory_type)
        scope_type = payload.scope_type or cast(MemoryScopeType, current.scope_type)
        scope_id = payload.workspace_id if scope_type == "workspace" else None
        replacement = MemoryModel(
            id=str(uuid4()),
            memory_type=memory_type,
            scope_type=scope_type,
            scope_id=scope_id,
            content=content,
            normalized_content=_normalize_memory(content),
            source_conversation_id=current.source_conversation_id,
            source_message_id=current.source_message_id,
            confidence=1.0,
            confirmed_at=now,
            created_at=now,
            updated_at=now,
            last_used_at=None,
            supersedes_id=current.id,
            superseded_by=None,
            deleted_at=None,
        )
        self.memories.add(replacement)
        self.session.flush()
        current.superseded_by = replacement.id
        current.updated_at = now
        self.session.commit()
        record_event(
            "memory.superseded",
            component="memory",
            workspace_id=payload.workspace_id,
            attributes={"memory_type": memory_type, "scope_type": scope_type},
        )
        return self._memory_read(replacement)

    def delete_memory(self, memory_id: str, *, workspace_id: str) -> None:
        memory = self._require_visible_memory(memory_id, workspace_id)
        memory.deleted_at = utc_now()
        memory.updated_at = memory.deleted_at
        self.session.commit()
        record_event(
            "memory.deleted",
            component="memory",
            workspace_id=workspace_id,
            attributes={"memory_type": memory.memory_type, "scope_type": memory.scope_type},
        )

    def _recent_after_summary(
        self,
        conversation_id: str,
        summary: ThreadSummaryModel | None,
    ) -> list[ConversationMessageModel]:
        after_created_at = None
        if summary is not None:
            covered = self.conversation_messages.get_message(summary.covered_until_message_id)
            if covered is not None:
                after_created_at = covered.created_at
        items = self.conversation_messages.completed_messages(
            conversation_id,
            after_created_at=after_created_at,
        )
        return items[-MAX_RECENT_MESSAGES:]

    def _memory_score(self, query: str, memory: MemoryModel) -> float:
        query_norm = _normalize_memory(query)
        memory_norm = memory.normalized_content
        similarity = _trigram_jaccard(query_norm, memory_norm)
        base = 0.0
        if memory.memory_type == "preference" and memory.scope_type == "user_global":
            base = 0.18
        elif memory.memory_type == "preference":
            base = 0.12
        elif memory.memory_type == "working_context" and memory.scope_type == "workspace":
            base = 0.10
        elif memory.scope_type == "workspace":
            base = 0.04
        return min(1.0, base + similarity * 0.82)

    @staticmethod
    def _memory_prompt_line(memory: MemoryModel) -> str:
        scope = "global" if memory.scope_type == "user_global" else "workspace"
        return f"- [{memory.memory_type}/{scope}] {memory.content}"

    def _require_workspace(self, workspace_id: str) -> WorkspaceModel:
        workspace = self.session.get(WorkspaceModel, workspace_id)
        if workspace is None or workspace.archived_at is not None:
            raise ApiError(
                code="WORKSPACE_NOT_FOUND",
                message="Workspace does not exist.",
                status_code=404,
            )
        return workspace

    def _require_pending_candidate(
        self,
        candidate_id: str,
        workspace_id: str,
    ) -> MemoryCandidateModel:
        self._require_workspace(workspace_id)
        candidate = self.candidates.get(candidate_id)
        if candidate is None or candidate.workspace_id != workspace_id:
            raise ApiError(
                code="MEMORY_CANDIDATE_NOT_FOUND",
                message="Memory candidate does not exist in the current Workspace.",
                status_code=404,
            )
        if candidate.status != "pending":
            raise ApiError(
                code="MEMORY_CANDIDATE_ALREADY_REVIEWED",
                message="Memory candidate has already been reviewed.",
                status_code=409,
            )
        return candidate

    def _require_visible_memory(self, memory_id: str, workspace_id: str) -> MemoryModel:
        self._require_workspace(workspace_id)
        memory = self.memories.get(memory_id)
        visible = memory is not None and (
            memory.scope_type == "user_global"
            or (memory.scope_type == "workspace" and memory.scope_id == workspace_id)
        )
        if (
            not visible
            or memory is None
            or memory.deleted_at is not None
            or memory.superseded_by is not None
        ):
            raise ApiError(
                code="MEMORY_NOT_FOUND",
                message="Memory does not exist in the current scope.",
                status_code=404,
            )
        return memory

    @staticmethod
    def _candidate_read(candidate: MemoryCandidateModel) -> MemoryCandidateRead:
        return MemoryCandidateRead(
            id=candidate.id,
            workspace_id=candidate.workspace_id,
            conversation_id=candidate.conversation_id,
            source_message_id=candidate.source_message_id,
            memory_type=cast(MemoryType, candidate.memory_type),
            scope_type=cast(MemoryScopeType, candidate.scope_type),
            content=candidate.content,
            confidence=candidate.confidence,
            reason=candidate.reason,
            status=cast(MemoryCandidateStatus, candidate.status),
            confirmed_memory_id=candidate.confirmed_memory_id,
            created_at=candidate.created_at,
            reviewed_at=candidate.reviewed_at,
        )

    @staticmethod
    def _memory_read(memory: MemoryModel) -> MemoryRead:
        return MemoryRead(
            id=memory.id,
            memory_type=cast(MemoryType, memory.memory_type),
            scope_type=cast(MemoryScopeType, memory.scope_type),
            scope_id=memory.scope_id,
            content=memory.content,
            source_conversation_id=memory.source_conversation_id,
            source_message_id=memory.source_message_id,
            confidence=memory.confidence,
            confirmed_at=memory.confirmed_at,
            created_at=memory.created_at,
            updated_at=memory.updated_at,
            last_used_at=memory.last_used_at,
            supersedes_id=memory.supersedes_id,
            superseded_by=memory.superseded_by,
        )

    @staticmethod
    def _summary_read(summary: ThreadSummaryModel) -> ThreadSummaryRead:
        return ThreadSummaryRead(
            id=summary.id,
            conversation_id=summary.conversation_id,
            workspace_id=summary.workspace_id,
            summary=summary.summary,
            covered_until_message_id=summary.covered_until_message_id,
            covered_turn_count=summary.covered_turn_count,
            version=summary.version,
            created_at=summary.created_at,
            updated_at=summary.updated_at,
        )


def _normalize_memory(value: str) -> str:
    return " ".join(value.casefold().split())


def _trigrams(value: str) -> set[str]:
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) < 3:
        return {compact} if compact else set()
    return {compact[index : index + 3] for index in range(len(compact) - 2)}


def _trigram_jaccard(left: str, right: str) -> float:
    left_parts = _trigrams(left)
    right_parts = _trigrams(right)
    if not left_parts or not right_parts:
        return 0.0
    union = left_parts | right_parts
    return len(left_parts & right_parts) / len(union) if union else 0.0


def _merge_rollup_candidates(
    primary: list[RollupCandidate],
    fallback: list[RollupCandidate],
) -> list[RollupCandidate]:
    merged: list[RollupCandidate] = []
    for candidate in [*primary, *fallback]:
        normalized = _normalize_memory(candidate.content)
        if any(
            _trigram_jaccard(normalized, _normalize_memory(existing.content)) >= 0.72
            for existing in merged
        ):
            continue
        merged.append(candidate)
        if len(merged) >= 4:
            break
    return merged


def _fallback_candidates(messages: list[ConversationMessageModel]) -> list[RollupCandidate]:
    """Conservatively recover explicit USER-authored memory when the model is unavailable."""

    candidates: list[RollupCandidate] = []
    seen: set[str] = set()
    for message in messages:
        if message.role != "user":
            continue
        content = " ".join(message.content.split())
        normalized = _normalize_memory(content)
        if not normalized or normalized in seen:
            continue
        memory_type = _explicit_memory_type(normalized)
        if memory_type is None:
            continue
        scope_type: MemoryScopeType = (
            "user_global"
            if memory_type in {"preference", "goal"} and _looks_cross_workspace(normalized)
            else "workspace"
        )
        candidates.append(
            RollupCandidate(
                memory_type=memory_type,
                scope_type=scope_type,
                content=content[:800],
                confidence=0.78,
                reason=(
                    "Conservative local fallback from an explicit user-authored statement; "
                    "confirmation is still required."
                ),
            )
        )
        seen.add(normalized)
        if len(candidates) >= 4:
            break
    return candidates


def _explicit_memory_type(value: str) -> MemoryType | None:
    preference_cues = (
        "我偏好",
        "我的偏好",
        "我习惯",
        "长期偏好",
        "统一使用",
        "统一采用",
        "以后使用",
        "以后都",
        "不要使用",
        "不使用",
        "i prefer",
        "my preference",
        "always use",
        "do not use",
    )
    goal_cues = (
        "我的目标",
        "目标是",
        "长期目标",
        "计划完成",
        "计划做",
        "goal is",
        "my goal",
        "plan to",
    )
    decision_cues = (
        "我们决定",
        "已经决定",
        "决定采用",
        "确定采用",
        "最终选择",
        "不再使用",
        "we decided",
        "decision is",
    )
    working_context_cues = (
        "当前项目",
        "当前阶段",
        "目前项目",
        "现在正在",
        "current project",
        "current stage",
        "working on",
    )
    if any(cue in value for cue in preference_cues):
        return "preference"
    if any(cue in value for cue in goal_cues):
        return "goal"
    if any(cue in value for cue in decision_cues):
        return "decision"
    if any(cue in value for cue in working_context_cues):
        return "working_context"
    return None


def _looks_cross_workspace(value: str) -> bool:
    cues = (
        "长期",
        "个人偏好",
        "以后都",
        "所有项目",
        "所有 python",
        "全局",
        "cross-workspace",
        "all projects",
        "always",
    )
    return any(cue in value for cue in cues)


def _parse_rollup_output(value: str) -> RollupOutput:
    cleaned = value.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("rollup response did not contain a JSON object")
    payload = json.loads(cleaned[start : end + 1])
    return RollupOutput.model_validate(payload)


def _fallback_summary(
    previous_summary: str | None,
    messages: list[ConversationMessageModel],
) -> str:
    previous = " ".join((previous_summary or "").split())[:1800]
    parts = [previous] if previous else []
    for message in messages:
        content = " ".join(message.content.split())
        if not content:
            continue
        label = "User" if message.role == "user" else "Assistant"
        parts.append(f"{label}: {content[:180]}")
    combined = "\n".join(parts)
    return combined[:MAX_THREAD_SUMMARY_CHARS] or "Conversation summary unavailable."


def _elapsed_ms(started: float) -> int:
    return max(0, round((perf_counter() - started) * 1000))
