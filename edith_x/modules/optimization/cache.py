"""M8 — L0 Semantic & Exact-Match Cache Engine with Inverted Index & Two-Tier L1/L2 Sync."""
from __future__ import annotations

import hashlib
import math
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Protocol

from edith_x.core.interfaces import CacheResult


def _normalize(text: str) -> str:
    """Normalize text for consistent hashing and tokenization."""
    lowered = text.lower().strip()
    return re.sub(r"[^\w\s]", "", lowered)


def _tokenize(text: str) -> list[str]:
    """Tokenize into words and character n-grams for semantic matching."""
    norm = _normalize(text)
    words = norm.split()
    tokens = list(words)
    # Add bigrams
    for i in range(len(words) - 1):
        tokens.append(f"{words[i]}_{words[i+1]}")
    # Add character 3-grams for typo and inflection tolerance
    for w in words:
        if len(w) >= 3:
            for i in range(len(w) - 2):
                tokens.append(w[i:i+3])
    return tokens


def _compute_vector(tokens: list[str]) -> dict[str, float]:
    """Compute normalized term-frequency vector."""
    tf: dict[str, float] = {}
    for t in tokens:
        tf[t] = tf.get(t, 0.0) + 1.0
    norm = math.sqrt(sum(v * v for v in tf.values()))
    if norm > 0:
        for k in tf:
            tf[k] /= norm
    return tf


def _cosine_similarity(vec1: dict[str, float], vec2: dict[str, float]) -> float:
    """Compute cosine similarity between two sparse normalized vectors."""
    if len(vec1) > len(vec2):
        vec1, vec2 = vec2, vec1
    dot = 0.0
    for k, v1 in vec1.items():
        if k in vec2:
            dot += v1 * vec2[k]
    return min(max(dot, 0.0), 1.0)


_NEGATION_TOKENS = {
    "not", "no", "never", "without", "except", "none", "neither", "nor",
    "cannot", "cant", "dont", "wont", "isnt", "arent", "wasnt", "werent",
}

_DIRECTION_PAIRS = [
    ({"to"}, {"from"}),
    ({"into"}, {"out", "out of"}),
    ({"increase", "increasing", "increased"}, {"decrease", "decreasing", "decreased"}),
    ({"buy", "buying"}, {"sell", "selling"}),
    ({"deposit", "depositing"}, {"withdraw", "withdrawing"}),
    ({"import", "importing"}, {"export", "exporting"}),
]


def _extract_numerical_tokens(text: str) -> set[str]:
    """Extract normalized numbers, percentages, years, currencies, quarters."""
    found = set()
    for q, y in re.findall(r"\bq([1-4])\s*(\d{2,4})\b", text.lower()):
        found.add(f"q{q}_{y}")
    for num in re.findall(r"\$?\b\d+(?:\.\d+)?%?\b", text.lower()):
        found.add(num)
    return found


def _extract_entity_tokens(text: str) -> set[str]:
    """Extract capitalized entity tokens and proper names from text."""
    words = text.split()
    entities = set()
    for i, w in enumerate(words):
        clean_w = re.sub(r"[^\w]", "", w)
        if not clean_w:
            continue
        if (i > 0 and clean_w[0].isupper()) or (clean_w.isupper() and len(clean_w) >= 2):
            entities.add(clean_w.lower())
    return entities


def _has_divergent_intent(q1: str, q2: str) -> bool:
    """Detect grammatical polarity flips, directionality, numerical, or entity differences."""
    words1 = set(re.findall(r"\b\w+\b", q1.lower()))
    words2 = set(re.findall(r"\b\w+\b", q2.lower()))

    # 1. Negation mismatch
    neg1 = bool(words1 & _NEGATION_TOKENS)
    neg2 = bool(words2 & _NEGATION_TOKENS)
    if neg1 != neg2:
        return True

    # 2. Directional / antonym pair divergence
    for set_a, set_b in _DIRECTION_PAIRS:
        has_a1, has_b1 = bool(words1 & set_a), bool(words1 & set_b)
        has_a2, has_b2 = bool(words2 & set_a), bool(words2 & set_b)
        if (has_a1 and has_b2) or (has_b1 and has_a2):
            return True

    # 3. Numerical / Date / Year / Quarter discrepancy
    nums1 = _extract_numerical_tokens(q1)
    nums2 = _extract_numerical_tokens(q2)
    if nums1 != nums2:
        return True

    # 4. Entity discrepancy
    ents1 = _extract_entity_tokens(q1)
    ents2 = _extract_entity_tokens(q2)
    if ents1 != ents2:
        return True

    return False


@dataclass
class CacheEntry:
    query: str
    response: str
    cost_saved: float
    org_id: str = "default"
    user_role: str = "default"
    acl_scope: str = "public"  # "public", "role_restricted", "user_private"
    user_id: str | None = None
    doc_ids: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    expires_at: float | None = None
    vector: dict[str, float] = field(default_factory=dict)
    hits: int = 0


class L2DistributedStore(Protocol):
    """Protocol for external distributed cache backends (e.g., Redis, Valkey, Memcached)."""

    async def get_exact(self, key_hash: str) -> CacheEntry | None:
        ...

    async def set_exact(self, key_hash: str, entry: CacheEntry) -> None:
        ...


class InMemoryL2Store:
    """In-memory mock/adapter for L2 distributed storage."""

    def __init__(self) -> None:
        self._store: dict[str, CacheEntry] = {}

    async def get_exact(self, key_hash: str) -> CacheEntry | None:
        return self._store.get(key_hash)

    async def set_exact(self, key_hash: str, entry: CacheEntry) -> None:
        self._store[key_hash] = entry


class SemanticCache:
    """Two-tier cache: L1 in-memory sub-millisecond LRU + L2 distributed adapter

    powered by an inverted candidate index for sub-millisecond vector similarity.
    """

    def __init__(
        self,
        similarity_threshold: float = 0.90,
        max_entries: int = 10000,
        default_ttl_seconds: float = 86400.0,  # 24 hours
        l2_backend: L2DistributedStore | None = None,
        exact_only: bool = False,
    ) -> None:
        self.similarity_threshold = similarity_threshold
        self.max_entries = max_entries
        self.default_ttl = default_ttl_seconds
        self._l2_backend = l2_backend
        self._exact_only = exact_only

        # L1 LRU storage: normalized_hash -> CacheEntry
        self._exact_cache: OrderedDict[str, CacheEntry] = OrderedDict()
        # Inverted index for O(k) candidate pruning: token -> set[entry_hash]
        self._inverted_index: dict[str, set[str]] = {}

    def _hash_query(
        self,
        query: str,
        org_id: str = "default",
        user_role: str = "default",
        acl_scope: str = "public",
        user_id: str | None = None,
    ) -> str:
        if acl_scope == "public":
            norm = f"{org_id}:public:{_normalize(query)}"
        elif acl_scope == "user_private" and user_id:
            norm = f"{org_id}:user:{user_id}:{_normalize(query)}"
        else:
            norm = f"{org_id}:role:{user_role}:{_normalize(query)}"
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    async def get(
        self,
        query: str,
        org_id: str = "default",
        user_role: str = "default",
        user_id: str | None = None,
    ) -> CacheResult:
        now = time.time()
        possible_hashes = [
            self._hash_query(query, org_id=org_id, acl_scope="public"),
            self._hash_query(query, org_id=org_id, user_role=user_role, acl_scope="role_restricted"),
        ]
        if user_id:
            possible_hashes.append(self._hash_query(query, org_id=org_id, user_id=user_id, acl_scope="user_private"))

        for q_hash in possible_hashes:
            if q_hash in self._exact_cache:
                entry = self._exact_cache[q_hash]
                if entry.expires_at is None or entry.expires_at > now:
                    if entry.acl_scope == "role_restricted" and entry.user_role != user_role:
                        continue
                    if entry.acl_scope == "user_private" and entry.user_id != user_id:
                        continue
                    self._exact_cache.move_to_end(q_hash)
                    entry.hits += 1
                    return CacheResult(
                        hit=True,
                        response=entry.response,
                        saved_cost_usd=entry.cost_saved,
                        similarity=1.0,
                    )
                else:
                    self._remove_entry(q_hash)

        if self._l2_backend:
            for q_hash in possible_hashes:
                l2_entry = await self._l2_backend.get_exact(q_hash)
                if l2_entry and (l2_entry.expires_at is None or l2_entry.expires_at > now):
                    if l2_entry.acl_scope == "role_restricted" and l2_entry.user_role != user_role:
                        continue
                    if l2_entry.acl_scope == "user_private" and l2_entry.user_id != user_id:
                        continue
                    self._insert_l1(q_hash, l2_entry)
                    l2_entry.hits += 1
                    return CacheResult(
                        hit=True,
                        response=l2_entry.response,
                        saved_cost_usd=l2_entry.cost_saved,
                        similarity=1.0,
                    )

        if self._exact_only:
            return CacheResult(hit=False)

        # 2. Semantic Similarity Path with Inverted Index Candidate Pruning
        q_tokens = _tokenize(query)
        if not q_tokens:
            return CacheResult(hit=False, response="", saved_cost_usd=0.0)

        q_vector = _compute_vector(q_tokens)

        # Fast candidate gathering: only inspect entries sharing at least 1 token
        candidate_hashes: set[str] = set()
        for token in q_vector.keys():
            if token in self._inverted_index:
                candidate_hashes.update(self._inverted_index[token])

        if not candidate_hashes:
            return CacheResult(hit=False, response="", saved_cost_usd=0.0, similarity=0.0)

        best_score = 0.0
        best_miss_score = 0.0
        best_entry: CacheEntry | None = None

        for c_hash in candidate_hashes:
            entry = self._exact_cache.get(c_hash)
            if not entry:
                continue
            if entry.org_id != org_id:
                continue
            if entry.acl_scope == "role_restricted" and entry.user_role != user_role:
                continue
            if entry.acl_scope == "user_private" and entry.user_id != user_id:
                continue
            if entry.expires_at is not None and entry.expires_at <= now:
                continue
            sim = _cosine_similarity(q_vector, entry.vector)
            if sim < self.similarity_threshold:
                if sim > best_miss_score:
                    best_miss_score = sim
                continue
            if sim <= best_score:
                continue
            if _has_divergent_intent(query, entry.query):
                continue
            best_score = sim
            best_entry = entry

        if best_entry and best_score >= self.similarity_threshold:
            best_entry.hits += 1
            return CacheResult(
                hit=True,
                response=best_entry.response,
                saved_cost_usd=best_entry.cost_saved,
                similarity=best_score,
            )

        return CacheResult(hit=False, response="", saved_cost_usd=0.0, similarity=max(best_score, best_miss_score))

    def _remove_entry(self, q_hash: str) -> None:
        entry = self._exact_cache.pop(q_hash, None)
        if entry:
            for token in entry.vector.keys():
                if token in self._inverted_index:
                    self._inverted_index[token].discard(q_hash)
                    if not self._inverted_index[token]:
                        del self._inverted_index[token]

    def _insert_l1(self, q_hash: str, entry: CacheEntry) -> None:
        if len(self._exact_cache) >= self.max_entries:
            oldest_hash, _ = self._exact_cache.popitem(last=False)
            self._remove_entry(oldest_hash)

        self._exact_cache[q_hash] = entry
        for token in entry.vector.keys():
            self._inverted_index.setdefault(token, set()).add(q_hash)

    async def set(
        self,
        query: str,
        response: str,
        cost_saved: float = 0.0,
        ttl_seconds: float | None = None,
        org_id: str = "default",
        user_role: str = "default",
        acl_scope: str = "public",
        user_id: str | None = None,
        doc_ids: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> None:
        if not query.strip() or not response.strip():
            return

        now = time.time()
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl
        expires_at = (now + ttl) if ttl > 0 else None

        q_hash = self._hash_query(
            query,
            org_id=org_id,
            user_role=user_role,
            acl_scope=acl_scope,
            user_id=user_id,
        )
        tokens = _tokenize(query)
        vector = _compute_vector(tokens)

        entry = CacheEntry(
            query=query,
            response=response,
            cost_saved=cost_saved,
            org_id=org_id,
            user_role=user_role,
            acl_scope=acl_scope,
            user_id=user_id,
            doc_ids=list(doc_ids or []),
            tags=list(tags or []),
            created_at=now,
            expires_at=expires_at,
            vector=vector,
        )

        self._insert_l1(q_hash, entry)

        if self._l2_backend:
            await self._l2_backend.set_exact(q_hash, entry)

    def invalidate_by_document(self, doc_id: str) -> int:
        """Purge all cache entries associated with a specific document ID."""
        to_delete = [
            h for h, entry in list(self._exact_cache.items())
            if doc_id in entry.doc_ids
        ]
        for h in to_delete:
            self._remove_entry(h)
        return len(to_delete)

    def invalidate_by_tag(self, tag: str) -> int:
        """Purge cache entries matching a category tag."""
        to_delete = [
            h for h, entry in list(self._exact_cache.items())
            if tag in entry.tags
        ]
        for h in to_delete:
            self._remove_entry(h)
        return len(to_delete)

    def invalidate_by_user(self, user_id: str) -> int:
        """Purge cache entries belonging to a user (GDPR Article 17 Erasure)."""
        to_delete = [
            h for h, entry in list(self._exact_cache.items())
            if entry.user_id == user_id or f"user:{user_id}" in entry.tags
        ]
        for h in to_delete:
            self._remove_entry(h)
        return len(to_delete)
