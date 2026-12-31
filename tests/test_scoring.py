from __future__ import annotations

from backend.models import Criterion, EvaluationScore


def results(client, user, **params):
    r = client.get("/api/results", headers=user["headers"], params=params)
    assert r.status_code == 200, r.text
    return {row["display_name"]: row for row in r.json()}


def test_scores_are_averaged_and_counted(client, api, room):
    carol = api.register("carol")
    api.join(room["event"], carol)
    assert api.evaluate(room["alice"], room["bob"], room["event"], 6).status_code == 200
    assert api.evaluate(carol, room["bob"], room["event"], 10).status_code == 200

    row = results(client, room["alice"], event_id=room["event"]["id"])["Bob Example"]
    assert row["criteria"] == {"Quality": 8.0, "Teamwork": 8.0}
    assert row["overall_mean"] == 16.0
    assert row["raters_count"] == 2


def test_second_evaluation_updates_the_first(client, api, room):
    first = api.evaluate(room["alice"], room["bob"], room["event"], 5).json()
    second = api.evaluate(room["alice"], room["bob"], room["event"], 9).json()
    assert second == {"id": first["id"], "updated": True}
    assert len(api.evaluations()) == 1


def rate_with(client, rater, target, event, scores: dict):
    return client.post(
        f"/api/students/{target['id']}/evaluate", headers=rater["headers"],
        json={"event_id": event["id"], "scores": [{"criterion_id": c, "score": s} for c, s in scores.items()]},
    )


def stored_scores(api) -> dict:
    assert len(api.evaluations()) == 1
    return {s["criterion_id"]: s["score"] for s in api.evaluations()[0]["scores"]}


def test_a_criterion_set_to_not_rated_loses_its_score(client, api, room):
    quality, teamwork = room["event"]["criteria"]
    api.evaluate(room["alice"], room["bob"], room["event"], 3)
    assert rate_with(client, room["alice"], room["bob"], room["event"], {quality: None, teamwork: 8}).status_code == 200

    row = results(client, room["alice"], event_id=room["event"]["id"])["Bob Example"]
    assert row["criteria"] == {"Quality": None, "Teamwork": 8.0}
    history = client.get(f"/api/students/{room['bob']['id']}/evaluations", headers=room["alice"]["headers"]).json()
    assert [(s["criterion_id"], s["score"]) for s in history[0]["scores"]] == [(teamwork, 8.0)]


def test_a_criterion_left_out_of_an_update_keeps_its_score(client, api, room, db):
    quality, teamwork = room["event"]["criteria"]
    api.evaluate(room["alice"], room["bob"], room["event"], 3)
    # An older version let the maximum go below a stored score: the form shows no choice for it and sends nothing.
    db.query(Criterion).filter_by(id=quality).update({"max_score": 2})
    db.commit()
    assert rate_with(client, room["alice"], room["bob"], room["event"], {teamwork: 8}).status_code == 200
    assert stored_scores(api) == {quality: 3.0, teamwork: 8.0}


def test_the_maximum_does_not_go_below_a_given_score(api, room, db):
    quality, _ = room["event"]["criteria"]
    url = f"/api/admin/criteria/{quality}"
    maximum = lambda: {c["id"]: c["max_score"] for c in api.admin("GET", "/api/admin/criteria").json()}[quality]
    assert api.admin("PATCH", url, json={"max_score": 5}).status_code == 200  # nobody is rated yet
    api.admin("PATCH", url, json={"max_score": 10})
    api.evaluate(room["alice"], room["bob"], room["event"], 7)
    api.evaluate(room["bob"], room["alice"], room["event"], 3)

    r = api.admin("PATCH", url, json={"name": "Renamed", "max_score": 6})
    assert (r.status_code, r.json()["code"], r.json()["params"]) == (400, "max_below_scores", {"score": 7})
    assert maximum() == 10
    assert api.admin("PATCH", url, json={"max_score": 7}).status_code == 200
    assert maximum() == 7

    # A maximum that an older version lowered: the other fields can still be saved, and it can be raised.
    db.query(Criterion).filter_by(id=quality).update({"max_score": 5})
    db.commit()
    assert api.admin("PATCH", url, json={"name": "Quality", "max_score": 5}).status_code == 200
    assert api.admin("PATCH", url, json={"max_score": 7}).status_code == 200


def test_a_score_without_its_rating_does_not_hold_the_maximum(api, room, db):
    quality, _ = room["event"]["criteria"]
    api.evaluate(room["alice"], room["bob"], room["event"], 4)
    db.add(EvaluationScore(evaluation_id=9999, criterion_id=quality, score=9))
    db.commit()
    url = f"/api/admin/criteria/{quality}"
    assert api.admin("PATCH", url, json={"max_score": 5}).status_code == 200
    assert api.admin("PATCH", url, json={"max_score": 3}).json()["params"] == {"score": 4}


def test_a_criterion_switched_on_again_keeps_its_score(client, api, room):
    quality, teamwork = room["event"]["criteria"]
    api.evaluate(room["alice"], room["bob"], room["event"], 3)
    # The form was opened while the criterion was off, and saved after it was switched on again.
    api.admin("PATCH", f"/api/admin/criteria/{quality}", json={"active": False})
    api.admin("PATCH", f"/api/admin/criteria/{quality}", json={"active": True})
    assert rate_with(client, room["alice"], room["bob"], room["event"], {teamwork: 8}).status_code == 200
    assert stored_scores(api) == {quality: 3.0, teamwork: 8.0}


def test_an_earlier_rating_by_name_keeps_the_scores_that_are_not_sent(client, api, room):
    quality, teamwork = room["event"]["criteria"]
    carol = api.register("carol", "Carol Example")
    assert api.evaluate_name(room["alice"], "Carol Example", room["event"], 4).status_code == 200
    api.join(room["event"], carol)
    # A form that did not show the earlier rating sends only what was chosen in it.
    assert rate_with(client, room["alice"], carol, room["event"], {teamwork: 9}).status_code == 200
    assert stored_scores(api) == {quality: 4.0, teamwork: 9.0}


def test_not_rated_works_for_a_typed_name_too(client, api, room):
    quality, teamwork = room["event"]["criteria"]
    api.evaluate_name(room["alice"], "Guest Speaker", room["event"], 4)
    r = client.post(f"/api/events/{room['event']['id']}/evaluate", headers=room["alice"]["headers"],
                    json={"target_name": "Guest Speaker", "scores": [{"criterion_id": quality, "score": None},
                                                                     {"criterion_id": teamwork, "score": 9}]})
    assert r.status_code == 200
    assert stored_scores(api) == {teamwork: 9.0}


def forms(client, user, event, name):
    """What the rating form of a typed name opens with: rater, comment and scores of every rating."""
    r = client.get(f"/api/events/{event['id']}/evaluations", headers=user["headers"], params={"target_name": name})
    assert r.status_code == 200, r.text
    return {e["rater_id"]: (e["comment"], {s["criterion_id"]: s["score"] for s in e["scores"]}) for e in r.json()}


def test_the_ratings_of_a_typed_name_can_be_read_before_changing_them(client, api, room):
    quality, teamwork = room["event"]["criteria"]
    second = api.event("Second event", ("Design",))
    api.join(second, room["alice"], room["bob"])
    api.evaluate_name(room["alice"], "Guest Speaker", room["event"], 4, comment="Clear slides")
    api.evaluate_name(room["bob"], "guest speaker", room["event"], 6)
    api.evaluate_name(room["alice"], "Another Guest", room["event"], 9)
    api.evaluate_name(room["alice"], "Guest Speaker", second, 1)

    assert forms(client, room["alice"], room["event"], "  GUEST   speaker ") == {
        room["alice"]["id"]: ("Clear slides", {quality: 4.0, teamwork: 4.0}),
        room["bob"]["id"]: ("", {quality: 6.0, teamwork: 6.0}),
    }
    assert forms(client, room["alice"], second, "Guest Speaker") == {room["alice"]["id"]: ("", {second["criteria"][0]: 1.0})}
    assert forms(client, room["alice"], room["event"], "Bob Example") == {}
    assert forms(client, api.register("stranger"), room["event"], "Guest Speaker") == {}


def test_a_score_left_from_a_deleted_criterion_does_not_break_the_form_of_a_name(client, api, room, db):
    from backend.models import Evaluation, EvaluationScore

    quality, teamwork = room["event"]["criteria"]
    api.evaluate_name(room["alice"], "Guest Speaker", room["event"], 4)
    db.add(EvaluationScore(evaluation_id=db.query(Evaluation.id).scalar(), criterion_id=9999, score=1))
    db.commit()
    assert forms(client, room["alice"], room["event"], "Guest Speaker") == {room["alice"]["id"]: ("", {quality: 4.0, teamwork: 4.0})}


def test_the_form_of_an_account_opens_with_the_rating_that_saving_it_changes(client, api, room):
    carol = api.register("carol", "Carol Example")
    api.evaluate_name(room["alice"], "Carol Example", room["event"], 4, comment="Good questions")
    api.evaluate_name(room["bob"], "Carol Example", room["event"], 6)
    api.join(room["event"], carol)

    def shown(user):
        r = client.get(f"/api/students/{carol['id']}/evaluations", headers=user["headers"], params={"event_id": room["event"]["id"]})
        return [(e["rater_id"], e["comment"], [s["score"] for s in e["scores"]]) for e in r.json()]

    # Only the reader's own rating by name: saving takes that one over.
    assert shown(room["alice"]) == [(room["alice"]["id"], "Good questions", [4.0, 4.0])]
    assert shown(carol) == []
    # The rating by name belongs to the participant, not to another account of the same name.
    outside = api.register("outside", "Carol Example")
    r = client.get(f"/api/students/{outside['id']}/evaluations", headers=room["alice"]["headers"], params={"event_id": room["event"]["id"]})
    assert r.json() == []
    # With two participants of this name saving makes a new rating, so the form starts empty.
    api.join(room["event"], api.register("namesake", "Carol Example"))
    assert shown(room["alice"]) == []


def test_a_rating_needs_at_least_one_score(client, api, room):
    quality, teamwork = room["event"]["criteria"]
    api.evaluate(room["alice"], room["bob"], room["event"], 3)
    r = rate_with(client, room["alice"], room["bob"], room["event"], {quality: None, teamwork: None})
    assert (r.status_code, r.json()["code"]) == (400, "no_scores")
    r = client.post(f"/api/students/{room['bob']['id']}/evaluate", headers=room["alice"]["headers"],
                    json={"event_id": room["event"]["id"], "scores": [{"criterion_id": quality}]})
    assert r.status_code == 422  # "no score" has to be said, not implied
    assert stored_scores(api) == {quality: 3.0, teamwork: 3.0}


def test_updating_a_rating_keeps_the_scores_of_switched_off_criteria(api, room):
    quality, teamwork = room["event"]["criteria"]
    api.evaluate(room["alice"], room["bob"], room["event"], 3)
    api.admin("PATCH", f"/api/admin/criteria/{quality}", json={"active": False})
    without_quality = {"id": room["event"]["id"], "criteria": [teamwork]}
    assert api.evaluate(room["alice"], room["bob"], without_quality, 8).status_code == 200

    scores = {s["criterion_id"]: s["score"] for s in api.evaluations()[0]["scores"]}
    assert scores == {quality: 3.0, teamwork: 8.0}


def test_score_limits(client, api, room):
    assert api.evaluate(room["alice"], room["bob"], room["event"], 11).status_code == 400
    assert api.evaluate(room["alice"], room["bob"], room["event"], -1).status_code == 422
    assert api.evaluate(room["alice"], room["bob"], room["event"], 10).status_code == 200


def test_cannot_rate_yourself(api, room):
    assert api.evaluate(room["alice"], room["alice"], room["event"]).status_code == 400
    assert api.evaluate_name(room["alice"], "  alice   EXAMPLE ", room["event"]).status_code == 400


def test_empty_or_unknown_criteria_are_rejected(client, api, room):
    url = f"/api/students/{room['bob']['id']}/evaluate"
    headers = room["alice"]["headers"]
    event_id = room["event"]["id"]
    for scores in ([], [{"criterion_id": 9999, "score": 1}]):
        r = client.post(url, headers=headers, json={"event_id": event_id, "scores": scores})
        assert r.status_code == 400, scores
    assert api.evaluations() == []


def test_only_participants_can_rate_and_be_rated(api, room):
    outsider = api.register("outsider")
    assert api.evaluate(outsider, room["bob"], room["event"]).status_code == 403
    assert api.evaluate_name(outsider, "Guest Speaker", room["event"]).status_code == 403
    assert api.evaluate(room["alice"], outsider, room["event"]).status_code == 400


def test_participant_cannot_be_rated_a_second_time_by_name(api, room):
    r = api.evaluate_name(room["alice"], "bob example", room["event"])
    assert r.status_code == 400


def test_closed_event_cannot_be_changed_by_omitting_the_event(client, api, room):
    assert api.evaluate(room["alice"], room["bob"], room["event"], 9).status_code == 200
    api.admin("PATCH", f"/api/admin/events/{room['event']['id']}", json={"is_active": False})

    r = client.post(
        f"/api/students/{room['bob']['id']}/evaluate",
        headers=room["alice"]["headers"],
        json={"comment": "", "scores": [{"criterion_id": c, "score": 0} for c in room["event"]["criteria"]]},
    )
    assert r.status_code >= 400
    assert [s["score"] for s in api.evaluations()[0]["scores"]] == [9.0, 9.0]


def test_inactive_criteria_do_not_pull_the_total_to_zero(client, api, room):
    carol = api.register("carol")
    api.join(room["event"], carol)
    quality, teamwork = room["event"]["criteria"]
    only_teamwork = {"id": room["event"]["id"], "criteria": [teamwork]}
    api.evaluate(room["alice"], room["bob"], room["event"], 8)
    api.evaluate(carol, room["bob"], only_teamwork, 8)
    api.admin("PATCH", f"/api/admin/criteria/{teamwork}", json={"active": False})

    row = results(client, room["alice"], event_id=room["event"]["id"])["Bob Example"]
    assert row["overall_mean"] == 8.0


def test_group_and_name_search_ignore_case_for_cyrillic(client, api):
    event = api.event()
    rater = api.register("rater", "Анна Примерова", "ИС-31")
    target = api.register("target", "Пётр Образцов", "ИС-31")
    api.join(event, rater, target)
    api.evaluate(rater, target, event)

    assert results(client, rater, event_id=event["id"], group="ис-31")
    found = client.get("/api/students", headers=rater["headers"], params={"q": "образцов"}).json()
    assert [u["nickname"] for u in found] == ["target"]
    found = api.admin("GET", "/api/admin/users", params={"group": "ис", "q": "пётр"}).json()
    assert found["total"] == 1


def test_student_history_can_be_limited_to_one_event(client, api, room):
    second = api.event("Second event", ("Design",))
    api.join(second, room["alice"], room["bob"])
    api.evaluate(room["alice"], room["bob"], room["event"], 7)
    api.evaluate(room["alice"], room["bob"], second, 3)

    r = client.get(f"/api/students/{room['bob']['id']}/evaluations",
                   headers=room["alice"]["headers"], params={"event_id": room["event"]["id"]})
    assert [s["score"] for s in r.json()[0]["scores"]] == [7.0, 7.0]


def test_same_criterion_name_in_two_events_keeps_both_values(client, api, room):
    second = api.event("Second event", ("Quality",))
    api.join(second, room["alice"], room["bob"])
    api.evaluate(room["alice"], room["bob"], room["event"], 7)
    api.evaluate(room["alice"], room["bob"], second, 3)

    row = results(client, room["alice"])["Bob Example"]
    assert sorted(v for k, v in row["criteria"].items() if k.startswith("Quality")) == [3.0, 7.0]


def test_results_export(client, api, room):
    api.evaluate(room["alice"], room["bob"], room["event"])
    csv_r = client.get("/api/results/export/csv", headers=room["alice"]["headers"])
    assert csv_r.status_code == 200
    assert "Bob Example" in csv_r.content.decode("utf-8-sig")
    xlsx_r = client.get("/api/results/export/xlsx", headers=room["alice"]["headers"])
    assert xlsx_r.status_code == 200 and xlsx_r.content[:2] == b"PK"


def test_anomaly_is_flagged_against_the_other_ratings(client, api):
    event = api.event(criteria=("Quality",))
    target = api.register("target", "Target Example")
    api.join(event, target)
    for index, score in enumerate([8, 8, 8, 8, 8, 8, 0]):
        rater = api.register(f"rater{index}")
        api.join(event, rater)
        api.evaluate(rater, target, event, score)

    row = results(client, target, event_id=event["id"])["Target Example"]
    assert row["anomaly_count"] == 1
    history = client.get(f"/api/students/{target['id']}/evaluations", headers=rater["headers"]).json()
    flagged = [s for e in history for s in e["scores"] if s["is_anomaly"]]
    assert [s["score"] for s in flagged] == [0.0]


def test_orphan_cleanup_script(client, api, room, db):
    api.evaluate(room["alice"], room["bob"], room["event"])
    db.add(EvaluationScore(evaluation_id=9999, criterion_id=room["event"]["criteria"][0], score=1.0))
    db.commit()

    from scripts.cleanup_orphan_scores import cleanup

    assert cleanup(apply=False) == 1
    assert cleanup(apply=True) == 1
    assert cleanup(apply=True) == 0
    assert db.query(EvaluationScore).count() == 2


def test_rating_by_name_before_joining_is_not_counted_twice(client, api, room):
    carol = api.register("carol", "Carol Example")
    assert api.evaluate_name(room["alice"], "Carol Example", room["event"], 4).status_code == 200
    api.join(room["event"], carol)
    assert api.evaluate(room["alice"], carol, room["event"], 9).status_code == 200

    assert len(api.evaluations()) == 1
    row = results(client, room["alice"], event_id=room["event"]["id"])["Carol Example"]
    assert (row["overall_mean"], row["student_id"]) == (18.0, carol["id"])
