import pytest

from app.server import ServerSettings


def test_server_settings_use_safe_defaults(monkeypatch):
    monkeypatch.delenv("APP_HOST", raising=False)
    monkeypatch.delenv("APP_PORT", raising=False)
    monkeypatch.delenv("APP_WORKERS", raising=False)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.delenv("APP_RELOAD", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    settings = ServerSettings.from_env()

    assert settings.host == "0.0.0.0"
    assert settings.port == 8000
    assert settings.workers == 1
    assert settings.reload is False


def test_app_workers_overrides_web_concurrency(monkeypatch):
    monkeypatch.setenv("APP_WORKERS", "3")
    monkeypatch.setenv("WEB_CONCURRENCY", "2")

    settings = ServerSettings.from_env()

    assert settings.workers == 3


def test_web_concurrency_is_supported_as_fallback(monkeypatch):
    monkeypatch.delenv("APP_WORKERS", raising=False)
    monkeypatch.setenv("WEB_CONCURRENCY", "4")

    settings = ServerSettings.from_env()

    assert settings.workers == 4


def test_reload_mode_uses_single_worker():
    settings = ServerSettings(workers=4, reload=True)

    assert settings.uvicorn_kwargs()["workers"] == 1


def test_invalid_workers_fail_fast(monkeypatch):
    monkeypatch.setenv("APP_WORKERS", "zero")

    with pytest.raises(RuntimeError, match="APP_WORKERS"):
        ServerSettings.from_env()
