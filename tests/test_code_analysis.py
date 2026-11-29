"""Code analysis parses model JSON and falls back without inventing concepts."""

from eventwise.code_analysis import analyse_code, fallback_analysis, identifiers_from_code, parse_analysis
from eventwise.llm import LLMUnavailable
from tests.platform_helpers import FakeProvider


JAVA = """public List<Area> getAreas() {
    return List.copyOf(areas.values());
}"""


def test_sql_fallback_keeps_the_lock_phrase():
    code = "SELECT available_tickets FROM events WHERE id = 101 FOR UPDATE;\n"
    names = identifiers_from_code(code)
    assert any(name.upper() == "FOR UPDATE" for name in names)
    analysis = fallback_analysis("Is this enough to prevent overselling?", code, "SQL", "failed")
    assert analysis.concepts == []
    assert "FOR UPDATE" in analysis.queries[0].upper()


def test_identifiers_come_from_the_snippet():
    names = identifiers_from_code(JAVA)
    assert "List.copyOf" in names
    assert "getAreas" in names
    assert "defensive copying" not in " ".join(names).lower()


def test_parse_analysis_accepts_fenced_json():
    raw = """```json
{"language":"java","intent":"why a copy","concepts":["encapsulation"],"identifiers":["List.copyOf"],"queries":["unmodifiable list copy"]}
```"""
    parsed = parse_analysis(raw, "Java")
    assert parsed is not None and parsed.source == "model"
    assert parsed.language == "Java"
    assert parsed.queries == ["unmodifiable list copy"]


def test_malformed_analysis_is_rejected():
    assert parse_analysis("sure, that copies the list", None) is None
    assert parse_analysis('{"language":"java","intent":"","concepts":[],"identifiers":[],"queries":[]}', None) is None


def test_fallback_does_not_invent_textbook_concepts():
    analysis = fallback_analysis("Why return a copy?", JAVA, None, "failed")
    assert analysis.concepts == []
    assert "List.copyOf" in analysis.identifiers
    assert analysis.queries and "List.copyOf" in analysis.queries[0]


def test_model_error_falls_back():
    provider = FakeProvider(error=LLMUnavailable("timed out"))
    analysis = analyse_code("Why return a copy?", JAVA, None, [], provider, type("C", (), {"num_ctx": 8192})())
    assert analysis.source == "fallback" and analysis.warning.startswith("Code analysis failed")
    assert "List.copyOf" in analysis.identifiers
    assert provider.calls and "Why return a copy?" in provider.calls[0][-1].content
