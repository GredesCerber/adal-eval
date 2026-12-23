"""Additive schema changes for databases created by earlier versions. Nothing is removed."""
from __future__ import annotations

import json

from sqlalchemy import insert, inspect, select, text
from sqlalchemy.engine import Connection, Engine

from .joincode import new_code
from .models import AuditLog, normalize_full_name

# SQLite's own version number of the file: from this one on, open events have been given join codes.
CODES_GIVEN = 1


def _fill_normalized_names(connection: Connection) -> None:
    """Rows typed by name are now looked up by this derived column, so it must match the name."""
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


def _note(connection: Connection, event_id: int, before: dict, after: dict) -> None:
    connection.execute(insert(AuditLog).values(
        actor_type="system", action="update", entity_type="event", entity_id=event_id,
        before_json=json.dumps(before), after_json=json.dumps(after),
    ))


def _close_events_opened_by_upgrade(connection: Connection, *, has_audit_log: bool) -> None:
    opened = _opened_by_administrator(connection) if has_audit_log else set()
    public = connection.execute(text("SELECT id FROM events WHERE ratings_public")).scalars().all()
    for event_id in set(public) - opened:
        connection.execute(text("UPDATE events SET ratings_public = FALSE WHERE id = :id"), {"id": event_id})
        if has_audit_log:
            _note(connection, event_id, {"ratings_public": True}, {"ratings_public": False})


def _give_codes_to_open_events(connection: Connection, *, has_audit_log: bool) -> None:
    """Once per database: later the administrator may remove a code, and it must not come back."""
    if connection.exec_driver_sql("PRAGMA user_version").scalar_one() >= CODES_GIVEN:
        return
    open_events = connection.execute(text("SELECT id FROM events WHERE is_active AND join_code IS NULL")).scalars().all()
    for event_id in open_events:
        connection.execute(text("UPDATE events SET join_code = :code, join_code_auto = TRUE WHERE id = :id"),
                           {"code": new_code(), "id": event_id})
        if has_audit_log:
            _note(connection, event_id, {"has_join_code": False}, {"has_join_code": True})
    connection.exec_driver_sql(f"PRAGMA user_version = {CODES_GIVEN}")


def migrate(engine: Engine) -> None:
    with engine.connect() as connection:
        # Two processes may start together: the second one waits here and finds the work done.
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        _upgrade(connection)
        connection.commit()


def _upgrade(connection: Connection) -> None:
    inspector = inspect(connection)
    tables = inspector.get_table_names()
    if "evaluations" in tables:
        _fill_normalized_names(connection)
    if "events" not in tables:
        return
    has_audit_log = "audit_logs" in tables
    columns = {column["name"]: column for column in inspector.get_columns("events")}
    if "ratings_public" not in columns:
        # Ratings of existing events stay with their participants until the administrator opens them.
        connection.execute(text("ALTER TABLE events ADD COLUMN ratings_public BOOLEAN NOT NULL DEFAULT FALSE"))
    if "join_code" not in columns:
        connection.execute(text("ALTER TABLE events ADD COLUMN join_code VARCHAR(16)"))
    if "join_code_auto" not in columns:
        connection.execute(text("ALTER TABLE events ADD COLUMN join_code_auto BOOLEAN NOT NULL DEFAULT FALSE"))
    # Earlier versions added the column with one of these defaults, which opened every existing event.
    if str(columns.get("ratings_public", {}).get("default")).upper() in ("TRUE", "1"):
        _close_events_opened_by_upgrade(connection, has_audit_log=has_audit_log)
    _give_codes_to_open_events(connection, has_audit_log=has_audit_log)
