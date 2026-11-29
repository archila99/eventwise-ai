"""Test doubles and builders for the library platform (isolated DB and storage per test)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterator

import numpy as np

from eventwise.db import Database, apply_migrations
from eventwise.llm import ChatMessage, GenerationOptions, LLMResult
from eventwise.settings import Settings


class FakeEmbedder:
    """Deterministic bag-of-words hashing embedder (no model download)."""

    name = "fake-hash-embedder"
    dim = 64

    def __init__(self):
        self.calls = 0

    def encode(self, texts, batch_size: int = 64) -> np.ndarray:
        self.calls += 1
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                out[i, int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim] += 1.0
            norm = np.linalg.norm(out[i])
            if norm:
                out[i] /= norm
        return out


class FakeProvider:
    """Scripted chat model. ``replies`` are returned in order; the last one repeats."""

    name = "fake"

    def __init__(self, replies: list[str] | None = None, capabilities: set[str] | None = None,
                 error: Exception | None = None):
        self.replies = list(replies or ["Recursion calls itself [S1].\nSTATUS: sufficient"])
        self.caps = capabilities or {"completion"}
        self.error = error
        self.calls: list[list[ChatMessage]] = []
        self.model = "fake-model"

    def health(self):
        return {"reachable": True, "model": self.model, "model_available": True, "models": [self.model]}

    def list_models(self):
        return [{"name": self.model}]

    def capabilities(self, model=None):
        return self.caps

    def _next(self) -> str:
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

    def stream_chat(self, messages, options: GenerationOptions | None = None) -> Iterator[str | LLMResult]:
        self.calls.append(list(messages))
        if self.error:
            raise self.error
        text = self._next()
        for i in range(0, len(text), 7):
            yield text[i:i + 7]
        yield LLMResult(content=text, model=self.model, prompt_tokens=10, completion_tokens=5, done_reason="stop",
                        timings_ms={"total": 1.0})

    def chat(self, messages, options=None) -> LLMResult:
        result = None
        for item in self.stream_chat(messages, options):
            if isinstance(item, LLMResult):
                result = item
        return result


TEST_DATABASE_URL = "postgresql://eventwise:eventwise@127.0.0.1:5433/eventwise_test"


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = Settings(data_dir=tmp_path / "var", model_cache_dir=tmp_path / "models", llm_model="fake-model",
                    database_url=TEST_DATABASE_URL, extraction_timeout_s=120)
    return base.with_overrides(**overrides) if overrides else base


def make_db(settings: Settings) -> Database:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.database)
    apply_migrations(db)
    db.truncate()
    return db
