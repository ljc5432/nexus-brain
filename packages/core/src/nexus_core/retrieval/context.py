from __future__ import annotations

import json

from nexus_core.knowledge.repository import DocumentChunkRepository
from nexus_core.retrieval.schemas import ContextBundle, ContextPassage, RetrievedChunk
from nexus_core.storage.models import DocumentChunkModel


def assemble_context(
    repository: DocumentChunkRepository,
    hits: list[RetrievedChunk],
    *,
    neighbor_window: int,
    max_chars: int,
) -> ContextBundle:
    passages: list[ContextPassage] = []
    consumed: set[str] = set()
    total_chars = 0
    truncated = False

    for hit in hits:
        seed = repository.get(hit.chunk_id)
        if seed is None or seed.id in consumed:
            continue
        neighbors = repository.neighbors(
            seed.document_id,
            chunk_index=seed.chunk_index,
            window=neighbor_window,
        )
        parent_key = _metadata(seed).get("parent_key")
        selected = [
            item
            for item in neighbors
            if item.id not in consumed and _metadata(item).get("parent_key") == parent_key
        ]
        if seed not in selected:
            selected.append(seed)
            selected.sort(key=lambda item: item.chunk_index)

        text = "\n\n".join(item.text for item in selected).strip()
        if not text:
            continue
        if passages and total_chars + len(text) > max_chars:
            truncated = True
            break
        if not passages and len(text) > max_chars:
            text = text[:max_chars].rstrip()
            truncated = True

        chunk_ids = [item.id for item in selected]
        for chunk_id in chunk_ids:
            consumed.add(chunk_id)
        metadata = _metadata(seed)
        pages = sorted(
            {page for item in selected for page in _int_list(_metadata(item).get("pages"))}
        )
        sheets = list(
            dict.fromkeys(
                sheet for item in selected for sheet in _str_list(_metadata(item).get("sheets"))
            )
        )
        heading_path = _str_list(metadata.get("heading_path"))
        passages.append(
            ContextPassage(
                primary_chunk_id=seed.id,
                chunk_ids=chunk_ids,
                document_id=seed.document_id,
                pages=pages,
                sheets=sheets,
                heading_path=heading_path,
                parent_key=str(parent_key) if parent_key is not None else None,
                text=text,
                char_count=len(text),
            )
        )
        total_chars += len(text)
        if total_chars >= max_chars:
            truncated = True
            break

    return ContextBundle(passages=passages, total_chars=total_chars, truncated=truncated)


def _metadata(chunk: DocumentChunkModel) -> dict[str, object]:
    try:
        payload = json.loads(chunk.metadata_json or "{}")
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, (str, int, float))]


def _int_list(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    return [int(item) for item in value if isinstance(item, int)]
