"""An upgrade gives active events without a join code one, once."""
from __future__ import annotations

import logging
import sqlite3
import threading

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from backend.joincode import ALPHABET, LENGTH
from backend.migrations import migrate

# The tables as the first public version made them.
FIRST_VERSION = """
    CREATE TABLE events (id INTEGER PRIMARY KEY, name VARCHAR(200), description TEXT, is_active BOOLEAN,
                         created_at DATETIME, updated_at DATETIME);
    CREATE TABLE event_participants (id INTEGER PRIMARY KEY, event_id INTEGER, user_id INTEGER, created_at DATETIME);
    CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, actor_type VARCHAR(32) NOT NULL, actor_user_id INTEGER,
                             action VARCHAR(120) NOT NULL, entity_type VARCHAR(64) NOT NULL, entity_id INTEGER,
                             before_json TEXT NOT NULL, after_json TEXT NOT NULL, created_at DATETIME NOT NULL,
                             ip VARCHAR(64) NOT NULL);
    INSERT INTO events VALUES (1, 'Running', '', 1, '2024-01-01', '2024-01-01');
    INSERT INTO events VALUES (2, 'Also running', '', 1, '2024-01-01', '2024-01-01');
    INSERT INTO events VALUES (3, 'Archived', '', 0, '2024-01-01', '2024-01-01');
    INSERT INTO event_participants VALUES (1, 1, 7, '2024-01-01'), (2, 1, 8, '2024-01-01');
"""
# The version of 22 December already had the column, empty for these events.
WITH_COLUMN = FIRST_VERSION + """
    ALTER TABLE events ADD COLUMN ratings_public BOOLEAN NOT NULL DEFAULT FALSE;
    ALTER TABLE events ADD COLUMN join_code VARCHAR(16);
    INSERT INTO events VALUES (4, 'Has a code', '', 1, '2024-01-01', '2024-01-01', 0, 'KEEP99');
"""


def make(path, script):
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


def start(path):
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    try:
        migrate(engine)
    finally:
        engine.dispose()


def codes(path):
    return dict(read(path, "SELECT id, join_code FROM events"))


@pytest.mark.parametrize("script", [FIRST_VERSION, WITH_COLUMN], ids=["first version", "22 December"])
def test_active_events_get_a_code_once_and_nobody_is_removed(tmp_path, script):
    path = make(tmp_path / "old.db", script)
    people = read(path, "SELECT * FROM event_participants")
    start(path)
    found = codes(path)
    for event_id in (1, 2):
        assert len(found[event_id]) == LENGTH and set(found[event_id]) <= set(ALPHABET)
    assert found[1] != found[2]
    assert found[3] is None  # nobody can join it
    assert found.get(4) in (None, "KEEP99")
    assert read(path, "SELECT * FROM event_participants") == people

    log = read(path, "SELECT * FROM audit_logs ORDER BY id")
    start(path)
    assert codes(path) == found
    assert read(path, "SELECT * FROM audit_logs ORDER BY id") == log


def test_a_code_the_administrator_removed_does_not_come_back(tmp_path):
    path = make(tmp_path / "old.db", FIRST_VERSION)
    start(path)
    connection = sqlite3.connect(path)
    connection.execute("UPDATE events SET join_code = NULL WHERE id = 1")
    connection.commit()
    connection.close()
    start(path)
    assert codes(path)[1] is None


@pytest.mark.parametrize("script", [FIRST_VERSION, WITH_COLUMN], ids=["first version", "22 December"])
def test_two_starts_at_the_same_moment_make_one_code(tmp_path, script):
    for attempt in range(5):
        path = make(tmp_path / f"old{attempt}.db", script)
        together, failures = threading.Barrier(4), []

        def run():
            together.wait()
            try:
                start(path)
            except Exception as error:  # noqa: BLE001 - reported below
                failures.append(repr(error))

        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert failures == []
        assert read(path, "SELECT entity_id, count(*) FROM audit_logs WHERE actor_type = 'system' "
                          "GROUP BY entity_id") == [(1, 1), (2, 1)]
        settled = codes(path)
        start(path)
        assert codes(path) == settled


def test_the_codes_are_written_to_no_log(tmp_path, caplog, capfd):
    path = make(tmp_path / "old.db", FIRST_VERSION)
    with caplog.at_level(logging.DEBUG):
        start(path)
    printed = capfd.readouterr()
    seen = caplog.text + printed.out + printed.err + repr(read(path, "SELECT * FROM audit_logs"))
    made = [code for code in codes(path).values() if code]
    assert len(made) == 2 and not [code for code in made if code in seen]


def test_a_failed_query_does_not_show_its_values(client):
    from backend.database import engine

    with engine.connect() as connection, pytest.raises(OperationalError) as error:
        connection.execute(text("UPDATE missing_table SET join_code = :code"), {"code": "KEEP99"})
    assert "KEEP99" not in str(error.value)


def test_an_event_made_without_a_code_after_the_upgrade_stays_open(client, api):
    from backend.database import engine

    migrate(engine)
    event = api.event(join_code="")
    migrate(engine)
    listed = api.admin("GET", "/api/admin/events").json()
    assert [(e["id"], e["join_code"]) for e in listed] == [(event["id"], None)]


@pytest.fixture()
def upgraded(client, api, room):
    """A running event with two participants, as it looks after the upgrade."""
    from backend.database import engine

    with engine.begin() as connection:
        connection.execute(text("PRAGMA user_version = 0"))
    migrate(engine)
    return room


def admin_view(api, room):
    return next(e for e in api.admin("GET", "/api/admin/events").json() if e["id"] == room["event"]["id"])


def test_participants_stay_and_newcomers_need_the_code(client, api, upgraded):
    url = f"/api/events/{upgraded['event']['id']}"
    assert api.evaluate(upgraded["alice"], upgraded["bob"], upgraded["event"]).status_code == 200
    assert len(client.get(f"{url}/participants", headers=upgraded["alice"]["headers"]).json()) == 2

    newcomer = api.register("newcomer")
    r = client.post(f"{url}/join", headers=newcomer["headers"])
    assert (r.status_code, r.json()["code"]) == (400, "join_code_required")
    code = admin_view(api, upgraded)["join_code"]
    assert client.post(f"{url}/join", headers=newcomer["headers"], json={"code": code}).status_code == 200


def test_the_administrator_sees_where_the_code_came_from(client, api, upgraded):
    url = f"/api/admin/events/{upgraded['event']['id']}"
    assert admin_view(api, upgraded)["join_code_from_upgrade"] is True
    # Other edits keep the note; a code the administrator chose drops it.
    api.admin("PATCH", url, json={"name": "Renamed", "join_code": admin_view(api, upgraded)["join_code"]})
    assert admin_view(api, upgraded)["join_code_from_upgrade"] is True
    api.admin("PATCH", url, json={"join_code": "MINE22"})
    assert admin_view(api, upgraded)["join_code_from_upgrade"] is False
    fresh = api.event("Fresh", join_code="NEWW22")
    assert admin_view(api, {"event": fresh})["join_code_from_upgrade"] is False


def test_students_are_not_told_the_code_or_its_origin(client, api, upgraded):
    code = admin_view(api, upgraded)["join_code"]
    for user in (upgraded["alice"], api.register("newcomer")):
        for url in ("/api/events", f"/api/events/{upgraded['event']['id']}"):
            answer = client.get(url, headers=user["headers"]).text
            assert code not in answer and "from_upgrade" not in answer
