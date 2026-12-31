"""Student data is for people who take part in the same event."""
from __future__ import annotations

import pytest

from backend.models import Criterion, Evaluation, EvaluationScore


@pytest.fixture()
def stranger(api, room):
    """Registered, but in no event."""
    return api.register("stranger", "Sam Stranger")


def students(client, user, **params):
    r = client.get("/api/students", headers=user["headers"], params=params)
    assert r.status_code == 200, r.text
    return sorted(u["nickname"] for u in r.json())


def participants(client, user, event):
    return client.get(f"/api/events/{event['id']}/participants", headers=user["headers"])


@pytest.fixture()
def no_event_rating(client, api, room, db):
    """Alice rated Bob outside any event, as the first versions allowed."""
    criterion = Criterion(name="General", max_score=10)
    row = Evaluation(rater_id=room["alice"]["id"], target_id=room["bob"]["id"], comment="secret-comment")
    db.add_all([criterion, row])
    db.flush()
    db.add(EvaluationScore(evaluation_id=row.id, criterion_id=criterion.id, score=4))
    db.commit()
    return criterion.id


def reads(client, user, target):
    """Every place that shows a rating without naming an event."""
    get = lambda url, **params: client.get(url, headers=user["headers"], params=params)
    return [
        get("/api/results").json(),
        get("/api/results/detail", key=f"u:{target['id']}").json(),
        get(f"/api/students/{target['id']}/evaluations").json(),
        get("/api/results/export/csv").content.decode("utf-8-sig").splitlines()[1:],
    ]


def test_a_stranger_sees_no_students(client, api, room, stranger):
    assert students(client, stranger) == []
    assert students(client, stranger, q="Bob") == []
    assert students(client, stranger, group="G-1") == []


def test_students_are_those_who_share_an_event(client, api, room, stranger):
    other = api.event("Other event")
    carol = api.register("carol")
    api.join(other, room["bob"], carol)
    assert students(client, room["alice"]) == ["bob"]
    assert students(client, room["bob"]) == ["alice", "carol"]
    # Two shared events do not list a person twice.
    api.join(other, room["alice"])
    assert students(client, room["alice"]) == ["bob", "carol"]


def test_leaving_an_event_closes_its_lists(client, api, room):
    r = client.post(f"/api/events/{room['event']['id']}/leave", headers=room["alice"]["headers"])
    assert r.status_code == 200
    assert students(client, room["alice"]) == []
    assert participants(client, room["alice"], room["event"]).status_code == 403


def test_the_participant_list_is_for_participants(client, api, room, stranger):
    r = participants(client, stranger, room["event"])
    assert (r.status_code, r.json()["code"]) == (403, "join_first")
    assert "Bob Example" not in r.text
    r = participants(client, room["alice"], room["event"])
    assert sorted(p["nickname"] for p in r.json()) == ["alice", "bob"]
    assert participants(client, stranger, {"id": 9999}).status_code == 404


def test_public_ratings_do_not_open_the_participant_list(client, api, room, stranger):
    api.admin("PATCH", f"/api/admin/events/{room['event']['id']}", json={"ratings_public": True})
    assert participants(client, stranger, room["event"]).status_code == 403
    assert students(client, stranger) == []


def test_the_administrator_still_sees_everyone(api, room, stranger):
    listed = api.admin("GET", f"/api/admin/events/{room['event']['id']}/participants").json()
    assert sorted(p["nickname"] for p in listed) == ["alice", "bob"]
    assert api.admin("GET", "/api/admin/users").json()["total"] == 3


def test_a_rating_without_an_event_is_for_the_two_people_in_it(client, api, room, stranger, no_event_rating):
    carol = api.register("carol")
    api.join(room["event"], carol)
    assert all(reads(client, room["alice"], room["bob"]))
    assert all(reads(client, room["bob"], room["bob"]))
    assert not any(reads(client, stranger, room["bob"]))
    assert not any(reads(client, carol, room["bob"]))


def test_rating_without_an_event_does_not_reveal_strangers(client, api, room, stranger, no_event_rating):
    """Otherwise a rating by number would show whose number it is."""
    def rate(user, target_id):
        return client.post(f"/api/students/{target_id}/evaluate", headers=user["headers"],
                           json={"scores": [{"criterion_id": no_event_rating, "score": 5}]})

    refused, missing = rate(stranger, room["bob"]["id"]), rate(stranger, 9999)
    assert (refused.status_code, refused.json()) == (missing.status_code, missing.json())
    assert refused.json()["code"] == "student_not_found"
    assert not any(reads(client, stranger, room["bob"]))
    assert rate(room["alice"], room["bob"]["id"]).status_code == 200


def test_disabled_accounts_are_not_offered_for_rating(client, api, room):
    api.admin("PATCH", f"/api/admin/users/{room['bob']['id']}", json={"is_active": False})
    listed = participants(client, room["alice"], room["event"]).json()
    assert [p["nickname"] for p in listed] == ["alice"]
    listed = api.admin("GET", f"/api/admin/events/{room['event']['id']}/participants").json()
    assert len(listed) == 2  # the administrator still sees everyone


def test_a_disabled_participant_typed_by_name_gets_a_fitting_answer(client, api, room):
    assert api.evaluate_name(room["alice"], "Bob Example", room["event"]).json()["code"] == "in_participant_list"
    api.admin("PATCH", f"/api/admin/users/{room['bob']['id']}", json={"is_active": False})
    refused = api.evaluate_name(room["alice"], "bob  example", room["event"])
    assert (refused.status_code, refused.json()["code"]) == (400, "participant_disabled")
    # A namesake who can be rated is on the list.
    api.join(room["event"], api.register("bob2", "Bob Example"))
    assert api.evaluate_name(room["alice"], "Bob Example", room["event"]).json()["code"] == "in_participant_list"
