from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from . import config

MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or config.DATABASE_URL, row_factory=dict_row)


@contextmanager
def transaction(conn):
    with conn.transaction():
        yield conn


def migrate(conn) -> list[str]:
    applied = []
    for f in sorted(MIGRATIONS.glob("*.sql")):
        conn.execute(f.read_text())
        applied.append(f.name)
    conn.commit()
    return applied
