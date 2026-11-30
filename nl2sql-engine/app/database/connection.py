"""
Database connection manager for PostgreSQL using a shared, thread-safe
SQLAlchemy connection pool with configurable pool sizing and query timeouts.
"""

import os
import threading
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from sqlalchemy import create_engine, Engine
from sqlalchemy.engine import URL

_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=_ENV_PATH)

_engine: Optional[Engine] = None
_engine_lock = threading.Lock()


def get_database_engine() -> Engine:
    """Return a shared, pooled SQLAlchemy Engine for PostgreSQL."""
    global _engine
    if _engine is not None:
        return _engine

    with _engine_lock:
        if _engine is not None:
            return _engine

        username = os.getenv("DB_USER")
        password = os.getenv("DB_PASSWORD")
        host = os.getenv("DB_HOST", "localhost")
        port = int(os.getenv("DB_PORT", "5432"))
        database_name = os.getenv("DB_NAME")

        if not username or not password or not database_name:
            raise ValueError("Missing database configuration in .env")

        pool_size = int(os.getenv("DB_POOL_SIZE", "10"))
        max_overflow = int(os.getenv("DB_MAX_OVERFLOW", "20"))
        pool_timeout = int(os.getenv("DB_POOL_TIMEOUT", "10"))
        pool_recycle = int(os.getenv("DB_POOL_RECYCLE", "1800"))
        connect_timeout = int(os.getenv("DB_CONNECT_TIMEOUT", "5"))

        database_url = URL.create(
            drivername="postgresql+psycopg",
            username=username,
            password=password,
            host=host,
            port=port,
            database=database_name,
        )

        _engine = create_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            pool_recycle=pool_recycle,
            connect_args={"connect_timeout": connect_timeout},
        )
        return _engine


def dispose_database_engine() -> None:
    """Dispose the shared engine gracefully during application shutdown."""
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.dispose()
            _engine = None
