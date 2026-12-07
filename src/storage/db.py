"""Database connection and session management.

The backend is chosen by the ``DATABASE_URL`` environment variable
(e.g. ``postgresql://user:pass@host:5432/tokenselect``). When unset, a local
SQLite file (./tokenselect.db) is used.
"""

import os
from contextlib import contextmanager
from typing import Iterator, Optional

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

DEFAULT_DATABASE_URL = "sqlite:///./tokenselect.db"


def get_database_url() -> str:
    """Resolve the database URL from the environment."""
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


def _enable_sqlite_foreign_keys(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_pragma(dbapi_connection, _record):  # pragma: no cover - trivial
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class Database:
    """Database manager."""

    def __init__(self, url: Optional[str] = None):
        self._url = url
        self.engine: Optional[Engine] = None
        self.SessionLocal: Optional[sessionmaker] = None

    @property
    def url(self) -> str:
        return self._url or get_database_url()

    def connect(self, url: Optional[str] = None) -> "Database":
        """Initialize (or re-initialize) the database connection."""
        if url:
            self._url = url
        if self.engine is not None:
            self.engine.dispose()

        kwargs = {"echo": os.getenv("SQL_ECHO", "false").lower() == "true"}
        if self.url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in self.url or self.url == "sqlite://":
                from sqlalchemy.pool import StaticPool
                kwargs["poolclass"] = StaticPool

        self.engine = create_engine(self.url, **kwargs)
        if self.url.startswith("sqlite"):
            _enable_sqlite_foreign_keys(self.engine)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        return self

    def create_tables(self) -> "Database":
        if self.engine is None:
            self.connect()
        Base.metadata.create_all(bind=self.engine)
        self._add_missing_columns()
        return self

    def _add_missing_columns(self) -> None:
        """Add columns that were added to the models after this database was created.

        Only additive, nullable columns are handled (every schema change so far). Anything else
        needs a real migration, so it is reported instead of guessed.
        """
        inspector = inspect(self.engine)
        quote = self.engine.dialect.identifier_preparer.quote
        with self.engine.begin() as conn:
            for table in Base.metadata.sorted_tables:
                existing = {c['name'] for c in inspector.get_columns(table.name)}
                for column in table.columns:
                    if column.name in existing:
                        continue
                    if not column.nullable:
                        raise RuntimeError(
                            f'Database is missing required column {table.name}.{column.name}; '
                            'recreate it or migrate it by hand'
                        )
                    column_type = column.type.compile(dialect=self.engine.dialect)
                    conn.execute(text(f'ALTER TABLE {quote(table.name)} ADD COLUMN {quote(column.name)} {column_type}'))

    def get_session(self) -> Session:
        if self.SessionLocal is None:
            self.connect()
        return self.SessionLocal()

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        session = self.get_session()
        try:
            yield session
        finally:
            session.close()

    def close(self) -> None:
        if self.engine is not None:
            self.engine.dispose()


# Global database instance
db = Database()


def init_db(url: Optional[str] = None) -> Database:
    """Connect and create tables."""
    db.connect(url).create_tables()
    return db


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a session."""
    session = db.get_session()
    try:
        yield session
    finally:
        session.close()
