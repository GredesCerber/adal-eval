"""Additive schema changes for databases created by earlier versions. Nothing is removed."""
from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from .models import normalize_full_name


def _fill_normalized_names(engine: Engine) -> None:
    """Rows typed by name are now looked up by this derived column, so it must match the name."""
    with engine.begin() as connection:
        rows = connection.execute(text(
            "SELECT id, target_name, target_name_normalized FROM evaluations WHERE target_name IS NOT NULL")).all()
        for row_id, name, stored in rows:
            if stored != normalize_full_name(name):
                connection.execute(text("UPDATE evaluations SET target_name_normalized = :value WHERE id = :id"),
                                   {"value": normalize_full_name(name), "id": row_id})


def migrate(engine: Engine) -> None:
    inspector = inspect(engine)
    if "evaluations" in inspector.get_table_names():
        _fill_normalized_names(engine)
    if "events" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("events")}
    with engine.begin() as connection:
        if "ratings_public" not in columns:
            # Events that already exist keep showing their ratings to every signed-in user.
            connection.execute(text("ALTER TABLE events ADD COLUMN ratings_public BOOLEAN NOT NULL DEFAULT TRUE"))
        if "join_code" not in columns:
            # Empty for events that already exist: joining them needs no code, as before.
            connection.execute(text("ALTER TABLE events ADD COLUMN join_code VARCHAR(16)"))
