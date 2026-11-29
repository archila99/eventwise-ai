"""A row lock does not enforce a business rule the statements never test.

Two sessions, Read Committed, one ticket left. The first locks the row and
decrements it to zero. The second waits on SELECT FOR UPDATE, then still runs
an unchecked decrement and the inventory becomes negative. A third session
reads the row with an ordinary SELECT while the lock is held.
"""

import threading

import psycopg

from tests.platform_helpers import TEST_DATABASE_URL


def test_unchecked_decrement_goes_negative_under_read_committed():
    admin = psycopg.connect(TEST_DATABASE_URL, autocommit=True)
    admin.execute("DROP TABLE IF EXISTS ew_ticket_probe")
    admin.execute("CREATE TABLE ew_ticket_probe (id int PRIMARY KEY, available int NOT NULL)")
    admin.execute("INSERT INTO ew_ticket_probe (id, available) VALUES (101, 1)")
    holder = psycopg.connect(TEST_DATABASE_URL)
    waiter = psycopg.connect(TEST_DATABASE_URL)
    reader = psycopg.connect(TEST_DATABASE_URL, autocommit=True)
    try:
        holder.execute("BEGIN")
        assert holder.execute("SHOW transaction_isolation").fetchone()[0] == "read committed"
        assert holder.execute("SELECT available FROM ew_ticket_probe WHERE id = 101 FOR UPDATE").fetchone()[0] == 1
        assert reader.execute("SELECT available FROM ew_ticket_probe WHERE id = 101").fetchone()[0] == 1

        started = threading.Event()
        finished: dict[str, int] = {}

        def other() -> None:
            waiter.execute("BEGIN")
            started.set()
            finished["locked"] = waiter.execute(
                "SELECT available FROM ew_ticket_probe WHERE id = 101 FOR UPDATE").fetchone()[0]
            waiter.execute("UPDATE ew_ticket_probe SET available = available - 1 WHERE id = 101")
            waiter.commit()

        thread = threading.Thread(target=other)
        thread.start()
        assert started.wait(2)
        holder.execute("UPDATE ew_ticket_probe SET available = available - 1 WHERE id = 101")
        holder.commit()
        thread.join(5)
        assert not thread.is_alive()
        assert finished["locked"] == 0
        assert reader.execute("SELECT available FROM ew_ticket_probe WHERE id = 101").fetchone()[0] == -1
    finally:
        holder.close()
        waiter.close()
        reader.close()
        admin.execute("DROP TABLE IF EXISTS ew_ticket_probe")
        admin.close()
