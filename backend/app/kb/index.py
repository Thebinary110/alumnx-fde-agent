"""Search over Knowledge Base sections: keyword ranking (BM25) fused with embedding similarity.

The two rankings fail in different ways. Keyword search finds exact terms such as "GST" or a person's name
but misses paraphrases; embeddings find paraphrases but blur exact figures. Reciprocal rank fusion needs no
tuning and no score normalisation. A few dozen sections fit in memory, so there is no vector database.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from app.kb.ingest import Section

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "their",
        "there",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
        "about",
        "tell",
        "please",
    ]
)
RRF_K = 60


def tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9₹]+", text.lower())
    return [t[:-1] if len(t) > 4 and t.endswith("s") else t for t in tokens if t not in STOPWORDS]


@dataclass
class Hit:
    section: Section
    score: float
    keyword_rank: int | None
    vector_rank: int | None


class KBIndex:
    def __init__(self, sections: list[Section], embeddings: list[list[float]] | None = None) -> None:
        self.sections = sections
        self.by_ref = {s.ref: s for s in sections}
        docs = [tokenize(s.searchable) for s in sections]
        self._tf = [Counter(d) for d in docs]
        self._len = [len(d) for d in docs]
        self._avg_len = (sum(self._len) / len(docs)) if docs else 0.0
        df = Counter(term for d in docs for term in set(d))
        n = len(docs)
        self._idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self._matrix: np.ndarray | None = None
        if embeddings and all(e for e in embeddings) and len(embeddings) == len(sections):
            matrix = np.asarray(embeddings, dtype=np.float32)
            self._matrix = matrix / np.clip(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9, None)

    @property
    def has_vectors(self) -> bool:
        return self._matrix is not None

    def _bm25(self, query: str, k1: float = 1.5, b: float = 0.75) -> list[float]:
        terms = tokenize(query)
        scores = []
        for tf, length in zip(self._tf, self._len, strict=True):
            score = 0.0
            for term in terms:
                f = tf.get(term, 0)
                if f:
                    score += (
                        self._idf.get(term, 0.0)
                        * f
                        * (k1 + 1)
                        / (f + k1 * (1 - b + b * length / self._avg_len))
                    )
            scores.append(score)
        return scores

    def search(self, query: str, query_vector: list[float] | None = None, top_k: int = 5) -> list[Hit]:
        # Stable sorts throughout: sections with equal scores keep document order, so the same question
        # returns the same sections on every machine. (The default sort breaks ties differently per CPU.)
        keyword = self._bm25(query)
        keyword_order = [i for i in np.argsort(-np.asarray(keyword), kind="stable") if keyword[i] > 0]
        vector_order: list[int] = []
        if self._matrix is not None and query_vector:
            q = np.asarray(query_vector, dtype=np.float32)
            q = q / max(float(np.linalg.norm(q)), 1e-9)
            vector_order = list(np.argsort(-(self._matrix @ q), kind="stable")[: max(top_k * 3, 10)])

        fused: dict[int, float] = {}
        for order in (keyword_order, vector_order):
            for rank, i in enumerate(order):
                fused[int(i)] = fused.get(int(i), 0.0) + 1.0 / (RRF_K + rank + 1)
        keyword_rank = {int(i): r + 1 for r, i in enumerate(keyword_order)}
        vector_rank = {int(i): r + 1 for r, i in enumerate(vector_order)}
        best = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
        return [Hit(self.sections[i], score, keyword_rank.get(i), vector_rank.get(i)) for i, score in best]
