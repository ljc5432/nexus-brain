# S5A Retrieval Golden Queries

Use this directory for small, synthetic or sanitized retrieval benchmarks committed to Git.
Do not copy private `test_docs/` source files here.

A benchmark case may identify relevance either by stable `chunk_id` values or by `document_id`.
Chunk-level labels are preferred when available.

The S5A gate target is **Recall@5 >= 0.85**. Once the target is reached, freeze G5A instead of
continuing to tune retrieval indefinitely.
