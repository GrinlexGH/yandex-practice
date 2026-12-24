from __future__ import annotations

import atexit
from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
from typing import Any

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DEFAULT_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"

_pool: ConnectionPool[Connection[dict[str, Any]]] | None = None


def _read_env_value(key: str, env_path: Path) -> str | None:
    if not env_path.is_file():
        return None
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        if k.strip() == key:
            value = v.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            return value
    return None


def get_database_url(env_path: Path | None = None) -> str:
    url = os.getenv("DATABASE_URL") or _read_env_value("DATABASE_URL", env_path or DEFAULT_ENV_PATH)
    if not url:
        raise RuntimeError(
            "Переменная DATABASE_URL не задана. Укажите её в окружении или в файле .env (см. .env.example)."
        )
    return url


@contextmanager
def get_connection(dsn: str | None = None) -> Iterator[Connection[dict[str, Any]]]:
    conninfo = dsn or get_database_url()
    with psycopg.connect(conninfo, row_factory=dict_row) as conn:
        yield conn


def create_pool(
    dsn: str | None = None,
    *,
    min_size: int = 1,
    max_size: int = 10,
    timeout: float = 30.0,
) -> ConnectionPool[Connection[dict[str, Any]]]:
    conninfo = dsn or get_database_url()
    return ConnectionPool(
        conninfo=conninfo,
        min_size=min_size,
        max_size=max_size,
        timeout=timeout,
        kwargs={"row_factory": dict_row},
        open=True,
    )


def get_pool(
    dsn: str | None = None,
    *,
    min_size: int = 1,
    max_size: int = 10,
) -> ConnectionPool[Connection[dict[str, Any]]]:
    global _pool
    if _pool is None or _pool.closed:
        _pool = create_pool(dsn=dsn, min_size=min_size, max_size=max_size)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None and not _pool.closed:
        _pool.close()
    _pool = None


atexit.register(close_pool)


@contextmanager
def pool_connection() -> Iterator[Connection[dict[str, Any]]]:
    with get_pool().connection() as conn:
        yield conn


def check_connection(dsn: str | None = None) -> bool:
    with get_connection(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 AS ok")
        row = cur.fetchone()
        return bool(row and row["ok"] == 1)
