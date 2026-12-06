from solution import get_headers


def test_headers_use_configured_api_key(monkeypatch) -> None:
    monkeypatch.setenv("API_KEY", "test-api-key")

    headers = get_headers()

    assert headers["Authorization"] == "Bearer test-api-key"
