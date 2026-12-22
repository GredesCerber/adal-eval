"""Who may see the ratings of an event."""
from __future__ import annotations

import sqlite3

from sqlalchemy import create_engine, inspect

import pytest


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


def test_an_older_database_gains_the_column_and_keeps_its_events_open(tmp_path):
    from backend.migrations import migrate

    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE events (id INTEGER PRIMARY KEY, name VARCHAR(200), description TEXT, is_active BOOLEAN,
                             created_at DATETIME, updated_at DATETIME);
        INSERT INTO events VALUES (1, 'Old event', '', 1, '2024-01-01', '2024-01-01');
    """)
    connection.close()

    engine = create_engine(f"sqlite:///{path.as_posix()}")
    migrate(engine)
    migrate(engine)  # running it again changes nothing
    assert "ratings_public" in [c["name"] for c in inspect(engine).get_columns("events")]
    engine.dispose()
    connection = sqlite3.connect(path)
    assert connection.execute("SELECT name, ratings_public FROM events").fetchall() == [("Old event", 1)]
    connection.close()
