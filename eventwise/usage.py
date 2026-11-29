"""Estimated OpenAI usage.

Prices are USD per million tokens for the standard short-context rate, checked
against the model pages on 29 November 2026. Cached input is a subset of input
tokens and is priced on its own. Reasoning tokens are already included in
output tokens and are not added again. Cache-write tokens, when the API reports
them, are also a subset of input and are priced at the documented write rate.
A prompt over 272,000 tokens is not sent; the long-context multiplier is not
applied. These figures are not the OpenAI billing balance.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .db.connection import Database
from .db.repositories import utcnow
from .llm import GenerationOptions, LLMError, LLMResult, SpendingLimit
from .settings import Settings

_SECRET = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")


def prices_for(model: str, settings: Settings) -> tuple[float, float, float, float]:
    """Return (input, cached input, cache write, output) USD per million tokens.

    Unknown model names cost nothing so a test double is not billed.
    """
    name = (model or "").lower()
    if "luna" in name:
        return (settings.price_luna_input, settings.price_luna_cached,
                settings.price_luna_cache_write, settings.price_luna_output)
    if "sol" in name:
        return (settings.price_sol_input, settings.price_sol_cached,
                settings.price_sol_cache_write, settings.price_sol_output)
    return (0.0, 0.0, 0.0, 0.0)


def estimate_cost(model: str, input_tokens: int, cached_tokens: int, output_tokens: int,
                  settings: Settings, cache_write_tokens: int = 0) -> float:
    """Price one call. Cached and cache-write tokens are not also charged as fresh input."""
    fresh_rate, cached_rate, write_rate, output_rate = prices_for(model, settings)
    incoming = max(0, int(input_tokens or 0))
    cached = min(max(0, int(cached_tokens or 0)), incoming)
    written = min(max(0, int(cache_write_tokens or 0)), incoming - cached)
    fresh = incoming - cached - written
    outgoing = max(0, int(output_tokens or 0))
    cost = (fresh * fresh_rate + cached * cached_rate + written * write_rate + outgoing * output_rate) / 1_000_000
    return round(cost, 6)


def worst_case_cost(model: str, max_output_tokens: int, settings: Settings) -> float:
    """Reservation used before the call: the whole input budget at the uncached rate, plus max output."""
    return estimate_cost(model, settings.max_input_tokens, 0, max_output_tokens, settings)


def _safe_error(error: Any) -> str | None:
    if error is None:
        return None
    text = _SECRET.sub("sk-…", str(error))
    return text[:500]


class UsageBook:
    """Reserve a worst-case cost under a lock, then replace it with the measured cost."""

    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    def reserve(self, operation: str, model: str, conversation_id: int | None,
                message_id: int | None, max_output_tokens: int) -> int:
        estimate = worst_case_cost(model, max_output_tokens, self.settings)
        limit = float(self.settings.monthly_limit_usd)
        month = datetime.now(timezone.utc).strftime("%Y-%m-01T00:00:00.000Z")
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        with self.db.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", ("eventwise-api-spend",))
            conn.execute("UPDATE api_usage SET status = 'failure', estimated_cost_usd = 0, "
                         "error = 'abandoned reservation' WHERE status = 'reserved' AND created_at < ?", (cutoff,))
            row = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0) FROM api_usage "
                "WHERE created_at >= ? AND status IN ('success', 'reserved')", (month,)).fetchone()
            spent = float(row[0] or 0)
            if limit > 0 and spent + estimate > limit + 1e-9:
                raise SpendingLimit(spent, limit)
            cur = conn.execute(
                "INSERT INTO api_usage (created_at, conversation_id, message_id, operation, model, "
                "input_tokens, cached_input_tokens, output_tokens, reasoning_tokens, estimated_cost_usd, "
                "duration_ms, status) VALUES (?, ?, ?, ?, ?, 0, 0, 0, 0, ?, NULL, 'reserved')",
                (utcnow(), conversation_id, message_id, operation, model, estimate))
            return int(cur.lastrowid)

    def finish(self, reservation_id: int | None, result: LLMResult | None, status: str,
               error: Any = None, duration_ms: float | None = None) -> float:
        if reservation_id is None:
            return 0.0
        model = result.model if result is not None else None
        if status == "success" and result is not None:
            cost = estimate_cost(result.model, result.prompt_tokens or 0, result.cached_input_tokens or 0,
                                 result.completion_tokens or 0, self.settings, result.cache_write_tokens or 0)
            tokens = (result.prompt_tokens or 0, result.cached_input_tokens or 0,
                      result.cache_write_tokens or 0, result.completion_tokens or 0,
                      result.reasoning_tokens or 0)
            recorded = "success"
            error_text = None
        else:
            cost = 0.0
            tokens = (0, 0, 0, 0, 0)
            recorded = "failure"
            error_text = _safe_error(error)
        with self.db.transaction() as conn:
            if model is None:
                conn.execute(
                    "UPDATE api_usage SET input_tokens = ?, cached_input_tokens = ?, cache_write_tokens = ?, "
                    "output_tokens = ?, reasoning_tokens = ?, estimated_cost_usd = ?, duration_ms = ?, "
                    "status = ?, error = ? WHERE id = ?",
                    (*tokens, cost, duration_ms, recorded, error_text, reservation_id))
            else:
                conn.execute(
                    "UPDATE api_usage SET input_tokens = ?, cached_input_tokens = ?, cache_write_tokens = ?, "
                    "output_tokens = ?, reasoning_tokens = ?, estimated_cost_usd = ?, duration_ms = ?, "
                    "status = ?, error = ?, model = ? WHERE id = ?",
                    (*tokens, cost, duration_ms, recorded, error_text, model, reservation_id))
        return cost

    def summary(self, conversation_id: int | None = None) -> dict[str, Any]:
        month = datetime.now(timezone.utc).strftime("%Y-%m-01T00:00:00.000Z")
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0), COUNT(*) FROM api_usage "
                "WHERE created_at >= ? AND status = 'success'", (month,)).fetchone()
            month_cost, month_calls = float(row[0] or 0), int(row[1] or 0)
            conversation_cost = None
            if conversation_id is not None:
                crow = conn.execute(
                    "SELECT COALESCE(SUM(estimated_cost_usd), 0) FROM api_usage "
                    "WHERE conversation_id = ? AND status = 'success'", (conversation_id,)).fetchone()
                conversation_cost = float(crow[0] or 0)
            totals = conn.execute(
                "SELECT COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0), "
                "COALESCE(SUM(reasoning_tokens), 0), AVG(duration_ms) FROM api_usage "
                "WHERE created_at >= ? AND status = 'success'", (month,)).fetchone()
            groups = conn.execute(
                "SELECT model, operation, COUNT(*), COALESCE(SUM(input_tokens), 0), "
                "COALESCE(SUM(output_tokens), 0), COALESCE(SUM(estimated_cost_usd), 0), AVG(duration_ms) "
                "FROM api_usage WHERE created_at >= ? AND status = 'success' "
                "GROUP BY model, operation ORDER BY model, operation", (month,)).fetchall()
        models = [{
            "model": row[0], "operation": row[1], "calls": int(row[2]),
            "input_tokens": int(row[3]), "output_tokens": int(row[4]),
            "cost_usd": round(float(row[5] or 0), 6),
            "avg_duration_ms": None if row[6] is None else round(float(row[6]), 1),
        } for row in groups]
        return {
            "month": datetime.now(timezone.utc).strftime("%Y-%m"),
            "month_cost_usd": round(month_cost, 6),
            "month_limit_usd": float(self.settings.monthly_limit_usd),
            "month_calls": month_calls,
            "month_input_tokens": int(totals[0] or 0),
            "month_output_tokens": int(totals[1] or 0),
            "month_reasoning_tokens": int(totals[2] or 0),
            "avg_duration_ms": None if totals[3] is None else round(float(totals[3]), 1),
            "models": models,
            "conversation_cost_usd": None if conversation_cost is None else round(conversation_cost, 6),
            "disclaimer": "Estimated from configured token prices. This is not the OpenAI billing balance.",
        }


class TrackingProvider:
    """Count one underlying provider call and settle its reservation."""

    def __init__(self, inner: Any, book: UsageBook, operation: str, conversation_id: int | None,
                 message_id: int | None, costs: list[float]):
        self.inner = inner
        self.book = book
        self.operation = operation
        self.conversation_id = conversation_id
        self.message_id = message_id
        self.costs = costs
        self.name = getattr(inner, "name", "openai")
        self.model = inner.model

    def health(self) -> dict[str, Any]:
        return self.inner.health()

    def list_models(self) -> list[dict[str, Any]]:
        return self.inner.list_models()

    def capabilities(self, model: str | None = None) -> set[str]:
        return self.inner.capabilities(model)

    def chat(self, messages, options: GenerationOptions | None = None, model: str | None = None) -> LLMResult:
        options = options or GenerationOptions()
        reservation = self.book.reserve(self.operation, self.model, self.conversation_id, self.message_id,
                                        options.max_tokens)
        started = time.perf_counter()
        try:
            result = self.inner.chat(messages, options) if model is None else self.inner.chat(messages, options, model)
        except Exception as exc:
            self.book.finish(reservation, None, "failure", exc, (time.perf_counter() - started) * 1000)
            raise
        self.costs.append(self.book.finish(reservation, result, "success", None,
                                           (time.perf_counter() - started) * 1000))
        return result

    def stream_chat(self, messages, options: GenerationOptions | None = None, model: str | None = None):
        options = options or GenerationOptions()
        reservation = self.book.reserve(self.operation, self.model, self.conversation_id, self.message_id,
                                        options.max_tokens)
        started = time.perf_counter()
        settled = False
        try:
            stream = self.inner.stream_chat(messages, options) if model is None else self.inner.stream_chat(
                messages, options, model)
            result = None
            for item in stream:
                if isinstance(item, LLMResult):
                    result = item
                    self.costs.append(self.book.finish(
                        reservation, result, "success", None, (time.perf_counter() - started) * 1000))
                    settled = True
                yield item
            if not settled:
                self.book.finish(reservation, None, "failure", "empty response",
                                 (time.perf_counter() - started) * 1000)
                settled = True
        except Exception as exc:
            if not settled:
                self.book.finish(reservation, None, "failure", exc, (time.perf_counter() - started) * 1000)
            raise
