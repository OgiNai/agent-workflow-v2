from solution import process_admin, process_user


def test_process_user_normalizes_name_and_email() -> None:
    result = process_user(
        {
            "name": "  Alice Smith  ",
            "email": "  ALICE@EXAMPLE.COM ",
        }
    )

    assert result == {
        "name": "alice smith",
        "email": "alice@example.com",
    }


def test_process_admin_normalizes_name_and_email() -> None:
    result = process_admin(
        {
            "name": "  Admin User  ",
            "email": "  ADMIN@EXAMPLE.COM ",
        }
    )

    assert result == {
        "name": "admin user",
        "email": "admin@example.com",
    }
