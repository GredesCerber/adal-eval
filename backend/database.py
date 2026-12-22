from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from .config import settings


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
# Values stay out of error messages: they include join codes, names and password hashes.
engine = create_engine(settings.database_url, connect_args=connect_args, hide_parameters=True)


if engine.dialect.name == "sqlite":
    # SQLite's own lower() only folds ASCII, which breaks case-insensitive search for Cyrillic.
    @event.listens_for(engine, "connect")
    def _register_unicode_lower(dbapi_connection, _record):
        dbapi_connection.create_function(
            "lower", 1, lambda value: value.lower() if isinstance(value, str) else value, deterministic=True
        )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
