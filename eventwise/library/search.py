"""Hybrid retrieval over the persistent library.

Chunks and embeddings live in PostgreSQL (pgvector). ``LibraryIndex`` loads the current,
ready version of every document into the existing ``HybridRetriever`` (BM25 +
dense vectors + RRF) and reloads only when the library generation changes,
so questions never trigger document processing.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from ..config import RetrievalConfig
from ..db.repositories import DocumentRepository
from ..indexing.index import LoadedIndex
from ..indexing.units import IndexUnit
from ..retrieval.retrieve import HybridRetriever, RetrievalResponse
from ..settings import Settings

log = logging.getLogger(__name__)


@dataclass
class SearchFilters:
    document_ids: list[int] = field(default_factory=list)
    tag_ids: list[int] = field(default_factory=list)
    language: str | None = None
    kinds: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.document_ids or self.tag_ids or self.language or self.kinds)

    def to_dict(self) -> dict[str, Any]:
        return {"document_ids": self.document_ids, "tag_ids": self.tag_ids, "language": self.language,
                "kinds": self.kinds}


class LibraryIndex:
    def __init__(self, repo: DocumentRepository, settings: Settings, embedder):
        self.repo = repo
        self.settings = settings
        self.embedder = embedder
        self._lock = threading.Lock()
        self._retriever: HybridRetriever | None = None
        self._generation: int | None = None
        self.load_seconds: float | None = None
        self.documents: dict[str, dict[str, Any]] = {}

    def retriever(self) -> HybridRetriever:
        generation = self.repo.generation()
        if self._retriever is not None and generation == self._generation:
            return self._retriever
        with self._lock:
            generation = self.repo.generation()
            if self._retriever is None or generation != self._generation:
                self._retriever = self._build()
                self._generation = generation
        return self._retriever

    def _build(self) -> HybridRetriever:
        start = time.perf_counter()
        unit_dicts, blobs, docs = self.repo.search_corpus()
        units = []
        for d in unit_dicts:
            unit = IndexUnit.from_dict(d)
            info = docs.get(unit.doc_id)
            if info:
                unit.doc_name = info["title"]
            units.append(unit)
        dim = int(blobs[0].shape[0]) if blobs else (self.embedder.dim if self.embedder else 0) or 384
        vectors = np.vstack(blobs).astype(np.float32, copy=False) if blobs else np.zeros((0, dim), np.float32)
        embedders = sorted({m for info in docs.values() for m in info.get("embedders", [])})
        manifest = {
            "embedder": embedders[0] if len(embedders) == 1 else "",
            "documents": {k: {"doc_name": v["title"], "source_path": v["stored_path"], **v} for k, v in docs.items()},
        }
        problems = [] if len(embedders) <= 1 else [f"Mixed embedding models in library: {embedders}"]
        index = LoadedIndex(units=units, vectors=vectors, manifest=manifest, index_dir=self.settings.data_dir,
                            extracted_dir=self.settings.extracted_dir, problems=problems)
        retriever = HybridRetriever(index, self.embedder, RetrievalConfig())
        self.documents = docs
        self.load_seconds = time.perf_counter() - start
        log.info("library_index_loaded", extra={"event": "library_index_loaded", "units": len(units),
                                                "documents": len(docs), "seconds": round(self.load_seconds, 2)})
        return retriever

    def doc_keys(self, filters: SearchFilters) -> set[str] | None:
        """Document keys allowed by the filters (None = whole library)."""
        keys: set[str] | None = None

        def narrow(found: set[str]) -> None:
            nonlocal keys
            keys = found if keys is None else keys & found

        if filters.document_ids:
            narrow(self.repo.doc_keys_for(filters.document_ids))
        if filters.tag_ids:
            narrow(self.repo.doc_keys_for(self.repo.document_ids_for_tags(filters.tag_ids)))
        if filters.language:
            narrow(self.repo.doc_keys_with_language(filters.language))
        return keys

    def search(self, query: str, filters: SearchFilters | None = None,
               config: RetrievalConfig | None = None) -> RetrievalResponse:
        filters = filters or SearchFilters()
        retriever = self.retriever()
        keys = self.doc_keys(filters)
        return retriever.search(query, top_k=(config or retriever.config).top_k, kinds=filters.kinds or None,
                                mode="hybrid", config=config, doc_ids=keys)

    def search_many(self, queries: list[str], filters: SearchFilters | None = None,
                    config: RetrievalConfig | None = None):
        """Run the existing hybrid search for each query and fuse the lists with RRF.

        At most four queries. One query is the normal search.
        """
        filters = filters or SearchFilters()
        config = config or RetrievalConfig()
        cleaned: list[str] = []
        seen: set[str] = set()
        for query in queries:
            key = " ".join(query.split()).lower()
            if not key or key in seen:
                continue
            seen.add(key)
            cleaned.append(query.strip())
            if len(cleaned) == 4:
                break
        if len(cleaned) <= 1:
            return self.search(cleaned[0] if cleaned else "", filters, config)
        responses = [self.search(query, filters, config) for query in cleaned]
        scores: dict[str, float] = {}
        chosen = {}
        for response in responses:
            for rank, item in enumerate(response.results, start=1):
                scores[item.element_id] = scores.get(item.element_id, 0.0) + 1.0 / (config.rrf_k + rank)
                current = chosen.get(item.element_id)
                if current is None or item.score > current.score:
                    chosen[item.element_id] = item
        ordered = sorted(scores, key=lambda eid: (-scores[eid], eid))[:config.top_k]
        results = [replace(chosen[eid], rank=i, score=scores[eid]) for i, eid in enumerate(ordered, start=1)]
        warnings: list[str] = []
        for response in responses:
            for warning in response.warnings:
                if warning not in warnings and "No evidence found" not in warning:
                    warnings.append(warning)
        if not results:
            warnings.append("No evidence found for this query with the current filters")
        return RetrievalResponse(
            query=" | ".join(cleaned), mode="hybrid", results=results, filters=responses[0].filters,
            config=config.to_dict(),
            timings_ms={"queries": len(cleaned),
                        "retrieval": round(sum(r.timings_ms.get("total", 0) for r in responses), 1)},
            warnings=warnings)

    def stats(self) -> dict[str, Any]:
        r = self._retriever
        return {"loaded": r is not None, "units": len(r.units) if r else 0,
                "documents": len(self.documents), "generation": self._generation,
                "load_seconds": round(self.load_seconds, 2) if self.load_seconds else None}
