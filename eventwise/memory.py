"""Conversation memory, kept apart from the document library.

Books are evidence. Earlier messages are context: the original rows stay in
PostgreSQL, a short summary covers what no longer fits, and older turns are
searched only inside the current conversation.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .code_analysis import identifiers_from_code
from .indexing.embeddings import cosine_scores
from .retrieval.retrieve import KeywordIndex, reciprocal_rank_fusion, top_indices

log = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3.2
CODE_CHARS = 8000
TUTOR_CHARS = 900
_MARKER = re.compile(r"\[(?:\s*S\d+\s*[,;]?)+\]")
_STATUS = re.compile(
    r"^[ \t>*_`]*STATUS\s*:\s*\**\s*(sufficient|partial|insufficient)\b.*$",
    re.IGNORECASE | re.MULTILINE)
_FOLLOWUP = re.compile(
    r"\b(?:it|its|that|this|those|these|they|them|above|previous|earlier|returned|"
    r"instead|original)\b|\bgoing back\b|\bgo back\b",
    re.IGNORECASE)


def should_rewrite(question: str, history: list[dict[str, Any]]) -> bool:
    """True when the question depends on earlier turns. A long standalone question does not."""
    if not history:
        return False
    text = question or ""
    if _FOLLOWUP.search(text):
        return True
    return len(text.split()) <= 12


def _tokens(text: str) -> int:
    return int(len(text or "") / CHARS_PER_TOKEN) + (1 if text else 0)


def tutor_excerpt(text: str, limit: int = TUTOR_CHARS) -> str:
    """Tutor text with citation markers removed. It is context, not a source."""
    cleaned = _STATUS.sub("", _MARKER.sub("", text or "")).strip()
    if len(cleaned) > limit:
        return cleaned[:limit] + " …"
    return cleaned


def user_turn_text(turn: dict[str, Any]) -> str:
    text = turn.get("question") or ""
    code = turn.get("code")
    if not code:
        return text
    lang = turn.get("language") or ""
    body = code if len(code) <= CODE_CHARS else code[:CODE_CHARS] + "\n…(truncated)"
    return f"{text}\n\nSubmitted code:\n```{lang}\n{body}\n```"


def turn_search_text(turn: dict[str, Any]) -> str:
    """Question, code and a short answer excerpt. The answer is a clue, not evidence."""
    parts = [turn.get("question") or ""]
    if turn.get("code"):
        parts.append(turn["code"][:CODE_CHARS])
    names = _terms(turn)
    if names:
        parts.append(" ".join(names))
    excerpt = tutor_excerpt(turn.get("answer") or "", 400)
    if excerpt:
        parts.append(excerpt)
    return "\n".join(parts)


def _terms(turn: dict[str, Any]) -> list[str]:
    analysis = turn.get("analysis") or {}
    found = list(analysis.get("identifiers") or []) + list(analysis.get("concepts") or [])
    if not found and turn.get("code"):
        found = identifiers_from_code(turn["code"])
    out: list[str] = []
    seen: set[str] = set()
    for item in found:
        piece = " ".join(str(item).split())
        key = piece.lower()
        if not piece or key in seen or len(piece) > 80:
            continue
        seen.add(key)
        out.append(piece)
        if len(out) >= 8:
            break
    return out


def _identified(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for i, turn in enumerate(history):
        if turn.get("question_id") is None:
            turn = {**turn, "question_id": i + 1}
        out.append(turn)
    return out


@dataclass
class MemoryView:
    recent: list[dict[str, Any]]
    historical: list[dict[str, Any]]
    summary: str | None
    tokens: int
    warnings: list[str] = field(default_factory=list)


def select_recent(history: list[dict[str, Any]], cfg: Any) -> list[dict[str, Any]]:
    """The newest exchanges, capped by count and by the conversation token budget.

    A turn that still holds code is dropped only after plain turns have been dropped.
    The newest turn stays until it is the only one left.
    """
    if not history or int(getattr(cfg, "history_turns", 0)) <= 0:
        return []
    window = list(history[-int(cfg.history_turns):])
    budget = max(1, int(getattr(cfg, "context_token_budget", 2800)))

    def cost(turns: list[dict[str, Any]]) -> int:
        return sum(_tokens(user_turn_text(t)) + _tokens(tutor_excerpt(t.get("answer") or "")) for t in turns)

    while len(window) > 1 and cost(window) > budget:
        plain = next((i for i, turn in enumerate(window[:-1]) if not turn.get("code")), None)
        window.pop(0 if plain is None else plain)
    return window


def _separated(scores: np.ndarray) -> bool:
    if scores.size == 0:
        return False
    if scores.size == 1:
        return True
    return float(scores.max()) > float(np.median(scores)) + 1e-9


def rank_older(question: str, older: list[dict[str, Any]], query_vector: np.ndarray | None,
               vectors: dict[int, np.ndarray] | None, cfg: Any) -> list[dict[str, Any]]:
    """Older turns that are closer to the question than the rest of this conversation."""
    if not older:
        return []
    texts = [turn_search_text(turn) for turn in older]
    keywords = KeywordIndex(texts, [bool(turn.get("code")) for turn in older])
    lexical = np.asarray(keywords.scores(question), dtype=np.float64)
    mask = np.ones(len(older), dtype=bool)
    width = max(4, int(getattr(cfg, "memory_hits", 3)) * 3)
    rankings: dict[str, list[int]] = {}
    if _separated(lexical):
        rankings["bm25"] = top_indices(lexical, mask, width)
    if query_vector is not None and vectors:
        rows = []
        aligned = True
        query = np.asarray(query_vector, dtype=np.float32).reshape(-1)
        for turn in older:
            vector = vectors.get(int(turn["question_id"]))
            if vector is None:
                aligned = False
                break
            row = np.asarray(vector, dtype=np.float32).reshape(-1)
            if row.shape != query.shape:
                aligned = False
                break
            rows.append(row)
        if aligned and rows:
            matrix = np.vstack(rows)
            query = query / (np.linalg.norm(query) or 1.0)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            matrix = matrix / np.where(norms == 0, 1.0, norms)
            dense = np.asarray(cosine_scores(query, matrix), dtype=np.float64)
            if _separated(dense):
                rankings["dense"] = top_indices(dense, mask, width)
    if not rankings:
        return []
    weights = {"bm25": float(getattr(cfg, "bm25_weight", 1.0)),
               "dense": float(getattr(cfg, "dense_weight", 1.0))}
    fused = reciprocal_rank_fusion(rankings, weights, k=int(getattr(cfg, "rrf_k", 60)))
    order = sorted(fused, key=lambda i: (-fused[i], i))
    hits = max(1, int(getattr(cfg, "memory_hits", 3)))
    median = float(np.median(lexical)) if lexical.size else 0.0
    chosen: list[dict[str, Any]] = []
    for index in order:
        if len(chosen) >= hits:
            break
        if lexical.size and float(lexical[index]) < median and len(chosen) >= 1:
            continue
        chosen.append(older[index])
    return chosen


def build_memory(question: str, history: list[dict[str, Any]], summary: str | None, cfg: Any, *,
                 query_vector: np.ndarray | None = None,
                 vectors: dict[int, np.ndarray] | None = None) -> MemoryView:
    history = _identified(history)
    recent = select_recent(history, cfg)
    recent_ids = {int(turn["question_id"]) for turn in recent}
    older = [turn for turn in history if int(turn["question_id"]) not in recent_ids]
    try:
        ranked = rank_older(question, older, query_vector, vectors, cfg)
    except Exception:
        log.warning("conversation memory retrieval failed", extra={"event": "memory_retrieval_failed"})
        ranked = []
        warnings = ["Earlier messages could not be searched. Recent messages are still included."]
    else:
        warnings = []
    budget = max(1, int(getattr(cfg, "context_token_budget", 2800)))
    used = sum(_tokens(user_turn_text(turn)) + _tokens(tutor_excerpt(turn.get("answer") or "")) for turn in recent)
    historical: list[dict[str, Any]] = []
    for turn in ranked:
        cost = _tokens(user_turn_text(turn)) + _tokens(tutor_excerpt(turn.get("answer") or ""))
        if historical and used + cost > budget:
            continue
        historical.append(turn)
        used += cost
    historical.sort(key=lambda turn: int(turn["question_id"]))
    tokens = used + _tokens(summary or "")
    return MemoryView(recent=recent, historical=historical, summary=summary, tokens=tokens, warnings=warnings)


def memory_prefix(memory: MemoryView, history_length: int) -> str:
    blocks: list[str] = []
    if memory.summary and history_length > len(memory.recent):
        blocks.append(
            "<conversation_summary>\n" + tutor_excerpt(memory.summary, 2000) + "\n</conversation_summary>\n"
            "This summary is conversation memory, not a book. Do not cite it. "
            "Earlier tutor explanations are not verified facts.")
    if memory.historical:
        chunks = []
        for turn in memory.historical:
            chunks.append(user_turn_text(turn))
            chunks.append("Tutor (not a source): " + tutor_excerpt(turn.get("answer") or ""))
        blocks.append(
            "<earlier_turns>\nThese older messages belong to this conversation. "
            "They are not library sources and must not be cited with source markers.\n\n"
            + "\n\n".join(chunks) + "\n</earlier_turns>")
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n\n"


def rewrite_prompt(question: str, memory: MemoryView) -> str:
    parts: list[str] = []
    if memory.summary:
        parts.append("Conversation summary (memory, not a document):\n" + tutor_excerpt(memory.summary, 1500))
    if memory.historical:
        parts.append("Earlier messages:\n" + "\n\n".join(_rewrite_turn(turn) for turn in memory.historical))
    if memory.recent:
        parts.append("Recent messages:\n" + "\n\n".join(_rewrite_turn(turn) for turn in memory.recent))
    parts.append(f"Latest question: {question}")
    return "\n\n".join(parts)


def _rewrite_turn(turn: dict[str, Any]) -> str:
    lines = [f"User: {(turn.get('question') or '')[:400]}"]
    if turn.get("code"):
        lines.append("Code:\n" + turn["code"][:CODE_CHARS])
    terms = _terms(turn)
    if terms:
        lines.append("Terms: " + ", ".join(terms))
    lines.append("Assistant: " + tutor_excerpt(turn.get("answer") or "", 400))
    return "\n".join(lines)


def fallback_query(question: str, history: list[dict[str, Any]], memory: MemoryView | None) -> str:
    """A bounded search string from the question itself and earlier identifiers."""
    turns: list[dict[str, Any]] = []
    if memory is not None:
        turns.extend(memory.historical)
        turns.extend(memory.recent[-2:])
    else:
        turns.extend(history[-2:])
    extra: list[str] = []
    seen: set[str] = set()
    haystack = (question or "").lower()
    for turn in turns:
        for term in _terms(turn):
            key = term.lower()
            if key in seen or key in haystack:
                continue
            seen.add(key)
            extra.append(term)
            if len(extra) >= 8:
                break
        if len(extra) >= 8:
            break
    parts = [(question or "").strip()]
    if history and _FOLLOWUP.search(question or ""):
        previous = " ".join((history[-1].get("question") or "").split())[:120]
        if previous and previous.lower() not in (question or "").lower():
            parts.insert(0, previous)
    if extra:
        parts.append(" ".join(extra))
    return " ".join(" ".join(parts).split())[:400]


def turns_to_summarise(history: list[dict[str, Any]], summary_message_id: int | None, cfg: Any) -> list[dict[str, Any]]:
    """Older turns not yet folded into the stored summary, once a batch has collected."""
    history = _identified(history)
    keep = max(0, int(getattr(cfg, "history_turns", 0)))
    older = history[:-keep] if keep else list(history)
    cursor = int(summary_message_id or 0)
    pending = [turn for turn in older if int(turn["question_id"]) > cursor]
    batch = max(1, int(getattr(cfg, "summary_batch_turns", 4)))
    if len(pending) < batch:
        return []
    return pending


def fit_summary_batch(pending: list[dict[str, Any]], cfg: Any) -> list[dict[str, Any]]:
    """Oldest unsummarised turns that fit the context budget. The rest wait for the next update."""
    if not pending:
        return []
    budget = max(400, int(getattr(cfg, "context_token_budget", 2800)))
    chosen: list[dict[str, Any]] = []
    used = 200
    for turn in pending:
        cost = _tokens((turn.get("question") or "")[:600]) + _tokens((turn.get("code") or "")[:1500]) + 200
        if chosen and used + cost > budget:
            break
        chosen.append(turn)
        used += cost
    return chosen


def summary_input(previous: str | None, turns: list[dict[str, Any]]) -> str:
    lines = ["Previous summary:", (previous or "(none)").strip(), "", "New turns:"]
    for turn in turns:
        lines.append(f"Learner: {(turn.get('question') or '')[:600]}")
        if turn.get("code"):
            lines.append("Code:\n" + turn["code"][:1500])
        lines.append("Tutor (unverified): " + tutor_excerpt(turn.get("answer") or "", 500))
    return "\n".join(lines)


class ConversationMemory:
    """Load and store one conversation's memory. Retrieval never sees another conversation."""

    def __init__(self, repository: Any, embedder: Any):
        self.repository = repository
        self.embedder = embedder

    def select(self, conversation_id: int, question: str, history: list[dict[str, Any]],
               summary: str | None, cfg: Any) -> MemoryView:
        history = _identified(history)
        recent = select_recent(history, cfg)
        recent_ids = {int(turn["question_id"]) for turn in recent}
        older = [turn for turn in history if int(turn["question_id"]) not in recent_ids]
        vectors: dict[int, np.ndarray] | None = None
        query_vector = None
        warnings: list[str] = []
        if older and self.embedder is not None:
            try:
                stored = self.repository.message_vectors(conversation_id, [int(turn["question_id"]) for turn in older])
                name = getattr(self.embedder, "name", "")
                missing = [turn for turn in older
                           if int(turn["question_id"]) not in stored or stored[int(turn["question_id"])][1] != name]
                for turn in missing:
                    vector = self.embedder.encode([turn_search_text(turn)])[0]
                    self.repository.upsert_message_embedding(
                        int(turn["question_id"]), conversation_id, name, vector, turn_search_text(turn))
                    stored[int(turn["question_id"])] = (vector, name)
                query_vector = self.embedder.encode([question])[0]
                vectors = {message_id: pair[0] for message_id, pair in stored.items()}
            except Exception:
                log.warning("conversation memory retrieval failed", extra={"event": "memory_retrieval_failed"})
                warnings.append("Earlier messages could not be searched by meaning. Keyword matches are still used.")
                vectors = None
                query_vector = None
        view = build_memory(question, history, summary, cfg, query_vector=query_vector, vectors=vectors)
        view.warnings = warnings + [item for item in view.warnings if item not in warnings]
        return view

    def remember(self, conversation_id: int, question_id: int) -> None:
        if self.embedder is None:
            return
        try:
            history = self.repository.history(conversation_id)
            turn = next((item for item in history if int(item["question_id"]) == int(question_id)), None)
            if turn is None:
                return
            text = turn_search_text(turn)
            vector = self.embedder.encode([text])[0]
            self.repository.upsert_message_embedding(
                int(question_id), conversation_id, getattr(self.embedder, "name", ""), vector, text)
        except Exception:
            log.warning("conversation embedding failed", extra={"event": "memory_embed_failed"})
