from __future__ import annotations

import os
from dataclasses import dataclass

import uvicorn


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw_value = os.getenv(name)
    if raw_value is None or raw_value.strip() == "":
        return default

    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer, got {raw_value!r}") from exc

    if value < minimum:
        raise RuntimeError(f"{name} must be >= {minimum}, got {value}")

    return value


def _env_bool(name: str, default: bool = False) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None or raw_value.strip() == "":
        return default

    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False

    raise RuntimeError(f"{name} must be a boolean value, got {raw_value!r}")


@dataclass(frozen=True)
class ServerSettings:
    host: str = "0.0.0.0"
    port: int = 8000
    workers: int = 1
    reload: bool = False
    log_level: str = "info"

    @classmethod
    def from_env(cls) -> "ServerSettings":
        workers = _env_int(
            "APP_WORKERS",
            _env_int("WEB_CONCURRENCY", 1),
        )
        return cls(
            host=os.getenv("APP_HOST", "0.0.0.0"),
            port=_env_int("APP_PORT", 8000),
            workers=workers,
            reload=_env_bool("APP_RELOAD", False),
            log_level=os.getenv("LOG_LEVEL", "info").lower(),
        )

    def uvicorn_kwargs(self) -> dict[str, object]:
        kwargs: dict[str, object] = {
            "host": self.host,
            "port": self.port,
            "reload": self.reload,
            "log_level": self.log_level,
        }

        if self.reload:
            kwargs["workers"] = 1
        else:
            kwargs["workers"] = self.workers

        return kwargs


def main() -> None:
    settings = ServerSettings.from_env()
    uvicorn.run("app.main:app", **settings.uvicorn_kwargs())


if __name__ == "__main__":
    main()
