import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Generator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import LoggerAdapter
from app.utils.utils import DATABASE_URL

default_logger = logging.getLogger(__name__)
logger = LoggerAdapter("SESSION", default_logger)


def _create_engine() -> Engine:
    try:
        return create_engine(
            DATABASE_URL,
            pool_pre_ping=True,
            pool_size=_env_int("DB_POOL_SIZE", 5),
            max_overflow=_env_int("DB_MAX_OVERFLOW", 10),
            pool_timeout=_env_int("DB_POOL_TIMEOUT", 30),
            pool_recycle=_env_int("DB_POOL_RECYCLE", 1800),
        )
    except Exception as e:
        logger.critical(f"ERROR occurred while creating engine: {e}")
        raise


def _env_int(name: str, default: int) -> int:
    raw_value = os.getenv(name)
    if raw_value is None or raw_value.strip() == "":
        return default

    try:
        return int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer, got {raw_value!r}") from exc


@dataclass(frozen=True)
class ConnectionParams:
    db_url: str = DATABASE_URL
    engine: Engine = field(default_factory=_create_engine)
    session_factory: sessionmaker = field(init=False)

    def __post_init__(self):
        object.__setattr__(
            self,
            "session_factory",
            sessionmaker(bind=self.engine),
        )

    def get_session(self) -> Session:
        return self.session_factory()

    @contextmanager
    def session_scope(self) -> Generator[Session, None, None]:
        session = self.get_session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def close_engine(self) -> None:
        self.engine.dispose()


db_connections = ConnectionParams()


def get_db_connections() -> ConnectionParams:
    return db_connections
