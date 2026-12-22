"""Additive schema changes for databases created by earlier versions. Nothing is removed."""
from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def migrate(engine: Engine) -> None:
    inspector = inspect(engine)
    if "events" not in inspector.get_table_names():
        return
    if "ratings_public" not in {column["name"] for column in inspector.get_columns("events")}:
        # Events that already exist keep showing their ratings to every signed-in user.
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE events ADD COLUMN ratings_public BOOLEAN NOT NULL DEFAULT 1"))
