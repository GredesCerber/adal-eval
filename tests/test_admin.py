from __future__ import annotations

import datetime as dt
import io
import json
import zipfile

import pytest
from openpyxl import load_workbook

from backend.models import EvaluationScore, User


def audit(api) -> list:
    return api.admin("GET", "/api/admin/audit-logs").json()["items"]


def test_admin_user_lifecycle_is_audited(client, api):
    r = api.admin("POST", "/api/admin/users",
                  json={"nickname": "dana", "full_name": "Dana", "group": "G 2", "password": "pass-123456"})
    user_id = r.json()["id"]
    assert api.admin("PATCH", f"/api/admin/users/{user_id}", json={"is_active": False}).status_code == 200
    r = client.post("/api/auth/login", json={"nickname": "dana", "password": "pass-123456"})
    assert r.status_code == 401
    assert api.admin("DELETE", f"/api/admin/users/{user_id}").status_code == 200

    rows = [(a["action"], a["entity_type"]) for a in audit(api)]
    assert sorted(rows) == [("create", "user"), ("delete", "user"), ("update", "user")]
    assert "pass-123456" not in json.dumps(audit(api))


def test_score_correction_is_clamped_and_audited(api, room):
    api.evaluate(room["alice"], room["bob"], room["event"], 5)
    score_id = None
    from backend.database import SessionLocal

    with SessionLocal() as session:
        score_id = session.query(EvaluationScore.id).first()[0]
    r = api.admin("PATCH", f"/api/admin/evaluation-scores/{score_id}", json={"score": 99})
    assert r.json() == {"ok": True, "score": 10.0}
    entry = audit(api)[0]
    assert json.loads(entry["before_json"]) == {"score": 5.0}
    assert json.loads(entry["after_json"]) == {"score": 10.0}


def test_purge_is_limited_to_the_selected_event(api, room, db):
    second = api.event("Second event", ("Design",))
    api.join(second, room["alice"], room["bob"])
    api.evaluate(room["alice"], room["bob"], room["event"])
    api.evaluate(room["alice"], room["bob"], second)

    r = api.admin("DELETE", "/api/admin/evaluations", params={"event_id": room["event"]["id"]})
    assert r.json() == {"ok": True, "scores_deleted": 2, "evaluations_deleted": 1}
    assert len(api.evaluations(event_id=second["id"])) == 1
    assert db.query(EvaluationScore).count() == 1


def test_an_event_with_leftover_scores_can_be_deleted(api, room, db):
    """Older versions could leave scores whose rating or criterion is gone."""
    second = api.event("Second event", ("Design",))
    api.join(second, room["alice"], room["bob"])
    api.evaluate(room["alice"], room["bob"], room["event"])
    api.evaluate(room["alice"], room["bob"], second)
    rating = api.evaluations(event_id=room["event"]["id"])[0]["id"]
    db.add_all([EvaluationScore(evaluation_id=9999, criterion_id=room["event"]["criteria"][0], score=1),
                EvaluationScore(evaluation_id=rating, criterion_id=9999, score=1)])
    db.commit()

    r = api.admin("DELETE", f"/api/admin/events/{room['event']['id']}")
    assert (r.status_code, r.json()) == (200, {"ok": True})
    assert [s.criterion_id for s in db.query(EvaluationScore)] == second["criteria"]
    assert len(api.evaluations()) == 1


def test_delete_by_rater_removes_the_scores_too(api, room, db):
    api.evaluate(room["alice"], room["bob"], room["event"])
    url = f"/api/admin/evaluations/by-rater/{room['alice']['id']}/target/{room['bob']['id']}"
    assert api.admin("DELETE", url).json() == {"ok": True, "deleted": 1}
    assert db.query(EvaluationScore).count() == 0
    assert api.evaluate(room["alice"], room["bob"], room["event"]).status_code == 200


def test_deleting_an_event_removes_its_data(api, room, db):
    api.evaluate(room["alice"], room["bob"], room["event"])
    assert api.admin("DELETE", f"/api/admin/events/{room['event']['id']}").status_code == 200
    assert api.evaluations() == []
    assert db.query(EvaluationScore).count() == 0
    assert api.admin("GET", "/api/admin/criteria").json() == []


def test_deleting_a_criterion_removes_its_scores(api, room, db):
    api.evaluate(room["alice"], room["bob"], room["event"])
    r = api.admin("DELETE", f"/api/admin/criteria/{room['event']['criteria'][0]}")
    assert r.json() == {"ok": True, "deleted_scores": 1}
    assert db.query(EvaluationScore).count() == 1


def test_duplicate_criterion_in_one_event_is_rejected(api, room):
    r = api.admin("POST", f"/api/admin/events/{room['event']['id']}/criteria", json={"name": "Quality"})
    assert r.status_code == 400


def test_infinite_max_score_is_rejected(client, api, room):
    body = '{"event_id": %d, "name": "Huge", "max_score": Infinity}' % room["event"]["id"]
    r = api.admin("POST", "/api/admin/criteria", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def export_rows(api, kind: str, **params) -> list:
    r = api.admin("GET", f"/api/admin/evaluations/export/{kind}", params=params)
    assert r.status_code == 200, r.text
    if kind == "csv":
        import csv

        return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))[1:]
    sheet = load_workbook(io.BytesIO(r.content)).active
    return [list(row) for row in sheet.iter_rows(values_only=True)][1:]


def test_exports_include_external_participants(api, room):
    assert api.evaluate_name(room["alice"], "Guest Speaker", room["event"]).status_code == 200
    for kind in ("csv", "xlsx"):
        assert [row[0] for row in export_rows(api, kind)] == ["Guest Speaker"] * 2, kind


def test_exports_can_be_filtered_by_event(api, room):
    second = api.event("Second event", ("Design",))
    api.join(second, room["alice"], room["bob"])
    api.evaluate(room["alice"], room["bob"], room["event"])
    api.evaluate(room["alice"], room["bob"], second)
    for kind in ("csv", "xlsx"):
        assert [row[2] for row in export_rows(api, kind, event_id=second["id"])] == ["Design"], kind


def test_exports_neutralise_spreadsheet_formulas(client, api, room):
    payload = '=HYPERLINK("http://example.invalid","click")'
    assert api.evaluate_name(room["alice"], payload, room["event"], comment="+1+1").status_code == 200
    for kind in ("csv", "xlsx"):
        row = export_rows(api, kind)[0]
        assert row[0] == "'" + payload, kind
        assert row[9] == "'+1+1", kind
    r = client.get("/api/results/export/csv", headers=room["alice"]["headers"])
    assert "'=HYPERLINK" in r.content.decode("utf-8-sig")
    r = client.get("/api/results/export/xlsx", headers=room["alice"]["headers"])
    cell = load_workbook(io.BytesIO(r.content)).active["A2"]
    assert cell.data_type != "f" and cell.value == "'" + payload


def test_server_errors_do_not_leak_details(api, monkeypatch):
    from backend.routes import admin as admin_routes

    def boom(*args, **kwargs):
        raise RuntimeError("internal-detail-xyz")

    monkeypatch.setattr(admin_routes, "CriterionPublic", boom)
    api.event()
    r = api.admin("GET", "/api/admin/criteria")
    assert r.status_code == 500
    assert "internal-detail-xyz" not in r.text


def test_formula_hidden_after_a_separator_is_neutralised(api, room):
    # A spreadsheet set to ";" as the list separator splits the cell and would run the second half.
    assert api.evaluate_name(room["alice"], "x;=1+1", room["event"]).status_code == 200
    assert export_rows(api, "csv")[0][0] == "x;'=1+1"


def test_control_characters_do_not_break_the_exports(client, api, room):
    r = api.evaluate_name(room["alice"], "Guest\u0001Speaker\uffff", room["event"], comment="bell\u0007\ufffe")
    assert r.status_code == 200
    assert export_rows(api, "xlsx")[0][0] == "GuestSpeaker"
    assert client.get("/api/results/export/xlsx", headers=room["alice"]["headers"]).status_code == 200
    assert event_table(api, room["event"])["A2"].value == "GuestSpeaker"


def test_the_exports_show_a_dash_when_the_author_of_a_rating_is_gone(api, room, db):
    api.evaluate(room["alice"], room["bob"], room["event"])
    db.query(User).filter_by(id=room["alice"]["id"]).delete()
    db.commit()
    assert event_table(api, room["event"])["C2"].value == "\u2014"
    for kind in ("csv", "xlsx"):
        assert export_rows(api, kind)[0][1] == "\u2014", kind


def test_the_rating_list_declares_only_the_filters_it_applies(client):
    parameters = client.get("/openapi.json").json()["paths"]["/api/admin/evaluations"]["get"]["parameters"]
    assert {p["name"] for p in parameters} == {"event_id", "target_id", "rater_id", "limit", "offset"}


def event_table(api, event: dict, **params):
    r = api.admin("GET", "/api/admin/evaluations/export/table", params={"event_id": event["id"], **params})
    assert r.status_code == 200, r.text
    assert zipfile.is_zipfile(io.BytesIO(r.content))
    return load_workbook(io.BytesIO(r.content)).active


def test_the_event_table_lists_each_rating_with_numbers(api, room):
    quality, teamwork = room["event"]["criteria"]
    api.evaluate(room["alice"], room["bob"], room["event"], 7, comment="Good")
    api.evaluate_name(room["bob"], "Guest Speaker", {**room["event"], "criteria": [teamwork]}, 8)

    head, guest, bob = event_table(api, room["event"]).iter_rows(values_only=True)
    assert head == ("Participant", "Group", "Rated by", "Quality", "Teamwork", "Comment", "Date, UTC")
    assert guest[:6] == ("Guest Speaker", "\u2014", "Bob Example", None, 8, None)
    assert bob[:6] == ("Bob Example", "G-1", "Alice Example", 7, 7, "Good")
    assert isinstance(bob[6], dt.datetime)


def test_the_event_report_holds_numeric_averages_of_active_criteria(api, room):
    quality, teamwork = room["event"]["criteria"]
    carol = api.register("carol")
    api.join(room["event"], carol)
    api.evaluate(room["alice"], room["bob"], room["event"], 7)
    api.evaluate(carol, room["bob"], {**room["event"], "criteria": [quality]}, 8)
    # Two spellings of one typed name are one person.
    api.evaluate_name(room["alice"], "Guest Speaker", room["event"], 9)
    api.evaluate_name(room["bob"], "guest  speaker", room["event"], 9)
    api.evaluate(room["alice"], carol, {**room["event"], "criteria": [teamwork]}, 10)
    api.admin("PATCH", f"/api/admin/criteria/{teamwork}", json={"active": False})

    sheet = event_table(api, room["event"], view="report")
    head, *rows = sheet.iter_rows(values_only=True)
    assert head == ("#", "Participant", "Group", "Quality", "Teamwork", "Average %", "Raters")
    assert [row[2:] for row in rows] == [
        ("\u2014", 9, 9, 0.9, 2),
        ("G-1", 7.5, 7, 0.75, 2),
        ("G-1", None, 10, None, 1),  # rated by a switched-off criterion only
    ]
    assert [(row[0], row[1].split()[0].lower()) for row in rows] == [(1, "guest"), (2, "bob"), (3, "carol")]
    assert (sheet["D3"].data_type, sheet["D3"].number_format) == ("n", "0.0")
    assert (sheet["F3"].data_type, sheet["F3"].number_format) == ("n", "0.0%")


@pytest.mark.parametrize("lang, participant", [("en", "Participant"), ("ru", "\u0423\u0447\u0430\u0441\u0442\u043d\u0438\u043a"),
                                               ("kk", "\u049a\u0430\u0442\u044b\u0441\u0443\u0448\u044b")])
def test_the_event_table_speaks_the_chosen_language(api, room, lang, participant):
    api.evaluate(room["alice"], room["bob"], room["event"])
    assert event_table(api, room["event"], lang=lang)["A1"].value == participant
    assert event_table(api, room["event"], lang=lang, view="report")["B1"].value == participant


@pytest.mark.parametrize("view", ["detail", "report"])
def test_the_event_table_neutralises_formulas(api, view):
    event = api.event(criteria=("=cmd",))
    alice = api.register("alice")
    api.join(event, alice)
    assert api.evaluate_name(alice, "=1+1", event, comment="-2+3\u0007").status_code == 200
    cells = [cell for row in event_table(api, event, view=view).iter_rows() for cell in row]
    values = {cell.value for cell in cells}
    assert {"'=1+1", "'=cmd"} <= values and ("'-2+3" in values) == (view == "detail")
    assert all(cell.data_type != "f" for cell in cells)


def test_the_event_table_needs_an_event_with_ratings_and_the_administrator(client, api, room):
    url = "/api/admin/evaluations/export/table"
    for event_id, code in ((room["event"]["id"], "nothing_to_export"), (9999, "event_not_found")):
        r = api.admin("GET", url, params={"event_id": event_id})
        assert (r.status_code, r.json()["code"]) == (404, code)
    assert client.get(url, params={"event_id": room["event"]["id"]}).status_code == 401
    assert client.get(url, params={"event_id": room["event"]["id"]}, headers=room["alice"]["headers"]).status_code == 401
