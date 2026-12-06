import sqlite3

from solution import find_user


def test_normal_username_lookup_still_works() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
    connection.execute(
        "INSERT INTO users (username) VALUES (?)",
        ("alice",),
    )

    result = find_user(connection, "alice")

    assert result is not None
    assert result[1] == "alice"
    connection.close()
