from __future__ import annotations

import io
import csv
import datetime as dt
import json
from functools import reduce
from operator import add
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ..audit import write_audit
from ..config import settings
from ..database import get_db
from ..errors import fail
from ..deps import require_admin
from ..models import Criterion, Evaluation, EvaluationScore, Event, User, normalize_full_name, utcnow
from ..schemas import (
    AdminEvaluationPatch,
    AdminScorePatch,
    AuditLogRow,
    CriterionCreate,
    CriterionPublic,
    CriterionUpdate,
    PasswordReset,
    UserAdminCreate,
    UserAdminUpdate,
)
from ..security import hash_password
from ..services import clamp_score, get_stats_for_target, safe_cell


# We avoid router-level dependencies so we can both protect endpoints and
# reuse the returned admin IP without calling `require_admin` twice.
router = APIRouter(prefix="/api/admin", tags=["admin"])

I18N_DIR = Path(__file__).resolve().parents[2] / "frontend" / "i18n"


def _xlsx_response(workbook, filename: str) -> StreamingResponse:
    bio = io.BytesIO()
    workbook.save(bio)
    bio.seek(0)
    return StreamingResponse(
        bio,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/users", response_model=dict)
def admin_list_users(
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
    q: Optional[str] = None,
    group: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
):
    query = db.query(User)
    if group:
        # Поиск по группе с использованием LIKE для частичного совпадения
        group_like = f"%{group.strip()}%"
        query = query.filter(User.group.ilike(group_like))
    if q:
        like = f"%{q.strip()}%"
        query = query.filter((User.full_name.ilike(like)) | (User.nickname.ilike(like)))

    total = query.count()
    items = query.order_by(User.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "total": total,
        "items": [
            {
                "id": u.id,
                "nickname": u.nickname,
                "full_name": u.full_name,
                "group": u.group,
                "created_at": u.created_at,
                "is_active": u.is_active,
            }
            for u in items
        ],
    }


@router.post("/users", response_model=dict)
def admin_create_user(
    payload: UserAdminCreate = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if db.query(User).filter(User.nickname == payload.nickname).first():
        raise fail("nickname_taken")

    u = User(
        nickname=payload.nickname.strip(),
        full_name=payload.full_name.strip(),
        group=payload.group.replace(" ", "").strip(),
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    db.add(u)
    db.flush()
    write_audit(
        db,
        actor_type="admin",
        actor_user_id=None,
        action="create",
        entity_type="user",
        entity_id=u.id,
        after={"nickname": u.nickname, "full_name": u.full_name, "group": u.group},
        ip=ip,
    )
    db.commit()
    db.refresh(u)
    return {"id": u.id}


@router.patch("/users/{user_id}", response_model=dict)
def admin_update_user(
    user_id: int,
    payload: UserAdminUpdate = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise fail("user_not_found")

    before = {"nickname": u.nickname, "full_name": u.full_name, "group": u.group, "is_active": u.is_active}
    if payload.nickname is not None:
        other = db.query(User).filter(User.nickname == payload.nickname, User.id != user_id).first()
        if other:
            raise fail("nickname_taken")
        u.nickname = payload.nickname.strip()
    if payload.full_name is not None:
        u.full_name = payload.full_name.strip()
    if payload.group is not None:
        u.group = payload.group.replace(" ", "").strip()
    if payload.is_active is not None:
        u.is_active = bool(payload.is_active)

    write_audit(db, actor_type="admin", actor_user_id=None, action="update", entity_type="user", entity_id=u.id, before=before, after={"nickname": u.nickname, "full_name": u.full_name, "group": u.group, "is_active": u.is_active}, ip=ip)
    db.add(u)
    db.commit()
    return {"ok": True}


@router.post("/users/{user_id}/reset-password", response_model=dict)
def admin_reset_password(
    user_id: int,
    payload: PasswordReset = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    # The password travels in the body: query strings end up in access logs.
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise fail("user_not_found")
    before = {"nickname": u.nickname}
    u.password_hash = hash_password(payload.new_password)
    write_audit(db, actor_type="admin", actor_user_id=None, action="reset_password", entity_type="user", entity_id=u.id, before=before, after={"nickname": u.nickname}, ip=ip)
    db.add(u)
    db.commit()
    return {"ok": True}


@router.delete("/users/{user_id}", response_model=dict)
def admin_delete_user(user_id: int, ip: str = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise fail("user_not_found")
    before = {"nickname": u.nickname}
    db.delete(u)
    write_audit(db, actor_type="admin", actor_user_id=None, action="delete", entity_type="user", entity_id=user_id, before=before, after=None, ip=ip)
    db.commit()
    return {"ok": True}


@router.get("/criteria", response_model=list[CriterionPublic])
def admin_list_criteria(
    ip: str = Depends(require_admin), 
    db: Session = Depends(get_db),
    event_id: Optional[int] = None,
):
    """Получить все критерии. Можно фильтровать по событию."""
    q = db.query(Criterion)
    if event_id:
        q = q.filter(Criterion.event_id == event_id)
    items = q.order_by(Criterion.id.asc()).all()
    return [CriterionPublic(id=c.id, event_id=c.event_id, name=c.name, description=c.description or "", max_score=float(c.max_score), active=bool(c.active)) for c in items]


@router.post("/criteria", response_model=dict)
def admin_create_criteria(
    payload: CriterionCreate = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Создать критерий (опционально привязанный к событию)."""
    # Проверка события если указано
    if payload.event_id:
        from ..models import Event
        event = db.query(Event).filter(Event.id == payload.event_id).first()
        if not event:
            raise fail("event_not_found")
        if not event.is_active:
            raise fail("event_inactive")
        
        # Проверка уникальности в рамках события
        existing = db.query(Criterion).filter(
            Criterion.event_id == payload.event_id,
            Criterion.name == payload.name.strip()
        ).first()
        if existing:
            raise fail("criterion_exists")
    else:
        # Глобальный критерий - проверяем глобальную уникальность
        existing = db.query(Criterion).filter(
            Criterion.event_id.is_(None),
            Criterion.name == payload.name.strip()
        ).first()
        if existing:
            raise fail("criterion_exists")
    
    c = Criterion(
        event_id=payload.event_id,
        name=payload.name.strip(), 
        description=(payload.description or "").strip(), 
        max_score=float(payload.max_score), 
        active=bool(payload.active)
    )
    db.add(c)
    db.flush()
    write_audit(db, actor_type="admin", actor_user_id=None, action="create", entity_type="criterion", entity_id=c.id, after={"event_id": c.event_id, "name": c.name, "max_score": float(c.max_score), "active": bool(c.active)}, ip=ip)
    db.commit()
    return {"id": c.id}


@router.patch("/criteria/{criterion_id}", response_model=dict)
def admin_update_criteria(
    criterion_id: int,
    payload: CriterionUpdate = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    c = db.query(Criterion).filter(Criterion.id == criterion_id).first()
    if not c:
        raise fail("criterion_not_found")

    before = {"event_id": c.event_id, "name": c.name, "description": c.description, "max_score": float(c.max_score), "active": bool(c.active)}

    if payload.name is not None:
        # Проверяем уникальность в рамках события (или глобально)
        event_id = c.event_id
        name_q = db.query(Criterion).filter(Criterion.name == payload.name.strip(), Criterion.id != criterion_id)
        if event_id:
            name_q = name_q.filter(Criterion.event_id == event_id)
        else:
            name_q = name_q.filter(Criterion.event_id.is_(None))
        if name_q.first():
            raise fail("criterion_exists")
        c.name = payload.name.strip()
    if payload.description is not None:
        c.description = payload.description.strip()
    if payload.max_score is not None:
        if payload.max_score < c.max_score:
            highest = (
                db.query(func.max(EvaluationScore.score))
                .join(Evaluation, Evaluation.id == EvaluationScore.evaluation_id)  # skips scores left without a rating
                .filter(EvaluationScore.criterion_id == criterion_id)
                .scalar()
            )
            if highest is not None and payload.max_score < highest:
                raise fail("max_below_scores", score=int(highest) if highest == int(highest) else highest)
        c.max_score = float(payload.max_score)
    if payload.active is not None:
        c.active = bool(payload.active)

    write_audit(db, actor_type="admin", actor_user_id=None, action="update", entity_type="criterion", entity_id=c.id, before=before, after={"name": c.name, "description": c.description, "max_score": float(c.max_score), "active": bool(c.active)}, ip=ip)
    db.add(c)
    db.commit()
    return {"ok": True}


@router.delete("/criteria/{criterion_id}", response_model=dict)
def admin_delete_criteria(criterion_id: int, ip: str = Depends(require_admin), db: Session = Depends(get_db)):
    c = db.query(Criterion).filter(Criterion.id == criterion_id).first()
    if not c:
        raise fail("criterion_not_found")

    # Hard-delete: remove all scores for this criterion first, then delete the criterion.
    # This enables replacing criteria sets cleanly.
    deleted_scores = (
        db.query(EvaluationScore)
        .filter(EvaluationScore.criterion_id == criterion_id)
        .delete(synchronize_session=False)
    )

    before = {"name": c.name, "deleted_scores": int(deleted_scores)}
    db.delete(c)
    write_audit(db, actor_type="admin", actor_user_id=None, action="delete", entity_type="criterion", entity_id=criterion_id, before=before, after=None, ip=ip)
    db.commit()
    return {"ok": True, "deleted_scores": int(deleted_scores)}


@router.get("/evaluations", response_model=list)
def admin_list_evaluations(
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
    event_id: Optional[int] = None,
    target_id: Optional[int] = None,
    rater_id: Optional[int] = None,
    limit: int = 300,
    offset: int = 0,
):
    """Получить все оценки. Фильтрация по event_id, target_id, rater_id."""
    q = (
        db.query(Evaluation)
        .options(
            joinedload(Evaluation.rater),
            joinedload(Evaluation.target),
            joinedload(Evaluation.scores).joinedload(EvaluationScore.criterion),
        )
    )
    if event_id is not None:
        q = q.filter(Evaluation.event_id == event_id)
    if target_id is not None:
        q = q.filter(Evaluation.target_id == target_id)
    if rater_id is not None:
        q = q.filter(Evaluation.rater_id == rater_id)

    items = q.order_by(Evaluation.created_at.desc()).offset(offset).limit(limit).all()

    out = []
    for ev in items:
        target_name = ev.target.full_name if ev.target else ev.target_name
        rater_name = ev.rater.full_name if ev.rater else "—"
        target_group = ev.target.group if ev.target else None
        
        out.append({
            "id": ev.id,
            "target_id": ev.target_id,
            "target_user_id": ev.target_id,
            "target_full_name": ev.target.full_name if ev.target else None,
            "target_name": ev.target_name,
            # Groups the spellings of one name, the same way as the students' results.
            "target_name_normalized": None if ev.target else normalize_full_name(ev.target_name or ""),
            "target_group": target_group,
            "rater_id": ev.rater_id,
            "rater_user_id": ev.rater_id,
            "rater_full_name": rater_name,
            "comment": ev.comment or "",
            "created_at": ev.created_at,
            "scores": [
                {"criterion_id": s.criterion_id, "criterion_name": s.criterion.name, "score": float(s.score)}
                for s in ev.scores
            ]
        })

    return out


@router.get("/evaluations/export/xlsx")
def admin_export_evaluations_xlsx(
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
    event_id: Optional[int] = None,
    target_id: Optional[int] = None,
    rater_id: Optional[int] = None,
    criterion_id: Optional[int] = None,
    anomaly_only: bool = False,
):
    # Reuse the same query as list but export to Excel
    q = (
        db.query(EvaluationScore)
        .options(
            joinedload(EvaluationScore.evaluation).joinedload(Evaluation.rater),
            joinedload(EvaluationScore.evaluation).joinedload(Evaluation.target),
            joinedload(EvaluationScore.criterion),
        )
        .join(Evaluation, Evaluation.id == EvaluationScore.evaluation_id)
        .join(Criterion, Criterion.id == EvaluationScore.criterion_id)
    )
    if event_id is not None:
        q = q.filter(Evaluation.event_id == event_id)
    if target_id is not None:
        q = q.filter(Evaluation.target_id == target_id)
    if rater_id is not None:
        q = q.filter(Evaluation.rater_id == rater_id)
    if criterion_id is not None:
        q = q.filter(EvaluationScore.criterion_id == criterion_id)

    items = q.order_by(EvaluationScore.updated_at.desc()).all()

    stats_cache: dict[int, dict[int, object]] = {}

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Evaluations"
    ws.append(
        [
            "Target",
            "Rater",
            "Criterion",
            "Score",
            "Max",
            "Mean",
            "Delta",
            "z",
            "Anomaly",
            "Comment",
            "Created",
            "Updated",
        ]
    )

    for s in items:
        t_id = s.evaluation.target_id
        # External participants have no user id and therefore no per-person statistics.
        if t_id is not None and t_id not in stats_cache:
            stats_cache[t_id] = get_stats_for_target(db, target_id=t_id, include_inactive=True)
        stat = stats_cache.get(t_id, {}).get(int(s.criterion_id))

        mean = stat.mean if stat else None  # type: ignore
        stdev = stat.stdev if stat else None  # type: ignore
        delta = float(s.score) - mean if mean is not None else None
        z = delta / stdev if delta is not None and stdev and stdev > 0 else None
        is_anomaly = bool(z is not None and abs(z) >= settings.anomaly_zscore and stat and getattr(stat, "n", 0) >= settings.anomaly_min_samples)

        if anomaly_only and not is_anomaly:
            continue

        ws.append(
            [
                safe_cell(s.evaluation.target.full_name if s.evaluation.target else s.evaluation.target_name),
                safe_cell(s.evaluation.rater.full_name if s.evaluation.rater else "—"),
                safe_cell(s.criterion.name),
                float(s.score),
                float(s.criterion.max_score),
                mean,
                delta,
                z,
                "yes" if is_anomaly else "no",
                safe_cell(s.evaluation.comment or ""),
                s.evaluation.created_at,
                s.updated_at,
            ]
        )

    return _xlsx_response(wb, f"evaluations-{utcnow().strftime('%Y%m%d-%H%M%S')}.xlsx")


@router.get("/evaluations/export/table")
def admin_export_evaluations_table(
    event_id: int,
    view: Literal["detail", "report"] = "detail",
    lang: Literal["en", "ru", "kk"] = "en",
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """One event as a workbook, laid out like the admin page: a row per rating, or per person (report)."""
    if not db.query(Event.id).filter(Event.id == event_id).first():
        raise fail("event_not_found")
    evaluations = (
        db.query(Evaluation)
        .options(joinedload(Evaluation.rater), joinedload(Evaluation.target), joinedload(Evaluation.scores))
        .filter(Evaluation.event_id == event_id)
        .order_by(Evaluation.created_at.desc())
        .all()
    )
    if not evaluations:
        raise fail("nothing_to_export")
    criteria = db.query(Criterion).filter(Criterion.event_id == event_id).order_by(Criterion.id.asc()).all()
    texts = json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8"))

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    criteria_names = [safe_cell(c.name) for c in criteria]
    if view == "report":
        ws.title = "Report"
        ws.append(["#", texts["common.participant"], texts["common.group"], *criteria_names,
                   texts["admin.averagePercent"], texts["results.raters"]])
        for number, person in enumerate(_report_rows(evaluations, criteria), start=1):
            ws.append([
                number,
                safe_cell(person["name"] or texts["admin.external"]),
                safe_cell(person["group"] or "—"),
                *[person["means"].get(c.id) for c in criteria],
                person["average"],
                person["raters"],
            ])
            for cell in ws[ws.max_row][3:-2]:
                cell.number_format = "0.0"
            ws[ws.max_row][-2].number_format = "0.0%"
    else:
        ws.title = "Ratings"
        ws.append([texts["common.participant"], texts["common.group"], texts["common.rater"], *criteria_names,
                   texts["common.comment"], f"{texts['common.date']}, UTC"])
        for ev in evaluations:
            scores = {s.criterion_id: float(s.score) for s in ev.scores}
            ws.append([
                safe_cell((ev.target.full_name if ev.target else ev.target_name) or "—"),
                safe_cell((ev.target.group if ev.target else None) or "—"),
                safe_cell(ev.rater.full_name if ev.rater else "—"),
                *[scores.get(c.id) for c in criteria],
                safe_cell(ev.comment or ""),
                ev.created_at,
            ])
        # A date that does not fit its column is shown as "####".
        ws.column_dimensions[ws.cell(row=1, column=ws.max_column).column_letter].width = 20
    ws.column_dimensions["B" if view == "report" else "A"].width = 30

    return _xlsx_response(wb, f"{'report' if view == 'report' else 'ratings'}_event_{event_id}.xlsx")


def _report_rows(evaluations: list[Evaluation], criteria: list[Criterion]) -> list[dict]:
    """Averages per person, best first: the same calculation as renderEvalsReport in frontend/js/admin.js."""
    people: dict[object, dict] = {}
    for ev in evaluations:
        key = ev.target_id or normalize_full_name(ev.target_name or "")
        person = people.setdefault(key, {
            "name": ev.target.full_name if ev.target else ev.target_name,
            "group": ev.target.group if ev.target else None,
            "scores": {},
            "raters": set(),
        })
        person["raters"].add(ev.rater_id)
        for s in ev.scores:
            person["scores"].setdefault(s.criterion_id, []).append(float(s.score))

    def total(values):
        # Not sum(): it rounds differently from the page, which would change the order of equal averages.
        return reduce(add, values, 0)

    rows = []
    # On equal averages the page lists accounts by id, then typed names in the order they come.
    for _, person in sorted(people.items(), key=lambda item: item[0] if isinstance(item[0], int) else float("inf")):
        means = {cid: total(values) / len(values) for cid, values in person["scores"].items()}
        # A switched-off criterion is shown but not counted, as in the students' results.
        counted = [c for c in criteria if c.active and c.id in means]
        maximum = sum(float(c.max_score) for c in counted)
        rows.append({
            "name": person["name"],
            "group": person["group"],
            "means": means,
            "average": total(means[c.id] for c in counted) / maximum if maximum > 0 else None,
            "raters": len(person["raters"]),
        })
    # The page sorts by the percentage, and the multiplication can round two close averages together.
    rows.sort(key=lambda row: -1 if row["average"] is None else row["average"] * 100, reverse=True)
    return rows


@router.get("/evaluations/export/csv")
def admin_export_evaluations_csv(
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
    event_id: Optional[int] = None,
    target_id: Optional[int] = None,
    rater_id: Optional[int] = None,
    criterion_id: Optional[int] = None,
    anomaly_only: bool = False,
):
    q = (
        db.query(EvaluationScore)
        .options(
            joinedload(EvaluationScore.evaluation).joinedload(Evaluation.rater),
            joinedload(EvaluationScore.evaluation).joinedload(Evaluation.target),
            joinedload(EvaluationScore.criterion),
        )
        .join(Evaluation, Evaluation.id == EvaluationScore.evaluation_id)
        .join(Criterion, Criterion.id == EvaluationScore.criterion_id)
    )
    if event_id is not None:
        q = q.filter(Evaluation.event_id == event_id)
    if target_id is not None:
        q = q.filter(Evaluation.target_id == target_id)
    if rater_id is not None:
        q = q.filter(Evaluation.rater_id == rater_id)
    if criterion_id is not None:
        q = q.filter(EvaluationScore.criterion_id == criterion_id)

    items = q.order_by(EvaluationScore.updated_at.desc()).all()

    stats_cache: dict[int, dict[int, object]] = {}

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "target",
        "rater",
        "criterion",
        "score",
        "max",
        "mean",
        "delta",
        "z",
        "anomaly",
        "comment",
        "created",
        "updated",
    ])

    for s in items:
        t_id = s.evaluation.target_id
        # External participants have no user id and therefore no per-person statistics.
        if t_id is not None and t_id not in stats_cache:
            stats_cache[t_id] = get_stats_for_target(db, target_id=t_id, include_inactive=True)
        stat = stats_cache.get(t_id, {}).get(int(s.criterion_id))

        mean = stat.mean if stat else None  # type: ignore
        stdev = stat.stdev if stat else None  # type: ignore
        delta = float(s.score) - mean if mean is not None else None
        z = delta / stdev if delta is not None and stdev and stdev > 0 else None
        is_anomaly = bool(z is not None and abs(z) >= settings.anomaly_zscore and stat and getattr(stat, "n", 0) >= settings.anomaly_min_samples)

        if anomaly_only and not is_anomaly:
            continue

        writer.writerow([
            safe_cell(s.evaluation.target.full_name if s.evaluation.target else s.evaluation.target_name),
            safe_cell(s.evaluation.rater.full_name if s.evaluation.rater else "—"),
            safe_cell(s.criterion.name),
            float(s.score),
            float(s.criterion.max_score),
            mean if mean is not None else "",
            delta if delta is not None else "",
            z if z is not None else "",
            "yes" if is_anomaly else "no",
            safe_cell((s.evaluation.comment or "").replace("\n", " ").strip()),
            s.evaluation.created_at.isoformat() if s.evaluation.created_at else "",
            s.updated_at.isoformat() if s.updated_at else "",
        ])

    output.seek(0)
    filename = f"evaluations-{utcnow().strftime('%Y%m%d-%H%M%S')}.csv"
    return StreamingResponse(
        iter([output.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.patch("/evaluation-scores/{score_id}", response_model=dict)
def admin_patch_score(
    score_id: int,
    payload: AdminScorePatch = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    s = db.query(EvaluationScore).options(joinedload(EvaluationScore.criterion)).filter(EvaluationScore.id == score_id).first()
    if not s:
        raise fail("score_not_found")

    before = {"score": float(s.score)}
    s.score = clamp_score(float(payload.score), max_score=float(s.criterion.max_score))
    write_audit(db, actor_type="admin", actor_user_id=None, action="update", entity_type="evaluation_score", entity_id=s.id, before=before, after={"score": float(s.score)}, ip=ip)
    db.add(s)
    db.commit()
    return {"ok": True, "score": float(s.score)}


@router.delete("/evaluation-scores/{score_id}", response_model=dict)
def admin_delete_score(score_id: int, ip: str = Depends(require_admin), db: Session = Depends(get_db)):
    s = db.query(EvaluationScore).filter(EvaluationScore.id == score_id).first()
    if not s:
        raise fail("score_not_found")
    before = {"evaluation_id": s.evaluation_id, "criterion_id": s.criterion_id, "score": float(s.score)}
    db.delete(s)
    write_audit(db, actor_type="admin", actor_user_id=None, action="delete", entity_type="evaluation_score", entity_id=score_id, before=before, after=None, ip=ip)
    db.commit()
    return {"ok": True}


@router.patch("/evaluations/{evaluation_id}", response_model=dict)
def admin_patch_evaluation(
    evaluation_id: int,
    payload: AdminEvaluationPatch = Body(...),
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    e = db.query(Evaluation).filter(Evaluation.id == evaluation_id).first()
    if not e:
        raise fail("rating_not_found")

    before = {"comment": e.comment}
    if payload.comment is not None:
        e.comment = payload.comment.strip()
    write_audit(db, actor_type="admin", actor_user_id=None, action="update", entity_type="evaluation", entity_id=e.id, before=before, after={"comment": e.comment}, ip=ip)
    db.add(e)
    db.commit()
    return {"ok": True}


@router.delete("/evaluations/{evaluation_id}", response_model=dict)
def admin_delete_evaluation(evaluation_id: int, ip: str = Depends(require_admin), db: Session = Depends(get_db)):
    e = db.query(Evaluation).filter(Evaluation.id == evaluation_id).first()
    if not e:
        raise fail("rating_not_found")
    before = {"rater_id": e.rater_id, "target_id": e.target_id}
    db.delete(e)
    write_audit(db, actor_type="admin", actor_user_id=None, action="delete", entity_type="evaluation", entity_id=evaluation_id, before=before, after=None, ip=ip)
    db.commit()
    return {"ok": True}


@router.delete("/evaluations/by-rater/{rater_id}/target/{target_id}", response_model=dict)
def admin_delete_by_rater(rater_id: int, target_id: int, ip: str = Depends(require_admin), db: Session = Depends(get_db)):
    _, count = _delete_evaluations(db, Evaluation.rater_id == rater_id, Evaluation.target_id == target_id)
    write_audit(db, actor_type="admin", actor_user_id=None, action="delete_many", entity_type="evaluation", entity_id=None, before={"rater_id": rater_id, "target_id": target_id, "count": count}, after=None, ip=ip)
    db.commit()
    return {"ok": True, "deleted": count}


def _delete_evaluations(db: Session, *conditions) -> tuple[int, int]:
    """Bulk delete that removes the scores first (a bulk query skips the ORM cascade)."""
    ids = db.query(Evaluation.id).filter(*conditions)
    scores = (
        db.query(EvaluationScore)
        .filter(EvaluationScore.evaluation_id.in_(ids.scalar_subquery()))
        .delete(synchronize_session=False)
    )
    evaluations = db.query(Evaluation).filter(*conditions).delete(synchronize_session=False)
    return int(scores), int(evaluations)


@router.delete("/evaluations", response_model=dict)
def admin_delete_all_evaluations(
    ip: str = Depends(require_admin),
    db: Session = Depends(get_db),
    event_id: Optional[int] = None,
):
    """Purge evaluations of one event, or of everything when no event is given."""
    conditions = [] if event_id is None else [Evaluation.event_id == event_id]
    scores_deleted, evals_deleted = _delete_evaluations(db, *conditions)
    write_audit(
        db,
        actor_type="admin",
        actor_user_id=None,
        action="delete_all",
        entity_type="evaluation",
        entity_id=None,
        before={"event_id": event_id, "scores_deleted": scores_deleted, "evaluations_deleted": evals_deleted},
        after=None,
        ip=ip,
    )
    db.commit()
    return {"ok": True, "scores_deleted": int(scores_deleted), "evaluations_deleted": int(evals_deleted)}


@router.get("/audit-logs", response_model=dict)
def admin_audit_logs(ip: str = Depends(require_admin), db: Session = Depends(get_db), limit: int = 300, offset: int = 0):
    from ..models import AuditLog

    q = db.query(AuditLog)
    total = q.count()
    items = q.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "total": total,
        "items": [
            AuditLogRow(
                id=a.id,
                actor_type=a.actor_type,
                actor_user_id=a.actor_user_id,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                before_json=a.before_json,
                after_json=a.after_json,
                created_at=a.created_at,
                ip=a.ip,
            ).model_dump()
            for a in items
        ],
    }
