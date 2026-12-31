from __future__ import annotations

import io
import json

from openpyxl import load_workbook

from backend.models import EvaluationScore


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
    r = api.evaluate_name(room["alice"], "Guest\u0001Speaker", room["event"], comment="bell\u0007")
    assert r.status_code == 200
    assert export_rows(api, "xlsx")[0][0] == "GuestSpeaker"
    assert client.get("/api/results/export/xlsx", headers=room["alice"]["headers"]).status_code == 200


def test_the_rating_list_declares_only_the_filters_it_applies(client):
    parameters = client.get("/openapi.json").json()["paths"]["/api/admin/evaluations"]["get"]["parameters"]
    assert {p["name"] for p in parameters} == {"event_id", "target_id", "rater_id", "limit", "offset"}
