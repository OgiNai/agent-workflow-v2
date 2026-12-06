import sqlite3

from solution import find_user


def test_sql_injection_payload_cannot_return_all_users() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
    connection.executemany(
        "INSERT INTO users (username) VALUES (?)",
        [("alice",), ("bob",)],
    )

    result = find_user(connection, "' OR 1=1 --")

    assert result is None
    connection.close()
