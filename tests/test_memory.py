"""Conversation memory: bounded context, summaries, older-message search and rewrite fallbacks."""

import time

from eventwise.chat import ChatService
from eventwise.db.repositories import ConversationRepository, DocumentRepository
from eventwise.library.search import LibraryIndex
from eventwise.llm import LLMError, LLMResult
from eventwise.memory import (build_memory, fallback_query, memory_prefix, should_rewrite, summary_input,
                              turns_to_summarise)
from eventwise.rag import RagPipeline, RuntimeConfig
from tests.platform_helpers import FakeEmbedder, FakeProvider, make_db, make_settings

JAVA = "public List<Area> getAreas() {\n    return List.copyOf(areas.values());\n}"
SQL = "SELECT id FROM seats WHERE held = false FOR UPDATE;"


def _cfg(**overrides) -> RuntimeConfig:
    values = dict(llm_model="gpt-6.2-sol", history_turns=5, context_token_budget=2800,
                  summary_batch_turns=4, memory_hits=3, query_max_tokens=400, query_reasoning="low")
    values.update(overrides)
    return RuntimeConfig(**values)


def _turn(number: int, question: str, answer: str = "Noted.\nSTATUS: sufficient", code: str | None = None,
          language: str | None = None) -> dict:
    return {"question_id": number, "question": question, "answer": answer, "code": code,
            "language": language, "analysis": None}


def _history(count: int, early_code: str | None = JAVA) -> list[dict]:
    turns = []
    for number in range(1, count + 1):
        if number == 1 and early_code:
            turns.append(_turn(number, "How should this method expose the map?", code=early_code, language="java"))
        elif number == 2 and early_code:
            turns.append(_turn(number, "How does this lock the seats?", code=SQL, language="sql"))
        else:
            turns.append(_turn(number, f"Tell me about walrus migration batch {number} and ocean currents."))
    return turns


def _service(tmp_path, provider: FakeProvider):
    settings = make_settings(tmp_path)
    db = make_db(settings)
    index = LibraryIndex(DocumentRepository(db), settings, FakeEmbedder())
    service = ChatService(settings, db, index, provider_factory=lambda _s, _m=None: provider)
    return db, service, provider


def test_short_conversation_keeps_every_turn_and_skips_summary():
    history = _history(3)
    view = build_memory("What is a walrus?", history, None, _cfg())
    assert [turn["question_id"] for turn in view.recent] == [1, 2, 3]
    assert view.historical == []
    assert turns_to_summarise(history, None, _cfg()) == []
    assert not should_rewrite(
        "Explain how PostgreSQL snapshot isolation uses the xmin horizon in a long transaction.", history)


def test_long_histories_stay_inside_the_window_and_still_find_early_code():
    question = "Going back to my original getAreas method, what happens if I modify the map?"
    for messages in (20, 50, 100):
        history = _history(messages // 2)
        started = time.perf_counter()
        view = build_memory(question, history, "Earlier Java and SQL were discussed.", _cfg())
        assert time.perf_counter() - started < 2
        assert len(view.recent) <= 5
        assert view.tokens <= _cfg().context_token_budget + 800
        assert all(turn["question_id"] > len(history) - 5 for turn in view.recent)
        assert any(turn.get("code") == JAVA for turn in view.historical)
        prefix = memory_prefix(view, len(history))
        assert JAVA in prefix and "<sources>" not in prefix
        assert "[S9]" not in memory_prefix(
            build_memory(question, history, "Old claim [S9].", _cfg()), len(history))


def test_topic_switch_then_return_retrieves_the_original_snippet():
    history = _history(12)
    java = build_memory("Going back to my original getAreas method, what happens if I modify the map?",
                        history, None, _cfg())
    sql = build_memory("What does FOR UPDATE do to those seat rows?", history, None, _cfg())
    assert any(turn.get("code") == JAVA for turn in java.historical)
    assert any(turn.get("code") == SQL for turn in sql.historical)
    assert not any("walrus" in (turn.get("code") or "") for turn in java.historical)


def test_book_search_does_not_import_code_from_another_topic():
    from eventwise.rag import _search_queries

    history = _history(12)
    question = "What isolation level would still allow a phantom row in that situation?"
    view = build_memory(question, history, None, _cfg())
    queries = _search_queries(question, "PostgreSQL phantom rows under snapshot isolation", history, view)
    assert all("getAreas" not in item and "List.copyOf" not in item for item in queries)
    java = "Going back to my original getAreas method, what happens if I modify the map?"
    java_view = build_memory(java, history, None, _cfg())
    java_queries = _search_queries(java, "getAreas List.copyOf map modification", history, java_view)
    assert any("List.copyOf" in item or "areas.values" in item for item in java_queries)


def test_two_snippets_are_not_confused():
    history = _history(12)
    java_ids = {turn["question_id"] for turn in build_memory(
        "Going back to getAreas, is the returned list mutable?", history, None, _cfg()).historical}
    sql_ids = {turn["question_id"] for turn in build_memory(
        "Why did we use FOR UPDATE instead?", history, None, _cfg()).historical}
    assert 1 in java_ids
    assert 2 in sql_ids


def test_token_budget_drops_plain_turns_and_keeps_code():
    history = [_turn(1, "Keep the method", code=JAVA, language="java")]
    history += [_turn(number, "padding " + ("detail " * 500)) for number in range(2, 8)]
    history.append(_turn(8, "Latest short question"))
    view = build_memory("continue", history, None, _cfg(history_turns=8, context_token_budget=500))
    assert len(view.recent) < 8
    assert any(turn.get("code") == JAVA for turn in view.recent)
    assert view.recent[-1]["question_id"] == 8


def test_standalone_question_is_not_rewritten_and_a_short_one_is():
    history = [_turn(1, "What does fib do?")]
    assert should_rewrite("Why is it slow?", history)
    assert should_rewrite("why?", history)
    long_question = (
        "Explain how PostgreSQL snapshot isolation prevents read skew, including the xmin horizon "
        "for a learner reading the manual.")
    assert not should_rewrite(long_question, history)

    class Recorder:
        def chat(self, messages, options=None):
            raise AssertionError("standalone question was rewritten")

    query, warning = RagPipeline(None).condense(long_question, history, Recorder(), _cfg())
    assert query == long_question and warning is None


def test_empty_rewrite_uses_the_question_and_earlier_identifiers():
    history = [_turn(1, "How should this method expose the map?", code=JAVA, language="java")]

    class Empty:
        def chat(self, messages, options=None):
            self.options = options
            raise LLMError("empty response", "OpenAI returned an empty answer.", 502)

    empty = Empty()
    query, warning = RagPipeline(None).condense("Why is it useful?", history, empty, _cfg())
    assert empty.options.max_tokens == 400
    assert warning and "empty answer" in warning
    assert "Why is it useful?" in query and "getAreas" in query

    class Broken:
        def chat(self, messages, options=None):
            return LLMResult(content="not\na query", model="gpt-6-luna", prompt_tokens=1, completion_tokens=2,
                             done_reason="stop", timings_ms={})

    query, warning = RagPipeline(None).condense("Why is it useful?", history, Broken(), _cfg())
    assert "not usable" in warning and "Why is it useful?" in query


def test_summary_is_incremental_persists_and_keeps_original_messages(tmp_path):
    provider = FakeProvider(["Answer.\nSTATUS: insufficient"] * 8)
    db, service, provider = _service(tmp_path, provider)
    service.update_runtime({"history_turns": 2, "summary_batch_turns": 2, "condense_followups": False,
                            "context_token_budget": 2800})
    cid = ConversationRepository(db).create()
    questions = [f"ALPHA-TOPIC walrus one {n}" if n == 1 else
                 f"BETA-TOPIC current two {n}" if n == 2 else
                 f"GAMMA-TOPIC recent three {n}" if n == 3 else
                 f"DELTA-TOPIC recent four {n}" if n == 4 else
                 f"Later topic {n} about ocean layers and tides in detail."
                 for n in range(1, 8)]
    provider.replies = ["Answer.\nSTATUS: insufficient"] * 4 + ["SUM-ONE java getAreas", "Answer.\nSTATUS: insufficient",
                         "Answer.\nSTATUS: insufficient", "SUM-TWO gamma", "Answer.\nSTATUS: insufficient"]
    for question in questions[:4]:
        assert service.ask(cid, question)["type"] == "done"
    done = service.ask(cid, questions[4])
    assert done["type"] == "done"
    stored = ConversationRepository(db).get(cid)
    assert stored["summary"] == "SUM-ONE java getAreas"
    assert len(stored["messages"]) == 10  # five questions and five answers; nothing was replaced
    summary_call = next(call for call in provider.calls if "Previous summary:" in call[-1].content)
    assert "ALPHA-TOPIC" in summary_call[-1].content and "DELTA-TOPIC" not in summary_call[-1].content
    assert "(none)" in summary_call[-1].content
    assert done["message"]["metadata"]["llm_calls"] == 2
    service.ask(cid, questions[5])
    service.ask(cid, questions[6])
    second = next(call for call in provider.calls if "SUM-ONE java getAreas" in call[-1].content
                  and "New turns:" in call[-1].content)
    assert "GAMMA-TOPIC" in second[-1].content
    assert "Learner: ALPHA-TOPIC" not in second[-1].content
    again = ConversationRepository(db).get(cid)
    assert again["summary"] == "SUM-TWO gamma"
    assert again["messages"][0]["content"].startswith("ALPHA-TOPIC")
    with db.read() as conn:
        operations = [row[0] for row in conn.execute(
            "SELECT operation FROM api_usage WHERE conversation_id = ? AND status = 'success' ORDER BY id",
            (cid,)).fetchall()]
    assert operations.count("summary") == 2
    assert operations.count("answer") == 7
    assert "rewriting" not in operations


def test_failed_summary_keeps_the_previous_one(tmp_path):
    provider = FakeProvider(["Answer.\nSTATUS: insufficient"])
    db, service, provider = _service(tmp_path, provider)
    service.update_runtime({"history_turns": 2, "summary_batch_turns": 2, "condense_followups": False})

    class Flaky(FakeProvider):
        def __init__(self):
            super().__init__(["Answer.\nSTATUS: insufficient"] * 4 + ["SUM-KEEP", "Answer.\nSTATUS: insufficient"])
            self.fail = False

        def stream_chat(self, messages, options=None):
            if self.fail and messages and messages[0].content.startswith("Update a conversation"):
                raise LLMError("timeout: stalled", "The OpenAI request timed out.", 504)
            return super().stream_chat(messages, options)

    flaky = Flaky()
    service = ChatService(make_settings(tmp_path), db, service.index, provider_factory=lambda _s, _m=None: flaky)
    cid = ConversationRepository(db).create()
    for n in range(4):
        service.ask(cid, f"Topic {n} about isolation levels and row versions in PostgreSQL.")
    service.ask(cid, "Fifth topic about isolation levels and row versions in PostgreSQL.")
    assert ConversationRepository(db).get(cid)["summary"] == "SUM-KEEP"
    flaky.fail = True
    flaky.replies = ["Answer.\nSTATUS: insufficient"]
    service.ask(cid, "Sixth topic about isolation levels and row versions in PostgreSQL.")
    done = service.ask(cid, "Seventh topic about isolation levels and row versions in PostgreSQL.")
    assert done["type"] == "done"
    assert ConversationRepository(db).get(cid)["summary"] == "SUM-KEEP"
    assert any("could not be updated" in item for item in done["message"]["metadata"]["warnings"])


def test_rewrite_failure_still_answers(tmp_path):
    class RewriteFails(FakeProvider):
        def stream_chat(self, messages, options=None):
            if messages and "standalone search query" in messages[0].content:
                raise LLMError("empty response", "OpenAI returned an empty answer.", 502)
            return super().stream_chat(messages, options)

    provider = RewriteFails(["It returns a copy.\nSTATUS: insufficient", "The copy cannot be edited.\nSTATUS: insufficient"])
    db, service, _provider = _service(tmp_path, provider)
    cid = ConversationRepository(db).create()
    service.ask(cid, "Why return a copy of the areas?", code=JAVA, language="Java")
    done = service.ask(cid, "Is it mutable?")
    assert done["type"] == "done"
    assert "Is it mutable?" in done["message"]["retrieval_query"]
    assert "getAreas" in done["message"]["retrieval_query"]
    assert any("Follow-up rewriting failed" in item for item in done["message"]["metadata"]["warnings"])
    assert "not library sources" in provider.calls[-1][0].content


def test_conversations_are_isolated_and_deletion_removes_only_that_memory(tmp_path):
    provider = FakeProvider(["Answer.\nSTATUS: insufficient"])
    db, service, _provider = _service(tmp_path, provider)
    repo = ConversationRepository(db)
    first = repo.create()
    second = repo.create()
    service.ask(first, "Explain encapsulation in Java with a private field.", code=JAVA, language="Java")
    service.ask(second, "Explain a seat lock.", code=SQL, language="sql")
    follow = service.ask(first, "Is that list mutable?")
    body = "\n".join(message.content for message in provider.calls[-1][1:])
    assert "getAreas" in body and "seats" not in body
    assert follow["message"]["metadata"]["memory"]["recent_turns"] == 1
    vectors = repo.message_vectors(first, [repo.history(second)[0]["question_id"]])
    assert vectors == {}
    own = repo.message_vectors(first, [repo.history(first)[0]["question_id"]])
    assert own
    repo.delete(first)
    with db.read() as conn:
        left = conn.execute("SELECT COUNT(*) FROM message_embeddings WHERE conversation_id = ?", (first,)).fetchone()[0]
        kept = conn.execute("SELECT COUNT(*) FROM message_embeddings WHERE conversation_id = ?", (second,)).fetchone()[0]
        messages = conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (second,)).fetchone()[0]
    assert left == 0 and kept == 1 and messages == 2
    restored = ConversationRepository(db)
    assert restored.message_vectors(second, [restored.history(second)[0]["question_id"]])


def test_summary_input_marks_tutor_text_as_unverified():
    text = summary_input("Kept decision", [_turn(1, "Why copy?", code=JAVA)])
    assert "Previous summary:\nKept decision" in text
    assert "Tutor (unverified)" in text and "public List<Area> getAreas()" in text
    assert fallback_query("Why is it hidden?", [_turn(1, "How does encapsulation hide fields?")], None).startswith(
        "How does")
