"""Rank fusion and result diversity."""

from collections import Counter
from collections.abc import Hashable, Sequence
from typing import Protocol


class HasDocument(Protocol):
    @property
    def document_id(self) -> Hashable: ...


def reciprocal_rank_fusion[K: Hashable](
    rankings: Sequence[Sequence[K]], k: int = 60, weights: Sequence[float] | None = None
) -> list[tuple[K, float]]:
    """RRF (Cormack et al., 2009): score(d) = sum_i w_i / (k + rank_i(d)), rank from 1.

    Uses only ranks, never raw scores, so cosine similarities and BM25 scores (which live on
    completely different scales) combine without any normalisation or tuning."""
    weights = weights or [1.0] * len(rankings)
    scores: dict[K, float] = {}
    for ranking, w in zip(rankings, weights, strict=True):
        for rank, key in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + w / (k + rank)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)


def cap_per_document[T: HasDocument](items: Sequence[T], max_per_doc: int) -> list[T]:
    """Keep at most `max_per_doc` chunks per document, preserving order, so a single long
    runbook can't occupy the whole top-k."""
    if max_per_doc <= 0:
        return list(items)
    seen: Counter[Hashable] = Counter()
    out = []
    for item in items:
        if seen[item.document_id] < max_per_doc:
            out.append(item)
            seen[item.document_id] += 1
    return out
