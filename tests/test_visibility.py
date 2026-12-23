"""Who may see the ratings of an event."""
from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import create_engine, text


@pytest.fixture()
def rated(api, room):
    api.evaluate(room["alice"], room["bob"], room["event"], 7, comment="secret-comment")
    room["outsider"] = api.register("outsider", "Olga Outsider")
    return room


def seen_by(client, user, rated):
    """Every place that shows who gave which score."""
    headers, event_id, bob = user["headers"], rated["event"]["id"], rated["bob"]["id"]
    get = lambda url, **params: client.get(url, headers=headers, params=params)
    return [
        get("/api/results", event_id=event_id).json(),
        get("/api/results").json(),
        get("/api/results/detail", key=f"u:{bob}", event_id=event_id).json(),
        get("/api/results/detail", key=f"u:{bob}").json(),
        get(f"/api/students/{bob}/evaluations", event_id=event_id).json(),
        get(f"/api/students/{bob}/evaluations").json(),
        get("/api/results/export/csv").content.decode("utf-8-sig").splitlines()[1:],
    ]


def test_a_new_event_shows_ratings_to_its_participants_only(client, rated):
    assert all(seen_by(client, rated["alice"], rated))
    assert not any(seen_by(client, rated["outsider"], rated))


def test_the_administrator_can_open_an_event_to_everyone(client, api, rated):
    r = api.admin("PATCH", f"/api/admin/events/{rated['event']['id']}", json={"ratings_public": True})
    assert r.status_code == 200, r.text
    assert all(seen_by(client, rated["outsider"], rated))


OLD_EVENTS = """
    CREATE TABLE events (id INTEGER PRIMARY KEY, name VARCHAR(200), description TEXT, is_active BOOLEAN,
                         created_at DATETIME, updated_at DATETIME);
    INSERT INTO events VALUES (1, 'Old event', '', 1, '2024-01-01', '2024-01-01');
"""


def old_database(tmp_path, script):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(script)
    connection.close()
    return path


def read(path, query):
    connection = sqlite3.connect(path)
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def upgrade(path):
    from backend.migrations import migrate

    engine = create_engine(f"sqlite:///{path.as_posix()}")
    migrate(engine)
    engine.dispose()


def test_an_older_database_gains_the_column_and_its_events_stay_closed(tmp_path):
    path = old_database(tmp_path, OLD_EVENTS)
    upgrade(path)
    upgrade(path)  # running it again changes nothing
    assert read(path, "SELECT name, ratings_public FROM events") == [("Old event", 0)]


@pytest.mark.parametrize("default", ["TRUE", "1"])
def test_events_an_earlier_upgrade_opened_are_closed_unless_the_administrator_opened_them(tmp_path, default):
    """The first version of this column opened every existing event by itself."""
    path = old_database(tmp_path, OLD_EVENTS + f"ALTER TABLE events ADD COLUMN ratings_public BOOLEAN NOT NULL DEFAULT {default};" + """
        INSERT INTO events VALUES (2, 'Renamed only', '', 1, '2024-01-01', '2024-01-01', 1);
        INSERT INTO events VALUES (3, 'Opened later', '', 1, '2024-01-01', '2024-01-01', 1);
        INSERT INTO events VALUES (4, 'Created open', '', 1, '2024-01-01', '2024-01-01', 1);
        CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, actor_type VARCHAR(32) NOT NULL, actor_user_id INTEGER,
                                 action VARCHAR(120) NOT NULL, entity_type VARCHAR(64) NOT NULL, entity_id INTEGER,
                                 before_json TEXT NOT NULL, after_json TEXT NOT NULL, created_at DATETIME NOT NULL,
                                 ip VARCHAR(64) NOT NULL);
        INSERT INTO audit_logs VALUES
            (1, 'admin', NULL, 'update', 'event', 2, '{"ratings_public": true}', '{"ratings_public": true}', '2026-12-22', ''),
            (2, 'admin', NULL, 'update', 'event', 3, '{"ratings_public": false}', '{"ratings_public": true}', '2026-12-22', ''),
            (3, 'admin', NULL, 'create', 'event', 4, '', '{"ratings_public": true}', '2026-12-22', ''),
            (4, 'admin', NULL, 'create', 'criterion', 1, '', '{"ratings_public": true}', '2026-12-22', ''),
            (5, 'admin', NULL, 'delete', 'event', 1, '{"name": "x"}', '', '2026-12-22', '');
    """)
    upgrade(path)
    upgrade(path)
    assert read(path, "SELECT id, ratings_public FROM events ORDER BY id") == [(1, 0), (2, 0), (3, 1), (4, 1)]
    # Each closed event is noted in the audit log, once.
    assert read(path, "SELECT entity_id, action FROM audit_logs WHERE actor_type = 'system' "
                      "AND after_json LIKE '%ratings_public%' ORDER BY entity_id") == [
        (1, "update"), (2, "update")]


def test_an_event_opened_by_the_administrator_stays_open_after_a_restart(client, api, rated):
    from backend.database import engine
    from backend.migrations import migrate

    with engine.begin() as connection:  # the column as the earlier upgrade left it
        connection.execute(text("ALTER TABLE events DROP COLUMN ratings_public"))
        connection.execute(text("ALTER TABLE events ADD COLUMN ratings_public BOOLEAN NOT NULL DEFAULT TRUE"))
    assert all(seen_by(client, rated["outsider"], rated))
    migrate(engine)
    assert not any(seen_by(client, rated["outsider"], rated))

    api.admin("PATCH", f"/api/admin/events/{rated['event']['id']}", json={"ratings_public": True})
    migrate(engine)
    assert all(seen_by(client, rated["outsider"], rated))
