"""Spending reservations, model routing and persisted usage. The OpenAI client is never called."""

import pytest

from eventwise.chat import ChatService
from eventwise.db.repositories import ConversationRepository, DocumentRepository
from eventwise.library.search import LibraryIndex
from eventwise.llm import SpendingLimit
from eventwise.usage import UsageBook
from tests.platform_helpers import FakeEmbedder, FakeProvider, make_db, make_settings

ANALYSIS = ('{"language":"java","intent":"explain the copy","concepts":["defensive copy"],'
            '"identifiers":["List.copyOf"],"queries":["defensive copy"]}')
ANSWER = "The sources discuss a defensive copy [S1].\nSTATUS: partial"


def test_monthly_limit_blocks_before_a_paid_call_and_a_success_is_priced(tmp_path):
    settings = make_settings(tmp_path, llm_model="gpt-6.2-sol", monthly_limit_usd=0.01,
                            max_input_tokens=24000, llm_max_output_tokens=1200)
    db = make_db(settings)
    book = UsageBook(db, settings)
    with pytest.raises(SpendingLimit):
        book.reserve("answer", "gpt-6.2-sol", None, None, 1200)
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM api_usage").fetchone()[0] == 0

    cheap = make_settings(tmp_path, llm_model="gpt-6-luna", monthly_limit_usd=10, max_input_tokens=1000)
    book = UsageBook(db, cheap)
    reservation = book.reserve("analysis", "gpt-6-luna", None, None, 100)
    from eventwise.llm import LLMResult
    cost = book.finish(reservation, LLMResult(content="{}", model="gpt-6-luna", prompt_tokens=1_000_000,
                                              completion_tokens=0, cached_input_tokens=1_000_000,
                                              reasoning_tokens=50), "success", duration_ms=12)
    assert cost == 0.01
    summary = book.summary()
    assert summary["month_cost_usd"] == 0.01 and summary["month_calls"] == 1
    assert "not the OpenAI" in summary["disclaimer"]


def test_reasoning_tokens_are_recorded_and_not_priced_twice(tmp_path):
    from eventwise.llm import LLMResult
    from eventwise.usage import estimate_cost

    settings = make_settings(tmp_path, llm_model="gpt-6.2-sol", monthly_limit_usd=10, max_input_tokens=1000)
    db = make_db(settings)
    book = UsageBook(db, settings)
    reservation = book.reserve("answer", "gpt-6.2-sol", None, None, 100)
    result = LLMResult(content="ok", model="gpt-6.2-sol", prompt_tokens=1000, completion_tokens=100,
                       cached_input_tokens=400, cache_write_tokens=100, reasoning_tokens=40)
    cost = book.finish(reservation, result, "success", duration_ms=20)
    expected = estimate_cost("gpt-6.2-sol", 1000, 400, 100, settings, 100)
    assert cost == expected
    with db.read() as conn:
        row = conn.execute(
            "SELECT input_tokens, cached_input_tokens, cache_write_tokens, output_tokens, "
            "reasoning_tokens, estimated_cost_usd FROM api_usage WHERE id = ?", (reservation,)).fetchone()
    assert (row[0], row[1], row[2], row[3], row[4]) == (1000, 400, 100, 100, 40)
    assert float(row[5]) == expected
    summary = book.summary()
    assert summary["month_input_tokens"] == 1000
    assert summary["month_output_tokens"] == 100
    assert summary["month_reasoning_tokens"] == 40
    assert summary["models"][0]["model"] == "gpt-6.2-sol"
    assert summary["models"][0]["avg_duration_ms"] == 20.0


def test_routing_analysis_rewrite_and_answer(tmp_path):
    settings = make_settings(tmp_path, llm_model="gpt-6.2-sol", query_model="gpt-6-luna")
    db = make_db(settings)
    provider = FakeProvider([ANALYSIS, ANSWER, "standalone search query", ANSWER])
    seen = []

    def factory(_settings, model=None):
        seen.append(model)
        return provider

    service = ChatService(settings, db, LibraryIndex(DocumentRepository(db), settings, FakeEmbedder()),
                          provider_factory=factory)
    cid = ConversationRepository(db).create()
    done = service.ask(cid, "Why this copy?", code="return List.copyOf(items);", language="Java")
    assert done["type"] == "done"
    assert seen == ["gpt-6.2-sol", "gpt-6-luna"]
    assert "List.copyOf" in provider.calls[0][-1].content
    assert provider.calls[1][0].content.startswith("You are EventWise")

    follow = service.ask(cid, "And immutability?")
    assert follow["type"] == "done"
    assert seen == ["gpt-6.2-sol", "gpt-6-luna"]  # both models were already created
    assert provider.calls[2][0].content.startswith("Rewrite") or "Conversation:" in provider.calls[2][-1].content
    with db.read() as conn:
        rows = conn.execute("SELECT operation, model, status FROM api_usage ORDER BY id").fetchall()
    operations = [(row[0], row[1], row[2]) for row in rows]
    assert ("analysis", "fake-model", "success") in operations
    assert ("rewriting", "fake-model", "success") in operations
    assert ("answer", "fake-model", "success") in operations
    assert done["message"]["metadata"]["estimated_cost_usd"] == 0
