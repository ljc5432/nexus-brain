# Known Limitations — Nexus Brain 1.0.0-rc.1

## RETRIEVAL-G10-DEBT-01

- Recall@5 = 0.833333; target >= 0.85
- MRR@10 = 0.589722; target >= 0.70

Keep the frozen V1 deterministic hybrid reranker during S11. The post-S11 direction is raw-score-aware hybrid fusion using dense raw similarity plus lexical/BM25 magnitude with stable normalization.

## First-use model assets

Docling code/resources are packaged, while large model assets remain user-data/cache material. Clean-machine ingestion must verify the first-use acquisition/cache path before stable V1.

## Code signing

The RC can be built unsigned. Broad stable distribution should use an appropriate Windows code-signing process.
