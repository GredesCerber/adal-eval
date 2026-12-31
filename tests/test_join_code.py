"""Joining an event takes the code the administrator gave out."""
from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import event as sa_event, insert

from backend.database import SessionLocal, engine
from backend.models import AuditLog, EventParticipant

ALPHABET = set("ABCDEFGHJKMNPQRSTUVWXYZ23456789")
CODE = "TRAM47"


@pytest.fixture(autouse=True)
def fresh_limiter():
    from backend import limiter

    limiter.reset()
    yield
    limiter.reset()


def join(client, user, event_id, code=None):
    body = None if code is None else {"code": code}
    return client.post(f"/api/events/{event_id}/join", headers=user["headers"], json=body)


def codes(api):
    return {e["id"]: e["join_code"] for e in api.admin("GET", "/api/admin/events").json()}


@pytest.fixture()
def closed(api):
    """A participants-only event with a code, one participant who rated another, and an outsider."""
    event = api.event(join_code=CODE)
    alice = api.register("alice", "Alice Example")
    bob = api.register("bob", "Bob Example")
    for user in (alice, bob):
        assert join(api.client, user, event["id"], CODE).status_code == 200
    assert api.evaluate(alice, bob, event, 7, comment="secret-comment").status_code == 200
    return {"event": event, "alice": alice, "bob": bob, "outsider": api.register("olga", "Olga Outsider")}


def test_a_new_event_gets_a_random_readable_code_unless_asked_for_none(client, api):
    made = [api.admin("POST", "/api/admin/events", json={"name": f"Event {i}"}).json()["id"] for i in range(5)]
    open_event = api.event("Open")
    found = codes(api)
    assert all(len(found[i]) == 6 and set(found[i]) <= ALPHABET for i in made)
    assert len({found[i] for i in made}) == 5
    assert found[open_event["id"]] is None


def test_without_the_code_nobody_joins_or_reads_the_ratings(client, api, closed):
    event_id, outsider = closed["event"]["id"], closed["outsider"]
    for code, expected in ((None, "join_code_required"), ("", "join_code_required"), ("NOPE22", "join_code_wrong")):
        r = join(client, outsider, event_id, code)
        assert (r.status_code, r.json()["code"]) == (400, expected)
    headers = outsider["headers"]
    assert client.get("/api/results", headers=headers, params={"event_id": event_id}).json() == []
    assert client.get(f"/api/students/{closed['bob']['id']}/evaluations", headers=headers).json() == []
    assert api.evaluate(outsider, closed["bob"], closed["event"]).status_code == 403


def test_case_and_spaces_do_not_matter_and_leaving_asks_again(client, closed):
    event_id, outsider = closed["event"]["id"], closed["outsider"]
    assert join(client, outsider, event_id, " tra m-47 ").status_code == 200
    assert client.post(f"/api/events/{event_id}/leave", headers=outsider["headers"]).status_code == 200
    assert join(client, outsider, event_id).json()["code"] == "join_code_required"


def test_guessing_is_limited_per_account(client, api, closed):
    event_id, outsider = closed["event"]["id"], closed["outsider"]
    for _ in range(10):
        assert join(client, outsider, event_id, "NOPE22").status_code == 400
    assert join(client, outsider, event_id, CODE).status_code == 429
    assert join(client, api.register("carl"), event_id, CODE).status_code == 200


def test_the_administrator_sets_replaces_and_removes_the_code(client, api, closed):
    event_id, url = closed["event"]["id"], f"/api/admin/events/{closed['event']['id']}"
    fresh = api.admin("GET", "/api/admin/events/new-join-code").json()["join_code"]
    assert len(fresh) == 6 and set(fresh) <= ALPHABET
    assert api.admin("PATCH", url, json={"join_code": fresh.lower()}).status_code == 200
    assert codes(api)[event_id] == fresh
    assert api.admin("PATCH", url, json={"name": "Renamed"}).status_code == 200
    assert codes(api)[event_id] == fresh
    # Replacing the code removes nobody.
    assert client.get("/api/results", headers=closed["alice"]["headers"], params={"event_id": event_id}).json()
    for bad in ("abc", "ABC$%^123", "A" * 13):
        r = api.admin("PATCH", url, json={"join_code": bad})
        assert (r.status_code, r.json()["code"]) == (400, "join_code_invalid")
    assert api.admin("PATCH", url, json={"join_code": ""}).status_code == 200
    assert codes(api)[event_id] is None
    assert join(client, closed["outsider"], event_id).status_code == 200


def test_the_administrator_adds_people_without_the_code(client, api, closed):
    url = f"/api/admin/events/{closed['event']['id']}/participants"
    assert api.admin("POST", url, json={"user_id": closed["outsider"]["id"]}).status_code == 200
    assert api.admin("POST", url, json={"user_id": closed["outsider"]["id"]}).json()["code"] == "already_joined"
    assert client.post(url, json={"user_id": closed["outsider"]["id"]},
                       headers=closed["alice"]["headers"]).status_code == 401


def test_the_code_never_reaches_students_exports_or_the_audit_log(client, api, closed, db):
    event_id = closed["event"]["id"]
    api.admin("PATCH", f"/api/admin/events/{event_id}", json={"join_code": "KEEP99"})
    seen = []
    for user in (closed["alice"], closed["outsider"]):
        for url in ("/api/events?active_only=false", f"/api/events/{event_id}", f"/api/events/{event_id}/participants",
                    "/api/results", "/api/results/export/csv"):
            seen.append(client.get(url, headers=user["headers"]).text)
        sheet = load_workbook(io.BytesIO(client.get("/api/results/export/xlsx", headers=user["headers"]).content)).active
        seen.append(repr(list(sheet.values)))
    seen.append(join(client, closed["outsider"], event_id, "NOPE22").text)
    seen += [f"{log.before_json}{log.after_json}" for log in db.query(AuditLog).all()]
    assert not [text for text in seen if "KEEP99" in text or "NOPE22" in text or CODE in text]
    flags = client.get("/api/events", headers=closed["outsider"]["headers"]).json()
    assert [e["needs_code"] for e in flags] == [True]


def test_two_joins_at_once_answer_already_joined(client, api, db):
    event = api.event()
    alice = api.register("alice")

    def join_first(session, *_):
        # The other request commits between this one's check and its insert.
        with engine.begin() as connection:
            connection.execute(insert(EventParticipant).values(event_id=event["id"], user_id=alice["id"]))

    sa_event.listen(SessionLocal, "before_flush", join_first)
    try:
        r = join(client, alice, event["id"])
    finally:
        sa_event.remove(SessionLocal, "before_flush", join_first)
    assert (r.status_code, r.json()["code"]) == (400, "already_joined")
    assert db.query(EventParticipant).filter_by(event_id=event["id"], user_id=alice["id"]).count() == 1
