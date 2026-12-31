"""Results, details and exports follow accounts, not names."""
from __future__ import annotations

import csv
import io

import pytest

from backend.models import EvaluationScore


def rows(client, user, **params):
    r = client.get("/api/results", headers=user["headers"], params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_namesakes_keep_separate_rows_and_details(client, api):
    event = api.event()
    rater = api.register("rater", "Rater Example")
    first = api.register("first", "Alex Example")
    second = api.register("second", "Alex Example")
    api.join(event, rater, first, second)
    api.evaluate(rater, first, event, 4)
    api.evaluate(rater, second, event, 10)

    table = rows(client, rater, event_id=event["id"])
    assert sorted((r["student_id"], r["overall_mean"]) for r in table) == [(first["id"], 8.0), (second["id"], 20.0)]
    for row in table:
        details = client.get("/api/results/detail", headers=rater["headers"],
                             params={"key": row["key"], "event_id": event["id"]}).json()
        assert [d["total_score"] for d in details] == [row["overall_mean"]]
    exported = client.get("/api/results/export/csv", headers=rater["headers"]).content.decode("utf-8-sig")
    assert sorted(line["account_id"] for line in csv.DictReader(io.StringIO(exported))) == sorted(
        [str(first["id"]), str(second["id"])])


def test_renaming_an_account_does_not_move_it_into_an_external_row(client, api, room):
    event = room["event"]
    api.evaluate(room["alice"], room["bob"], event, 8)
    assert api.evaluate_name(room["alice"], "Guest Example", event, 2).status_code == 200
    r = client.patch("/api/me", headers=room["bob"]["headers"], json={"full_name": "Guest Example"})
    assert r.status_code == 200

    table = rows(client, room["alice"], event_id=event["id"])
    assert sorted((r["student_id"] is None, r["overall_mean"]) for r in table) == [(False, 16.0), (True, 4.0)]


def test_a_name_shared_by_two_participants_never_absorbs_an_external_rating(client, api, room, db):
    event = room["event"]
    assert api.evaluate_name(room["alice"], "Alex Example", event, 3).status_code == 200
    first = api.register("first", "Alex Example")
    second = api.register("second", "Alex Example")
    api.join(event, first, second)
    api.evaluate(room["alice"], first, event, 9)

    assert len(api.evaluations()) == 2
    assert db.query(EvaluationScore).count() == 4


@pytest.mark.parametrize("key", ["u:²", "u:99999999999999999999", "u:", "nonsense"])
def test_a_crafted_row_key_gives_an_empty_list(client, room, key):
    r = client.get("/api/results/detail", headers=room["alice"]["headers"], params={"key": key})
    assert (r.status_code, r.json()) == (200, [])


def test_a_legacy_row_without_a_stored_normalized_name_still_opens(client, api, room, db):
    from backend.database import engine
    from backend.migrations import migrate
    from backend.models import Evaluation

    api.evaluate_name(room["alice"], "Гость Примеров", room["event"], 5)
    db.query(Evaluation).update({Evaluation.target_name_normalized: None})
    db.commit()
    migrate(engine)
    row = rows(client, room["alice"], event_id=room["event"]["id"])[0]
    details = client.get("/api/results/detail", headers=room["alice"]["headers"],
                         params={"key": row["key"], "event_id": room["event"]["id"]}).json()
    assert len(details) == 1


def test_the_admin_list_gives_one_key_for_the_spellings_of_a_name(api, room):
    api.evaluate_name(room["alice"], "Guest Speaker", room["event"])
    api.evaluate_name(room["bob"], "guest  speaker", room["event"])
    api.evaluate(room["alice"], room["bob"], room["event"])
    names = {(e["target_name"], e["target_name_normalized"]) for e in api.evaluations()}
    assert names == {("Guest Speaker", "guest speaker"), ("guest  speaker", "guest speaker"), (None, None)}
