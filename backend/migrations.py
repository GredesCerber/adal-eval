"""Additive schema changes for databases created by earlier versions. Nothing is removed."""
from __future__ import annotations

import json

from sqlalchemy import insert, inspect, select, text
from sqlalchemy.engine import Connection, Engine

from .models import AuditLog, normalize_full_name


def _fill_normalized_names(engine: Engine) -> None:
    """Rows typed by name are now looked up by this derived column, so it must match the name."""
    with engine.begin() as connection:
        rows = connection.execute(text(
            "SELECT id, target_name, target_name_normalized FROM evaluations WHERE target_name IS NOT NULL")).all()
        for row_id, name, stored in rows:
            if stored != normalize_full_name(name):
                connection.execute(text("UPDATE evaluations SET target_name_normalized = :value WHERE id = :id"),
                                   {"value": normalize_full_name(name), "id": row_id})


def _shown_to_everyone(state: str) -> bool:
    return bool(state) and json.loads(state).get("ratings_public") is True


def _opened_by_administrator(connection: Connection) -> set[int]:
    """Events the audit log shows being opened. Other edits repeat the flag and prove nothing."""
    log = AuditLog.__table__.c
    rows = connection.execute(
        select(log.entity_id, log.action, log.before_json, log.after_json)
        .where(log.actor_type == "admin", log.entity_type == "event", log.action.in_(("create", "update")))
    )
    return {
        event_id for event_id, action, before, after in rows
        if _shown_to_everyone(after) and (action == "create" or not _shown_to_everyone(before))
    }


def _close_events_opened_by_upgrade(engine: Engine, *, has_audit_log: bool) -> None:
    with engine.begin() as connection:
        opened = _opened_by_administrator(connection) if has_audit_log else set()
        public = connection.execute(text("SELECT id FROM events WHERE ratings_public")).scalars().all()
        for event_id in set(public) - opened:
            closed = connection.execute(
                text("UPDATE events SET ratings_public = FALSE WHERE id = :id AND ratings_public"), {"id": event_id})
            if has_audit_log and closed.rowcount:  # 0: another process started at the same time
                connection.execute(insert(AuditLog).values(
                    actor_type="system", action="update", entity_type="event", entity_id=event_id,
                    before_json=json.dumps({"ratings_public": True}), after_json=json.dumps({"ratings_public": False}),
                ))


def migrate(engine: Engine) -> None:
    inspector = inspect(engine)
    if "evaluations" in inspector.get_table_names():
        _fill_normalized_names(engine)
    if "events" not in inspector.get_table_names():
        return
    columns = {column["name"]: column for column in inspector.get_columns("events")}
    with engine.begin() as connection:
        if "ratings_public" not in columns:
            # Ratings of existing events stay with their participants until the administrator opens them.
            connection.execute(text("ALTER TABLE events ADD COLUMN ratings_public BOOLEAN NOT NULL DEFAULT FALSE"))
        if "join_code" not in columns:
            # Empty for events that already exist: joining them needs no code, as before.
            connection.execute(text("ALTER TABLE events ADD COLUMN join_code VARCHAR(16)"))
    # Earlier versions added the column with one of these defaults, which opened every existing event.
    if str(columns.get("ratings_public", {}).get("default")).upper() in ("TRUE", "1"):
        _close_events_opened_by_upgrade(engine, has_audit_log="audit_logs" in inspector.get_table_names())
