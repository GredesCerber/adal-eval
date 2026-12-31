from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import and_, func, distinct, or_
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..errors import fail
from ..limiter import clear, register_attempt
from ..deps import get_current_user
from ..models import (
    Criterion,
    Evaluation,
    EvaluationScore,
    Event,
    EventParticipant,
    User,
    normalize_full_name,
    normalize_group,
)
from ..schemas import (
    ChangePasswordRequest,
    CreateEvaluationRequest,
    CriterionPublic,
    EvaluationPublic,
    ResultsRow,
    ResultsDetailRow,
    UserPublic,
    UserSelfUpdate,
)
from ..security import create_user_token, hash_password, verify_password
from ..services import clamp_score, evaluation_to_dict, get_stats_for_target, safe_cell, shares_event_with, visible_to


router = APIRouter(prefix="/api", tags=["user"])


def _is_participant(db: Session, event_id: int, user_id: int) -> bool:
    return (
        db.query(EventParticipant.id)
        .filter(EventParticipant.event_id == event_id, EventParticipant.user_id == user_id)
        .first()
        is not None
    )


def _require_rater(db: Session, event_id: int, rater: User) -> None:
    if not _is_participant(db, event_id, rater.id):
        raise fail("join_first")


def _check_scores(payload: CreateEvaluationRequest, active_criteria: dict[int, Criterion]) -> None:
    if all(item.score is None for item in payload.scores):
        raise fail("no_scores")
    for item in payload.scores:
        crit = active_criteria.get(item.criterion_id)
        if not crit:
            raise fail("criterion_unavailable")
        if item.score is not None and item.score > int(crit.max_score):
            raise fail("score_too_high", criterion=crit.name, max=int(crit.max_score))


def _same_rating(db: Session, target: User, event_id: Optional[int]):
    """Condition on Evaluation: ratings of this account, also those by name that belong to it."""
    name = normalize_full_name(target.full_name)
    people = db.query(User.full_name)
    if event_id is not None:
        people = people.join(EventParticipant, EventParticipant.user_id == User.id).filter(EventParticipant.event_id == event_id)
    same_rating = Evaluation.target_id == target.id
    if sum(normalize_full_name(full_name) == name for (full_name,) in people) == 1:
        # Rated by name before this person joined: the same rating, not a second one.
        same_rating = or_(same_rating, and_(Evaluation.target_id.is_(None), Evaluation.target_name_normalized == name))
    return same_rating


def _latest_per_rater(evals_q, stats: dict) -> list[EvaluationPublic]:
    """Only the latest rating of each rater, newest first."""
    latest: dict[int, Evaluation] = {}
    for e in evals_q.order_by(Evaluation.created_at.desc()):
        latest.setdefault(int(e.rater_id), e)
    return [EvaluationPublic(**evaluation_to_dict(e, stats=stats)) for e in latest.values()]


def _criteria_labels(criteria: list[Criterion]) -> dict[int, str]:
    """Column names by criterion id; the id is added only when two criteria share a name."""
    names = [c.name for c in criteria]
    return {c.id: f"{c.name} (#{c.id})" if names.count(c.name) > 1 else c.name for c in criteria}


def _compute_results(
    *,
    db: Session,
    viewer_id: int,
    event_id: Optional[int] = None,
    q: Optional[str] = None,
    group: Optional[str] = None,
    sort: str = "name",
    order: str = "asc",
) -> list[ResultsRow]:
    """
    Results table: one row per account, and one per name for people without an account.
    
    Для каждого уникального ФИО (нормализованного):
    - Средний ИТОГО = avg по суммарным баллам всех оценок
    - Количество оценщиков = COUNT DISTINCT rater_id
    """
    from ..config import settings

    # Получаем критерии (с фильтром по событию если указано)
    criteria_q = db.query(Criterion).filter(Criterion.active.is_(True))
    if event_id:
        criteria_q = criteria_q.filter(Criterion.event_id == event_id)
    criteria = criteria_q.order_by(Criterion.id.asc()).all()
    criteria_by_id = {c.id: c for c in criteria}

    if not criteria_by_id:
        return []

    # Базовый запрос для оценок
    evals_base = db.query(Evaluation).options(
        joinedload(Evaluation.target),
        joinedload(Evaluation.scores).joinedload(EvaluationScore.criterion)
    ).filter(visible_to(viewer_id))
    if event_id:
        evals_base = evals_base.filter(Evaluation.event_id == event_id)

    # Фильтр по группе
    if group:
        group_clean = normalize_group(group)
        # Для зарегистрированных пользователей
        user_ids_by_group = [
            u.id for u in db.query(User).filter(
                func.replace(User.group, " ", "").ilike(f"%{group_clean}%")
            ).all()
        ]
        evals_base = evals_base.filter(Evaluation.target_id.in_(user_ids_by_group) if user_ids_by_group else False)

    # An evaluation whose criteria were all switched off or deleted must not count as zero.
    all_evals = [e for e in evals_base.all() if any(s.criterion_id in criteria_by_id for s in e.scores)]
    labels = _criteria_labels(criteria)

    # Группируем по нормализованному ФИО
    # Ключ: normalized_name -> { display_name, student_id, group, evaluations }
    grouped: dict[str, dict] = defaultdict(lambda: {
        "display_name": "",
        "student_id": None,
        "group": "",
        "evaluations": [],
        "raters": set(),
    })

    for e in all_evals:
        # Определяем ФИО участника
        if e.target:
            full_name = e.target.full_name
            student_id = e.target.id
            student_group = e.target.group
        elif e.target_name:
            full_name = e.target_name
            student_id = None
            student_group = ""
        else:
            continue

        normalized = normalize_full_name(full_name)
        key = f"u:{student_id}" if student_id else f"n:{normalized}"

        # Фильтр по поиску
        if q:
            q_lower = q.strip().lower()
            if q_lower not in normalized and q_lower not in full_name.lower():
                continue

        data = grouped[key]
        if not data["display_name"]:
            data["display_name"] = full_name
            data["student_id"] = student_id
            data["group"] = student_group
            data["normalized"] = normalized
            data["nickname"] = e.target.nickname if e.target else None

        data["evaluations"].append(e)
        data["raters"].add(e.rater_id)

    # Формируем результаты
    out: list[ResultsRow] = []
    
    for key, data in grouped.items():
        evals = data["evaluations"]
        if not evals:
            continue

        # Вычисляем средние по критериям и суммарные баллы
        crit_scores: dict[int, list[float]] = defaultdict(list)
        total_scores: list[float] = []

        for e in evals:
            eval_total = 0.0
            for s in e.scores:
                if s.criterion_id in criteria_by_id:
                    crit_scores[s.criterion_id].append(float(s.score))
                    eval_total += float(s.score)
            total_scores.append(eval_total)

        # Средние по критериям
        crit_map: dict[str, Optional[float]] = {}
        for cid in criteria_by_id:
            scores = crit_scores.get(cid, [])
            crit_map[labels[cid]] = (sum(scores) / len(scores)) if scores else None

        # Средний ИТОГО
        overall_mean = (sum(total_scores) / len(total_scores)) if total_scores else None

        # Подсчёт аномалий
        anomaly_count = 0
        if data["student_id"]:
            stats = get_stats_for_target(db, target_id=data["student_id"], viewer_id=viewer_id, event_id=event_id)
            for e in evals:
                for s in e.scores:
                    stat = stats.get(int(s.criterion_id))
                    if not stat or stat.n < settings.anomaly_min_samples or stat.stdev <= 0:
                        continue
                    z = (float(s.score) - stat.mean) / stat.stdev
                    if abs(z) >= settings.anomaly_zscore:
                        anomaly_count += 1

        out.append(
            ResultsRow(
                key=key,
                normalized_name=data["normalized"],
                nickname=data["nickname"],
                display_name=data["display_name"],
                student_id=data["student_id"],
                student_full_name=data["display_name"],
                group=data["group"],
                criteria=crit_map,
                overall_mean=overall_mean,
                raters_count=len(data["raters"]),
                anomaly_count=anomaly_count,
            )
        )

    reverse = order.lower() == "desc"
    if sort == "overall":
        out.sort(key=lambda r: (r.overall_mean is None, r.overall_mean or 0), reverse=reverse)
    elif sort == "anomalies":
        out.sort(key=lambda r: r.anomaly_count, reverse=reverse)
    elif sort == "raters":
        out.sort(key=lambda r: r.raters_count, reverse=reverse)
    else:
        out.sort(key=lambda r: r.student_full_name.lower(), reverse=reverse)

    return out


def _get_results_detail(
    db: Session,
    key: str,
    viewer_id: int,
    event_id: Optional[int] = None,
) -> list[ResultsDetailRow]:
    """The individual ratings behind one row of the results."""
    evals_q = db.query(Evaluation).options(
        joinedload(Evaluation.rater),
        joinedload(Evaluation.scores).joinedload(EvaluationScore.criterion)
    ).filter(visible_to(viewer_id))

    kind, _, value = key.partition(":")
    if kind == "u" and value.isdecimal() and len(value) <= 18:
        evals_q = evals_q.filter(Evaluation.target_id == int(value))
    elif kind == "n":
        evals_q = evals_q.filter(Evaluation.target_id.is_(None), Evaluation.target_name_normalized == value)
    else:
        return []

    if event_id:
        evals_q = evals_q.filter(Evaluation.event_id == event_id)
    
    all_evals = evals_q.all()
    
    out: list[ResultsDetailRow] = []
    for e in all_evals:
        scores_dict: dict[str, float] = {}
        total = 0.0
        for s in e.scores:
            if not s.criterion.active:
                continue
            key = s.criterion.name
            if key in scores_dict:
                key = f"{key} (#{s.criterion_id})"
            scores_dict[key] = float(s.score)
            total += float(s.score)
        if not scores_dict:
            continue

        out.append(ResultsDetailRow(
            evaluation_id=e.id,
            rater_id=e.rater_id,
            rater_full_name=e.rater.full_name,
            scores=scores_dict,
            total_score=total,
            comment=e.comment or "",
            created_at=e.created_at,
        ))
    
    out.sort(key=lambda r: r.created_at, reverse=True)
    return out


@router.get("/me", response_model=UserPublic)
def me(current: User = Depends(get_current_user)):
    return UserPublic(
        id=current.id,
        nickname=current.nickname,
        full_name=current.full_name,
        group=current.group,
        created_at=current.created_at,
    )


@router.post("/me/password", response_model=dict)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    register_attempt(f"password:{current.id}", request)
    if not verify_password(payload.old_password, current.password_hash):
        raise fail("wrong_old_password")
    clear(f"password:{current.id}", request)
    current.password_hash = hash_password(payload.new_password)
    db.add(current)
    db.commit()
    token = create_user_token(user_id=current.id, password_hash=current.password_hash)
    return {"ok": True, "access_token": token, "token_type": "bearer"}


@router.patch("/me", response_model=dict)
def update_me(payload: UserSelfUpdate, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    changed = False

    if payload.nickname is not None:
        new_nick = payload.nickname.strip()
        if not new_nick:
            raise fail("nickname_empty")
        other = db.query(User).filter(User.nickname == new_nick, User.id != current.id).first()
        if other:
            raise fail("nickname_taken")
        current.nickname = new_nick
        changed = True

    if payload.full_name is not None:
        new_full = payload.full_name.strip()
        if not new_full:
            raise fail("name_empty")
        current.full_name = new_full
        changed = True

    if payload.group is not None:
        new_group = payload.group.replace(" ", "").strip()
        if not new_group:
            raise fail("group_empty")
        current.group = new_group
        changed = True

    if not changed:
        return {
            "user": UserPublic(
                id=current.id,
                nickname=current.nickname,
                full_name=current.full_name,
                group=current.group,
                created_at=current.created_at,
            )
        }

    db.add(current)
    db.commit()
    db.refresh(current)

    return {
        "user": UserPublic(
            id=current.id,
            nickname=current.nickname,
            full_name=current.full_name,
            group=current.group,
            created_at=current.created_at,
        ),
    }


@router.get("/criteria", response_model=list[CriterionPublic])
def list_criteria(
    active_only: bool = True, 
    event_id: Optional[int] = None,
    db: Session = Depends(get_db), 
    _: User = Depends(get_current_user)
):
    """Получить критерии. Можно фильтровать по событию."""
    q = db.query(Criterion)
    if active_only:
        q = q.filter(Criterion.active.is_(True))
    if event_id:
        q = q.filter(Criterion.event_id == event_id)
    q = q.order_by(Criterion.id.asc())
    return [
        CriterionPublic(
            id=c.id,
            event_id=c.event_id,
            name=c.name,
            description=c.description or "",
            max_score=float(c.max_score),
            active=bool(c.active),
        )
        for c in q.all()
    ]


@router.get("/students", response_model=list[UserPublic])
def list_students(
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
    q: Optional[str] = Query(default=None, description="search by nickname/full name"),
    group: Optional[str] = None,
):
    """People who take part in an event together with the caller."""
    query = db.query(User).filter(User.is_active.is_(True), User.id != current.id, shares_event_with(current.id))
    if group:
        group_clean = group.replace(" ", "")
        query = query.filter(func.replace(User.group, " ", "").ilike(f"%{group_clean}%"))
    if q:
        like = f"%{q.strip()}%"
        query = query.filter((User.full_name.ilike(like)) | (User.nickname.ilike(like)))
    query = query.order_by(User.full_name.asc())

    return [
        UserPublic(
            id=u.id,
            nickname=u.nickname,
            full_name=u.full_name,
            group=u.group,
            created_at=u.created_at,
        )
        for u in query.all()
    ]


@router.get("/students/{target_id}/evaluations", response_model=list[EvaluationPublic])
def student_evaluations(
    target_id: int,
    event_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    target = db.query(User).filter(User.id == target_id, User.is_active.is_(True)).first()
    if not target:
        raise fail("student_not_found")

    stats = get_stats_for_target(db, target_id=target_id, viewer_id=current.id, event_id=event_id)
    evals_q = (
        db.query(Evaluation)
        .options(joinedload(Evaluation.rater), joinedload(Evaluation.scores).joinedload(EvaluationScore.criterion))
        .filter(visible_to(current.id))
    )
    if event_id is None:
        evals_q = evals_q.filter(Evaluation.target_id == target_id)
    else:
        shown = Evaluation.target_id == target_id
        if _is_participant(db, event_id, target_id):
            # The reader's own rating by name is listed too: a new rating of this participant replaces it.
            shown = or_(shown, and_(Evaluation.rater_id == current.id, _same_rating(db, target, event_id)))
        evals_q = evals_q.filter(Evaluation.event_id == event_id, shown)
    return _latest_per_rater(evals_q, stats)


@router.get("/events/{event_id}/evaluations", response_model=list[EvaluationPublic])
def named_evaluations(
    event_id: int,
    target_name: str = Query(max_length=200),
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    """Ratings of a person without an account, by the typed name."""
    evals_q = (
        db.query(Evaluation)
        .options(joinedload(Evaluation.rater), joinedload(Evaluation.scores).joinedload(EvaluationScore.criterion))
        .filter(
            Evaluation.event_id == event_id,
            Evaluation.target_id.is_(None),
            Evaluation.target_name_normalized == normalize_full_name(target_name),
            visible_to(current.id),
        )
    )
    return _latest_per_rater(evals_q, {})


@router.post("/students/{target_id}/evaluate", response_model=dict)
def create_evaluation(target_id: int, payload: CreateEvaluationRequest, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    if target_id == current.id:
        raise fail("self_rating")

    target = db.query(User).filter(User.id == target_id, User.is_active.is_(True)).first()
    if not target:
        raise fail("student_not_found")

    # Проверка события (если указано)
    event_id = payload.event_id
    if event_id is not None:
        event = db.query(Event).filter(Event.id == event_id).first()
        if not event:
            raise fail("event_not_found")
        if not event.is_active:
            raise fail("event_inactive")
        _require_rater(db, event_id, current)
        if not _is_participant(db, event_id, target_id):
            raise fail("not_a_participant")
    elif not db.query(User.id).filter(User.id == target_id, shares_event_with(current.id)).first():
        # The same answer as for a missing account: a rating would show whose number this is.
        raise fail("student_not_found")

    # Without an event only global criteria apply, so event scores cannot be touched.
    criteria_q = db.query(Criterion).filter(Criterion.active.is_(True), Criterion.event_id == event_id)
    active_criteria = {c.id: c for c in criteria_q.all()}
    
    if not active_criteria:
        raise fail("no_criteria")

    _check_scores(payload, active_criteria)

    # If the user already evaluated this target, update their latest evaluation instead of creating a new one.
    # Also delete older duplicates (legacy data).
    existing_q = db.query(Evaluation).options(joinedload(Evaluation.scores)).filter(
        Evaluation.rater_id == current.id, _same_rating(db, target, event_id), Evaluation.event_id == event_id
    )
    existing = existing_q.order_by(Evaluation.created_at.desc()).all()

    eval_row: Evaluation
    if existing:
        eval_row = existing[0]
        # purge older duplicates
        for old in existing[1:]:
            db.delete(old)
        eval_row.comment = (payload.comment or "").strip()
        eval_row.target_id = target_id
        eval_row.target_name = None
        eval_row.target_name_normalized = None
        db.add(eval_row)
        db.flush()
    else:
        eval_row = Evaluation(
            event_id=event_id,
            rater_id=current.id, 
            target_id=target_id, 
            comment=(payload.comment or "").strip()
        )
        db.add(eval_row)
        db.flush()  # get eval_row.id

    existing_scores = {int(s.criterion_id): s for s in (eval_row.scores or [])}

    seen: set[int] = set()
    for item in payload.scores:
        cid = int(item.criterion_id)
        if cid in seen:
            continue
        seen.add(cid)
        crit = active_criteria.get(cid)
        if not crit:
            continue
        if item.score is None:  # "Not rated"; a criterion that is not in the request keeps its score
            if cid in existing_scores:
                db.delete(existing_scores[cid])
            continue

        max_int = int(float(crit.max_score))
        val = int(item.score)
        if val < 0:
            val = 0
        if val > max_int:
            val = max_int

        if cid in existing_scores:
            existing_scores[cid].score = float(val)
            db.add(existing_scores[cid])
        else:
            db.add(EvaluationScore(evaluation_id=eval_row.id, criterion_id=cid, score=float(val)))

    db.commit()
    return {"id": eval_row.id, "updated": bool(existing)}


@router.post("/events/{event_id}/evaluate", response_model=dict)
def create_event_evaluation(
    event_id: int,
    payload: CreateEvaluationRequest,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user)
):
    """
    Оценить участника в рамках события.
    Можно оценивать как зарегистрированных пользователей (target_id в URL), 
    так и внешних участников (target_name в payload).
    """
    # Проверка события
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise fail("event_not_found")
    if not event.is_active:
        raise fail("event_inactive")

    # Получаем критерии события
    active_criteria = {c.id: c for c in db.query(Criterion).filter(
        Criterion.event_id == event_id,
        Criterion.active.is_(True)
    ).all()}
    
    if not active_criteria:
        raise fail("no_criteria")

    _require_rater(db, event_id, current)
    _check_scores(payload, active_criteria)

    # Определяем участника
    target_name = (payload.target_name or "").strip()
    target_name_normalized = normalize_full_name(target_name) if target_name else None

    if not target_name:
        raise fail("target_name_required")

    # Нельзя оценивать себя
    if target_name_normalized and normalize_full_name(current.full_name) == target_name_normalized:
        raise fail("self_rating")

    registered = db.query(User.full_name, User.is_active).join(EventParticipant, EventParticipant.user_id == User.id)
    namesakes = [
        is_active for full_name, is_active in registered.filter(EventParticipant.event_id == event_id)
        if normalize_full_name(full_name) == target_name_normalized
    ]
    if namesakes:
        # The list that students see leaves out disabled accounts.
        raise fail("in_participant_list" if any(namesakes) else "participant_disabled")

    # Ищем существующую оценку для этого участника от этого оценщика в этом событии
    existing_q = db.query(Evaluation).options(joinedload(Evaluation.scores)).filter(
        Evaluation.event_id == event_id,
        Evaluation.rater_id == current.id,
        Evaluation.target_name_normalized == target_name_normalized
    )
    existing = existing_q.order_by(Evaluation.created_at.desc()).all()

    eval_row: Evaluation
    if existing:
        eval_row = existing[0]
        for old in existing[1:]:
            db.delete(old)
        eval_row.comment = (payload.comment or "").strip()
        eval_row.target_name = target_name  # Обновляем на случай изменения регистра
        db.add(eval_row)
        db.flush()
    else:
        eval_row = Evaluation(
            event_id=event_id,
            rater_id=current.id,
            target_id=None,  # Внешний участник
            target_name=target_name,
            target_name_normalized=target_name_normalized,
            comment=(payload.comment or "").strip()
        )
        db.add(eval_row)
        db.flush()

    existing_scores = {int(s.criterion_id): s for s in (eval_row.scores or [])}

    seen: set[int] = set()
    for item in payload.scores:
        cid = int(item.criterion_id)
        if cid in seen:
            continue
        seen.add(cid)
        crit = active_criteria.get(cid)
        if not crit:
            continue
        if item.score is None:  # "Not rated"; a criterion that is not in the request keeps its score
            if cid in existing_scores:
                db.delete(existing_scores[cid])
            continue

        max_int = int(float(crit.max_score))
        val = int(item.score)
        if val < 0:
            val = 0
        if val > max_int:
            val = max_int

        if cid in existing_scores:
            existing_scores[cid].score = float(val)
            db.add(existing_scores[cid])
        else:
            db.add(EvaluationScore(evaluation_id=eval_row.id, criterion_id=cid, score=float(val)))

    db.commit()
    return {"id": eval_row.id, "updated": bool(existing)}


@router.get("/results", response_model=list[ResultsRow])
def results(
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
    event_id: Optional[int] = None,
    q: Optional[str] = None,
    group: Optional[str] = None,
    sort: str = "name",
    order: str = "asc",
):
    """One row per account, and one per typed name for people without an account."""
    return _compute_results(db=db, viewer_id=current.id, event_id=event_id, q=q, group=group, sort=sort, order=order)


@router.get("/results/detail", response_model=list[ResultsDetailRow])
def results_detail(
    key: str,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
    event_id: Optional[int] = None,
):
    """The individual ratings behind one row; `key` comes from that row."""
    return _get_results_detail(db, key, current.id, event_id)


@router.get("/results/export/csv")
def export_csv(db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    data = _compute_results(db=db, viewer_id=current.id)

    output = io.StringIO()
    writer = csv.writer(output)
    if not data:
        writer.writerow(["student", "account_id", "group", "overall_mean", "anomaly_count"])
    else:
        # dynamic criteria headers
        criteria_headers = list(data[0].criteria.keys())
        writer.writerow(["student", "account_id", "group", *map(safe_cell, criteria_headers), "overall_mean", "anomaly_count"])
        for row in data:
            writer.writerow(
                [
                    safe_cell(row.student_full_name),
                    row.student_id or "",
                    safe_cell(row.group),
                    *[(row.criteria.get(h) if row.criteria.get(h) is not None else "") for h in criteria_headers],
                    row.overall_mean if row.overall_mean is not None else "",
                    row.anomaly_count,
                ]
            )

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=results.csv"},
    )


@router.get("/results/export/xlsx")
def export_xlsx(db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    data = _compute_results(db=db, viewer_id=current.id)

    wb = Workbook()
    ws = wb.active
    ws.title = "Results"

    if not data:
        ws.append(["student", "account_id", "group", "overall_mean", "anomaly_count"])
    else:
        criteria_headers = list(data[0].criteria.keys())
        ws.append(["student", "account_id", "group", *map(safe_cell, criteria_headers), "overall_mean", "anomaly_count"])
        for row in data:
            ws.append(
                [
                    safe_cell(row.student_full_name),
                    row.student_id,
                    safe_cell(row.group),
                    *[(row.criteria.get(h) if row.criteria.get(h) is not None else None) for h in criteria_headers],
                    row.overall_mean,
                    row.anomaly_count,
                ]
            )

    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return StreamingResponse(
        bio,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=results.xlsx"},
    )
