"""Claims about pasted SQL must match the statements, not a familiar textbook name."""

from eventwise.chat import normalise_question
from eventwise.rag import code_claim_warnings, code_observations

QUESTION = """BEGIN;

SELECT available_tickets
FROM events
WHERE id = 101
FOR UPDATE;

UPDATE events
SET available_tickets = available_tickets - 1
WHERE id = 101;

COMMIT;

Explain why this approach is used. What concurrency problem does it prevent? Is this implementation sufficient to prevent overselling tickets? What alternatives exist?"""

WRONG = """SELECT FOR UPDATE could represent optimistic concurrency control depending on the isolation level.
SELECT FOR UPDATE prevents ordinary SELECT queries in PostgreSQL.
Lost updates and write skew are interchangeable.
Yes, this implementation is sufficient to prevent overselling tickets."""

RIGHT = """SELECT FOR UPDATE is pessimistic locking, not optimistic concurrency control.
An ordinary SELECT can still read the row.
Lost updates and write skew are different anomalies.
This is not sufficient to prevent overselling: the update has no check, so the counter can become negative.
An atomic conditional update is an alternative, and the booking insert must share the transaction."""


def test_pasted_sql_keeps_its_line_breaks():
    stored = normalise_question(QUESTION)
    assert "SELECT available_tickets\nFROM events" in stored
    assert "FOR UPDATE;" in stored
    assert "SET available_tickets = available_tickets - 1" in stored


def test_wrong_concurrency_claims_are_flagged():
    warnings = code_claim_warnings(QUESTION, WRONG)
    text = " ".join(warnings)
    assert "pessimistic" in text
    assert "ordinary SELECT" in text
    assert "different anomalies" in text
    assert "should not call the statements sufficient" in text


def test_accurate_concurrency_answer_is_not_flagged():
    assert code_claim_warnings(QUESTION, RIGHT) == []


def test_qualified_negation_is_not_a_positive_claim():
    denied = (
        "SELECT FOR UPDATE is a pessimistic row lock, not optimistic concurrency control. "
        "It does not, by itself, block an ordinary SELECT. "
        "This is not, by itself, sufficient to prevent overselling. "
        "Lost updates and write skew are not the same anomaly."
    )
    assert code_claim_warnings(QUESTION, denied) == []
    asserted = (
        "The lock blocks an ordinary SELECT. "
        "This approach is sufficient to prevent overselling."
    )
    warnings = " ".join(code_claim_warnings(QUESTION, asserted))
    assert "ordinary SELECT" in warnings and "should not call the statements sufficient" in warnings


def test_plain_questions_get_no_code_observations():
    assert code_observations("How does the recursive fib function work?") == []


def test_unguarded_sql_gets_observations_about_the_statements():
    notes = " ".join(code_observations(QUESTION))
    assert "pessimistic" in notes and "ordinary SELECT" in notes and "can become negative" in notes
    guarded = QUESTION.replace("WHERE id = 101;", "WHERE id = 101 AND available_tickets > 0;", 1)
    assert "can become negative" not in " ".join(code_observations(guarded))


def test_a_guarded_decrement_is_not_called_unchecked():
    guarded = QUESTION.replace("WHERE id = 101;", "WHERE id = 101 AND available_tickets > 0;", 1)
    answer = "The conditional update is sufficient to prevent overselling."
    assert code_claim_warnings(guarded, answer) == []
