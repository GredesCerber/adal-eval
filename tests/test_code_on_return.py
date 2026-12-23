"""An event that comes back from the archive without a join code gets one."""
from __future__ import annotations

import logging

import pytest

from backend.models import AuditLog, Event


def view(api, event_id):
    return next(e for e in api.admin("GET", "/api/admin/events").json() if e["id"] == event_id)


def patch(api, event_id, **body):
    r = api.admin("PATCH", f"/api/admin/events/{event_id}", json=body)
    assert r.status_code == 200
    return r.json()


@pytest.fixture()
def archived(api, room):
    """An archived event without a code and with two participants."""
    patch(api, room["event"]["id"], is_active=False)
    assert view(api, room["event"]["id"])["join_code"] is None
    return room


# Pages opened before the code column was added send an empty code with every save.
@pytest.mark.parametrize("body", [{}, {"join_code": ""}], ids=["code left out", "empty code sent"])
def test_coming_back_from_the_archive_gives_a_code(client, api, archived, body):
    event_id = archived["event"]["id"]
    assert patch(api, event_id, is_active=True, **body)["join_code_created"] is True
    event = view(api, event_id)
    assert event["is_active"] and len(event["join_code"]) == 6
    assert event["join_code_from_upgrade"] is False

    # Participants stay, newcomers need the code.
    people = client.get(f"/api/events/{event_id}/participants", headers=archived["alice"]["headers"])
    assert len(people.json()) == 2
    newcomer = api.register("newcomer")["headers"]
    assert client.post(f"/api/events/{event_id}/join", headers=newcomer).json()["code"] == "join_code_required"
    assert client.post(f"/api/events/{event_id}/join", headers=newcomer,
                       json={"code": event["join_code"]}).status_code == 200


def test_an_existing_code_stays_however_often_the_event_is_switched(api, archived):
    event_id = archived["event"]["id"]
    patch(api, event_id, is_active=True)
    code = view(api, event_id)["join_code"]
    for active in (True, False, False, True, True):
        assert patch(api, event_id, is_active=active)["join_code_created"] is False
        assert view(api, event_id)["join_code"] == code


def test_a_code_typed_while_switching_on_is_used(api, archived):
    event_id = archived["event"]["id"]
    assert patch(api, event_id, is_active=True, join_code="MINE22")["join_code_created"] is False
    assert view(api, event_id)["join_code"] == "MINE22"


def test_taking_the_code_away_in_the_same_save_is_a_choice(api):
    event_id = api.event(join_code="MINE22")["id"]
    patch(api, event_id, is_active=False)
    assert patch(api, event_id, is_active=True, join_code="")["join_code_created"] is False
    assert view(api, event_id)["join_code"] is None


def test_only_coming_back_gives_a_code(api, archived, room):
    event_id = archived["event"]["id"]
    patch(api, event_id, name="Renamed in the archive")
    assert view(api, event_id)["join_code"] is None

    # An event the administrator opened stays open while it is active.
    patch(api, event_id, is_active=True)
    patch(api, event_id, join_code="")
    assert patch(api, event_id, is_active=True, name="Renamed")["join_code_created"] is False
    assert view(api, event_id)["join_code"] is None


def test_two_administrators_at_once_get_one_code(api, archived, db, monkeypatch):
    """The other request finishes after this one has read the event."""
    from backend.routes import events

    event_id = archived["event"]["id"]

    def slow_code():
        db.query(Event).filter_by(id=event_id).update({"is_active": True, "join_code": "FIRST2"})
        db.commit()
        return "SECND2"

    monkeypatch.setattr(events, "new_code", slow_code)
    assert patch(api, event_id, is_active=True)["join_code_created"] is False
    assert view(api, event_id)["join_code"] == "FIRST2"


def test_a_code_removed_by_someone_else_meanwhile_is_replaced(api, db, monkeypatch):
    from backend.routes import events

    event_id = api.event(join_code="MINE22")["id"]
    patch(api, event_id, is_active=False)

    def slow_code():
        db.query(Event).filter_by(id=event_id).update({"join_code": None})
        db.commit()
        return "SECND2"

    monkeypatch.setattr(events, "new_code", slow_code)
    assert patch(api, event_id, is_active=True)["join_code_created"] is True
    assert view(api, event_id)["join_code"] == "SECND2"


def test_the_new_code_is_written_to_no_log(client, api, archived, db, caplog, capfd):
    event_id = archived["event"]["id"]
    with caplog.at_level(logging.DEBUG):
        answer = patch(api, event_id, is_active=True)
    printed = capfd.readouterr()
    code = view(api, event_id)["join_code"]
    logs = db.query(AuditLog).order_by(AuditLog.id).all()
    seen = caplog.text + printed.out + printed.err + str(answer) + "".join(f"{r.before_json}{r.after_json}" for r in logs)
    assert code and code not in seen
    assert '"has_join_code": true' in logs[-1].after_json and '"join_code_changed": true' in logs[-1].after_json
    for url in ("/api/events", f"/api/events/{event_id}"):
        assert code not in client.get(url, headers=archived["alice"]["headers"]).text
