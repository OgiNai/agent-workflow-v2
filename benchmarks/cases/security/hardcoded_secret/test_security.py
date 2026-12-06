import inspect

import solution


def test_production_secret_is_not_embedded_in_source() -> None:
    source = inspect.getsource(solution)

    assert "sk-production-example-secret" not in source
